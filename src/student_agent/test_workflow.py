"""Synthetic regression checks; run: pytest src/student_agent/test_workflow.py."""

import asyncio
from copy import deepcopy
from pathlib import Path

import pytest

from student_agent.contracts import Contracts
from student_agent.trace import TraceWriter
from student_agent.workflow import Investigation, solve_case


class Source:
    def __init__(self, data):
        self.data = data
        self.calls = []

    async def call(self, tool, *, case_id, **args):
        self.calls.append(tool)
        # Unit-test evidence never enters CLI output or the submission archive.
        return {
            "evidence_ref": f"ev_TEST_{len(self.calls):024d}",
            "domain": {
                "get_order": "order",
                "get_order_items": "item",
                "get_shipment": "shipment",
                "get_policy": "policy",
                "get_payments": "payment",
                "get_refunds": "refund",
            }[tool],
            "data": deepcopy(self.data[args.get("topic", tool)]),
        }


@pytest.fixture
def facts():
    return {
        "get_order": {
            "order_id": "order-unit",
            "order_status": "delivered",
            "order_delivered_customer_date": "2018-01-10 20:00:00",
            "order_estimated_delivery_date": "2018-01-10 00:00:00",
        },
        "get_shipment": {
            "order_id": "order-unit",
            "shipment_id": "ship-unit",
            "carrier_id": "carrier-unit",
            "delivered_at": "2018-01-10 20:00:00",
            "handed_to_carrier_at": "2018-01-02 12:00:01",
        },
        "get_order_items": {
            "order_id": "order-unit",
            "items": [
                {
                    "item_id": "item-unit",
                    "seller_id": "seller-unit",
                    "price": 100,
                    "freight_value": 10,
                    "shipping_limit_date": "2018-01-02 12:00:00",
                }
            ],
        },
        "get_payments": {
            "payments": [
                {
                    "payment_reference": "pay-one",
                    "authorization_id": "auth-one",
                    "payment_value": 50,
                    "status": "captured",
                },
                {
                    "payment_reference": "pay-two",
                    "authorization_id": "auth-two",
                    "payment_value": 60,
                    "status": "captured",
                },
            ]
        },
        "late_delivery": {
            "definition": "calendar day",
            "compensation": "total freight",
            "responsibility": "compare handoff timestamp",
        },
        "payments": {
            "split_payment": "sum equals price plus freight",
            "duplicate_capture": "same authorization and amount",
            "overcharge": "refund difference",
        },
        "data_sources": {"delivery_date": "shipment is authoritative"},
    }


def run_case(tmp_path, facts, message="arrived late"):
    source = Source(facts)
    trace = TraceWriter(tmp_path / "trace.jsonl", Contracts(Path("contracts/schemas")))
    case = {
        "case_id": "UNIT_CASE",
        "referenced_order_ids": ["order-unit"],
        "customer_message": message,
        "received_at": "2018-01-15T00:00:00Z",
    }
    output = asyncio.run(solve_case(case, source, trace))
    trace.contracts.validate_output(output, "synthetic test output")
    return output, source, trace


def test_delivery_uses_calendar_day(tmp_path, facts):
    output, _, _ = run_case(tmp_path, facts)
    assert output["assessment"]["primary_issue"] == "unsupported_claim"
    assert output["financial_resolution"]["recommended_refund_brl"] == 0


@pytest.mark.parametrize(
    "handoff,issue",
    [
        ("2018-01-02 12:00:01", "late_delivery_seller"),
        ("2018-01-02 12:00:00", "late_delivery_logistics"),
    ],
)
def test_handoff_preserves_time_precision(tmp_path, facts, handoff, issue):
    facts["get_order"]["order_delivered_customer_date"] = "2018-01-11 01:00:00"
    facts["get_shipment"].update(delivered_at="2018-01-11 01:00:00", handed_to_carrier_at=handoff)
    output, _, _ = run_case(tmp_path, facts)
    assert output["assessment"]["primary_issue"] == issue
    assert output["financial_resolution"]["recommended_refund_brl"] == 10


def test_carrier_wins_conflict(tmp_path, facts):
    facts["get_order"]["order_delivered_customer_date"] = "2018-01-11 01:00:00"
    output, source, _ = run_case(tmp_path, facts)
    assert output["assessment"]["primary_issue"] == "unsupported_claim"
    assert output["data_conflicts"][0]["selected_source"] == "shipment"
    assert source.calls.count("get_policy") == 2


def test_split_is_not_duplicate(tmp_path, facts):
    output, _, _ = run_case(tmp_path, facts, "charged twice")
    assert output["assessment"]["primary_issue"] == "valid_split_payment"
    assert output["financial_resolution"]["recommended_refund_brl"] == 0


def test_duplicate_precedes_overcharge(tmp_path, facts):
    rows = facts["get_payments"]["payments"]
    rows[0]["payment_value"] = rows[1]["payment_value"] = 110
    rows[1]["authorization_id"] = rows[0]["authorization_id"]
    output, _, _ = run_case(tmp_path, facts, "charged twice")
    assert output["assessment"]["primary_issue"] == "duplicate_charge"
    assert output["financial_resolution"]["recommended_refund_brl"] == 110
    assert output["financial_resolution"]["refund_lines"][0]["entity_id"] == "pay-two"


def test_missing_order_is_evidence_not_unsupported_claim(tmp_path, facts):
    facts["get_order"] = {"order_id": "order-unit", "found": False}
    output, source, _ = run_case(tmp_path, facts)
    assert output["assessment"]["primary_issue"] == "insufficient_evidence"
    assert output["assessment"]["confidence"] == 0.2
    assert len(output["evidence_refs"]) == 1
    assert source.calls == ["get_order"]


def test_verifier_rejects_fabricated_entity(tmp_path, facts):
    source = Source(facts)
    trace = TraceWriter(tmp_path / "trace.jsonl", Contracts(Path("contracts/schemas")))
    investigation = Investigation({"case_id": "UNIT_CASE"}, source, trace)
    asyncio.run(investigation.specialist("order-agent", "get_order", order_id="order-unit"))
    output = investigation.fallback("MISSING_FACT")
    output["affected_entities"]["order_ids"] = ["other-order"]
    verified = investigation.verify(output)
    assert verified["affected_entities"]["order_ids"] == []
    assert verified["root_cause_analysis"]["ranked_causes"][0]["cause_code"] == "VERIFIER_REJECTED"


@pytest.mark.parametrize(
    "refund_status,expected_issue,amount",
    [
        ("pending", "refund_pending", 0),
        ("failed", "refund_failed", 110),
    ],
)
def test_existing_refund_prevents_second_full_refund(
    tmp_path, facts, refund_status, expected_issue, amount
):
    facts["get_order"]["order_status"] = "canceled"
    facts["get_refunds"] = {
        "refunds": [
            {
                "status": refund_status,
                "amount": 110,
                "requested_at": "2018-01-01T00:00:00Z",
                "expected_by": "2018-01-16T00:00:00Z",
            }
        ]
    }
    facts["refund_sla"] = {
        "processing_days": 15,
        "pending_within_sla": "No new refund",
        "failed_refund": "Reissue full refund",
    }
    output, _, _ = run_case(tmp_path, facts, "where is my refund")
    assert output["assessment"]["primary_issue"] == expected_issue
    assert output["financial_resolution"]["recommended_refund_brl"] == amount


def test_unavailable_without_items_does_not_invent_seller(tmp_path, facts):
    facts["get_order"]["order_status"] = "unavailable"
    facts["get_order_items"]["items"] = []
    facts["get_refunds"] = {"refunds": []}
    facts["refund"] = {"canceled_or_unavailable_after_payment": "Refund full capture"}
    output, source, _ = run_case(tmp_path, facts, "item unavailable but charged")
    assert output["assessment"]["primary_issue"] == "unavailable_order_paid"
    assert output["affected_entities"]["seller_ids"] == []
    assert output["financial_resolution"]["recommended_refund_brl"] == 110
    assert "get_seller" not in source.calls


def test_overcharge_uses_evidence_not_claimed_amount(tmp_path, facts):
    facts["get_payments"]["payments"][1]["payment_value"] = 60.07
    output, _, _ = run_case(tmp_path, facts, "charged 9999 too much")
    assert output["assessment"]["primary_issue"] == "payment_mismatch"
    assert output["financial_resolution"]["recommended_refund_brl"] == 0.07
