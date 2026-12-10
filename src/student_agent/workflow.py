"""Evidence-driven coordinator with explicit specialist tool ownership."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

from .fallback import insufficient_evidence_output
from .resilience import ResilientGateway
from .trace import TraceWriter

OWNERS = {
    "order-agent": {"get_order", "get_order_items", "get_seller"},
    "payment-agent": {"get_payments"},
    "shipment-agent": {"get_shipment"},
    "refund-agent": {"get_refunds"},
    "policy-agent": {"get_policy"},
}


def money(value: Any) -> Decimal:
    return Decimal(str(value)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def timestamp(value: str) -> datetime:
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except (ValueError, AttributeError) as exc:
        raise MissingEvidence("INVALID_TIMESTAMP") from exc
    return parsed.replace(tzinfo=UTC) if parsed.tzinfo is None else parsed


class MissingEvidence(ValueError):
    """A required fact is absent despite a successful source response."""


class Investigation:
    def __init__(self, case: dict, gateway: ResilientGateway, trace: TraceWriter):
        self.case = case
        self.cid = case["case_id"]
        self.gateway = gateway
        self.trace = trace
        self.received: dict[str, dict] = {}
        self.entities = {
            key: []
            for key in ("order_ids", "item_ids", "seller_ids", "payment_references", "shipment_ids")
        }
        self.conflicts: list[dict] = []

    def emit(self, event: str, actor: str, **kwargs: Any) -> None:
        self.trace.emit(case_id=self.cid, event_type=event, actor=actor, **kwargs)

    async def specialist(self, actor: str, tool: str, **args: str) -> dict:
        if tool not in OWNERS[actor]:
            raise ValueError(f"{actor} cannot call {tool}")
        self.emit(
            "task_assigned", "coordinator", target=actor, decision_code=f"REQUEST_{tool.upper()}"
        )
        evidence = await self.gateway.call(tool, case_id=self.cid, **args)
        self.received[evidence["evidence_ref"]] = evidence
        self.emit(
            "tool_result_consumed", actor, tool_name=tool, evidence_refs=[evidence["evidence_ref"]]
        )
        self.emit(
            "handoff",
            actor,
            target="coordinator",
            decision_code="SOURCE_FOUND"
            if evidence["data"].get("found", True)
            else "SOURCE_NOT_FOUND",
            evidence_refs=[evidence["evidence_ref"]],
        )
        return evidence["data"]

    async def policy(self, topic: str) -> dict:
        return await self.specialist("policy-agent", "get_policy", topic=topic)

    def add_entities(self, key: str, values: list) -> None:
        self.entities[key] = list(dict.fromkeys(str(v) for v in values if v is not None))

    def result(
        self,
        issue: str,
        *,
        party: str = "unknown",
        party_id: str | None = None,
        status: str = "action_required",
        amount: Any = 0,
        reason: str | None = None,
        entity_id: str | None = None,
        actions: list[str] | None = None,
        confidence: float = 0.97,
    ) -> dict:
        amount = money(amount)
        return {
            "schema_version": "day24-l3a-output-v2",
            "case_id": self.cid,
            "assessment": {"primary_issue": issue, "case_status": status, "confidence": confidence},
            "affected_entities": {key: list(ids) for key, ids in self.entities.items()},
            "root_cause_analysis": {
                "ranked_causes": [{"cause_code": issue.upper(), "rank": 1}],
                "responsible_parties": [{"party_type": party, "party_id": party_id}],
            },
            "evidence_refs": list(self.received),
            "data_conflicts": self.conflicts,
            "financial_resolution": {
                "currency": "BRL",
                "recommended_refund_brl": float(amount),
                "refund_lines": [
                    {
                        "reason_code": reason or issue.upper(),
                        "amount_brl": float(amount),
                        "entity_id": entity_id,
                    }
                ]
                if amount > 0
                else [],
            },
            "resolution_actions": actions or [],
        }

    def fallback(self, reason: str) -> dict:
        output = insufficient_evidence_output(self.cid, reason=reason, evidence_refs=self.received)
        output["affected_entities"] = {key: list(ids) for key, ids in self.entities.items()}
        output["data_conflicts"] = self.conflicts
        return output

    def verify(self, output: dict) -> dict:
        """Verifier uses only the handoff ledger and has no tool access."""
        self.emit(
            "task_assigned",
            "coordinator",
            target="verifier",
            decision_code="CHECK_DRAFT",
            evidence_refs=list(self.received),
        )
        assessment = output["assessment"]
        financial = output["financial_resolution"]
        domains = {e["domain"] for e in self.received.values()}
        required = {"order"}
        issue = assessment["primary_issue"]
        if issue in {
            "canceled_order_paid",
            "unavailable_order_paid",
            "duplicate_charge",
            "payment_mismatch",
            "valid_split_payment",
        }:
            required |= {"payment", "policy"}
        if issue in {"late_delivery_seller", "late_delivery_logistics"}:
            required |= {"item", "shipment", "policy"}
        if issue in {"refund_failed", "refund_pending"}:
            required |= {"refund", "policy"}
        if issue == "unsupported_claim":
            required |= {"shipment", "policy"}
        supported_ids: set[str] = set()

        def collect_ids(data: Any) -> None:
            if isinstance(data, dict):
                for key, value in data.items():
                    if key in {
                        "order_id",
                        "item_id",
                        "seller_id",
                        "payment_reference",
                        "shipment_id",
                        "carrier_id",
                    } and isinstance(value, str):
                        supported_ids.add(value)
                    elif isinstance(value, dict | list):
                        collect_ids(value)
            elif isinstance(data, list):
                for row in data:
                    collect_ids(row)

        for evidence in self.received.values():
            collect_ids(evidence["data"])
        parties = output["root_cause_analysis"]["responsible_parties"]
        total = sum((money(row["amount_brl"]) for row in financial["refund_lines"]), Decimal(0))
        valid = (
            total == money(financial["recommended_refund_brl"])
            and total >= 0
            and set(output["evidence_refs"]) == set(self.received)
            and output["affected_entities"] == self.entities
            and required <= domains
            and all(
                value in supported_ids
                for ids in output["affected_entities"].values()
                for value in ids
            )
            and all(p["party_id"] is None or p["party_id"] in supported_ids for p in parties)
            and (
                issue != "late_delivery_seller" or all(p["party_type"] == "seller" for p in parties)
            )
            and (
                issue != "late_delivery_logistics"
                or all(p["party_type"] == "logistics_provider" for p in parties)
            )
            and 0 <= assessment["confidence"] <= 1
            and (assessment["case_status"] != "no_action" or total == 0)
            and (
                assessment["case_status"] != "action_required" or bool(output["resolution_actions"])
            )
            and (
                assessment["primary_issue"] != "insufficient_evidence"
                or (assessment["confidence"] <= 0.3 and total == 0)
            )
            and all(
                row["entity_id"] in {v for ids in self.entities.values() for v in ids}
                for row in financial["refund_lines"]
            )
        )
        if not valid:
            output = self.fallback("VERIFIER_REJECTED")
        self.emit(
            "verification_completed",
            "verifier",
            decision_code="PASS" if valid else "DOWNGRADE_INVALID_DRAFT",
            evidence_refs=output["evidence_refs"],
        )
        self.emit(
            "handoff",
            "verifier",
            target="coordinator",
            decision_code="VERIFIED" if valid else "NEEDS_MANUAL_REVIEW",
        )
        return output

    async def investigate(self) -> dict:
        order_ids = self.case.get("referenced_order_ids", [])
        if len(order_ids) != 1:
            raise MissingEvidence("AMBIGUOUS_ORDER_SCOPE")
        oid = order_ids[0]
        order = await self.specialist("order-agent", "get_order", order_id=oid)
        if not order.get("found", True):
            raise MissingEvidence("ORDER_NOT_FOUND")
        if order.get("order_id") != oid:
            raise MissingEvidence("ORDER_ID_MISMATCH")
        self.add_entities("order_ids", [oid])
        message = self.case.get("customer_message", "").lower()
        if any(word in message for word in ("late", "promised date", "never received")):
            return await self.delivery(oid, order)
        items_data = await self.specialist("order-agent", "get_order_items", order_id=oid)
        items = items_data["items"]
        self.add_entities("item_ids", [row["item_id"] for row in items])
        self.add_entities("seller_ids", [row["seller_id"] for row in items])
        payments_data = await self.specialist("payment-agent", "get_payments", order_id=oid)
        payments = payments_data["payments"]
        self.add_entities("payment_references", [row["payment_reference"] for row in payments])
        captured = [row for row in payments if row.get("status") == "captured"]
        paid = sum((money(row["payment_value"]) for row in captured), Decimal(0))
        if order.get("order_status") in {"canceled", "unavailable"}:
            return await self.canceled(oid, order, paid)
        return await self.payment(oid, items, captured, paid)

    async def canceled(self, oid: str, order: dict, paid: Decimal) -> dict:
        refunds = (await self.specialist("refund-agent", "get_refunds", order_id=oid))["refunds"]
        if refunds:
            policy = await self.policy("refund_sla")
            if len(refunds) != 1:
                raise MissingEvidence("MULTIPLE_REFUNDS_REQUIRE_RECONCILIATION")
            refund = refunds[0]
            if refund["status"] == "failed" and policy.get("failed_refund"):
                return self.result(
                    "refund_failed",
                    party="payment_provider",
                    amount=refund["amount"],
                    entity_id=oid,
                    reason="FAILED_REFUND",
                    actions=["REISSUE_REFUND"],
                )
            deadline = timestamp(refund["requested_at"]) + timedelta(days=policy["processing_days"])
            if refund.get("expected_by"):
                deadline = min(deadline, timestamp(refund["expected_by"]))
            received = timestamp(self.case["received_at"])
            if (
                refund["status"] == "pending"
                and timestamp(refund["requested_at"]) <= received <= deadline
                and policy.get("pending_within_sla")
            ):
                return self.result(
                    "refund_pending",
                    party="payment_provider",
                    status="no_action",
                    actions=["INFORM_REFUND_TIMELINE"],
                )
            raise MissingEvidence("REFUND_OUTSIDE_SUPPORTED_SLA_STATE")
        if paid <= 0:
            raise MissingEvidence("NO_CAPTURED_PAYMENT")
        policy = await self.policy("refund")
        if not policy.get("canceled_or_unavailable_after_payment"):
            raise MissingEvidence("REFUND_POLICY_MISSING")
        unavailable = order["order_status"] == "unavailable"
        seller_ids = self.entities["seller_ids"]
        if unavailable:
            for sid in seller_ids:
                await self.specialist("order-agent", "get_seller", seller_id=sid)
        return self.result(
            "unavailable_order_paid" if unavailable else "canceled_order_paid",
            party="seller" if unavailable else "platform",
            party_id=seller_ids[0] if unavailable and len(seller_ids) == 1 else None,
            amount=paid,
            entity_id=oid,
            reason="FULL_REFUND",
            actions=["ISSUE_FULL_REFUND"],
        )

    async def payment(self, oid: str, items: list, captures: list, paid: Decimal) -> dict:
        policy = await self.policy("payments")
        if not captures or not items:
            raise MissingEvidence("PAYMENT_RECONCILIATION_INCOMPLETE")
        due = sum((money(row["price"]) + money(row["freight_value"]) for row in items), Decimal(0))
        seen: set[tuple] = set()
        duplicates = []
        for capture in captures:
            authorization = capture.get("authorization_id")
            key = (authorization, money(capture["payment_value"]))
            if authorization and key in seen:
                duplicates.append(capture)
            seen.add(key)
        if duplicates and policy.get("duplicate_capture"):
            output = self.result(
                "duplicate_charge", party="payment_provider", actions=["REFUND_DUPLICATE_CAPTURE"]
            )
            lines = [
                {
                    "reason_code": "DUPLICATE_CAPTURE",
                    "amount_brl": float(money(row["payment_value"])),
                    "entity_id": row["payment_reference"],
                }
                for row in duplicates
            ]
            output["financial_resolution"]["refund_lines"] = lines
            output["financial_resolution"]["recommended_refund_brl"] = float(
                sum((money(row["amount_brl"]) for row in lines), Decimal(0))
            )
            return output
        if paid > due and policy.get("overcharge"):
            return self.result(
                "payment_mismatch",
                party="platform",
                amount=paid - due,
                entity_id=oid,
                reason="OVERCHARGE",
                actions=["REFUND_OVERCHARGE"],
            )
        if paid == due and len(captures) > 1 and policy.get("split_payment"):
            return self.result(
                "valid_split_payment",
                status="no_action",
                party="unknown",
                actions=["EXPLAIN_SPLIT_PAYMENT"],
            )
        raise MissingEvidence("PAYMENT_PATTERN_NOT_COVERED_BY_POLICY")

    async def delivery(self, oid: str, order: dict) -> dict:
        shipment = await self.specialist("shipment-agent", "get_shipment", order_id=oid)
        if not shipment.get("found", True) or not shipment.get("delivered_at"):
            raise MissingEvidence("DELIVERY_NOT_CONFIRMED")
        self.add_entities("shipment_ids", [shipment["shipment_id"]])
        delivered = timestamp(shipment["delivered_at"])
        order_delivered = order.get("order_delivered_customer_date")
        if not order_delivered or timestamp(order_delivered) != delivered:
            source_policy = await self.policy("data_sources")
            if "shipment" not in source_policy.get("delivery_date", "").lower():
                raise MissingEvidence("AUTHORITATIVE_DELIVERY_SOURCE_UNKNOWN")
            self.conflicts.append(
                {
                    "field": "delivered_at",
                    "sources": ["order", "shipment"],
                    "selected_source": "shipment",
                    "resolution_code": "CARRIER_TRACKING_AUTHORITATIVE",
                }
            )
        policy = await self.policy("late_delivery")
        if not policy.get("definition"):
            raise MissingEvidence("DELIVERY_POLICY_MISSING")
        estimated = timestamp(order["order_estimated_delivery_date"])
        if delivered.date() <= estimated.date():
            return self.result(
                "unsupported_claim",
                status="no_action",
                party="unknown",
                actions=["EXPLAIN_DELIVERY_EVIDENCE"],
                confidence=0.95 if self.conflicts else 0.98,
            )
        items = (await self.specialist("order-agent", "get_order_items", order_id=oid))["items"]
        if not items or not shipment.get("handed_to_carrier_at"):
            raise MissingEvidence("HANDOFF_OR_ITEM_DEADLINE_MISSING")
        self.add_entities("item_ids", [row["item_id"] for row in items])
        self.add_entities("seller_ids", [row["seller_id"] for row in items])
        deadline = max(timestamp(row["shipping_limit_date"]) for row in items)
        seller_late = timestamp(shipment["handed_to_carrier_at"]) > deadline
        if not policy.get("compensation") or not policy.get("responsibility"):
            raise MissingEvidence("COMPENSATION_POLICY_MISSING")
        freight = sum((money(row["freight_value"]) for row in items), Decimal(0))
        sellers = self.entities["seller_ids"]
        return self.result(
            "late_delivery_seller" if seller_late else "late_delivery_logistics",
            party="seller" if seller_late else "logistics_provider",
            party_id=(sellers[0] if len(sellers) == 1 else None)
            if seller_late
            else shipment["carrier_id"],
            amount=freight,
            entity_id=oid,
            reason="LATE_DELIVERY_FREIGHT",
            actions=["REFUND_FREIGHT"],
            confidence=0.95 if self.conflicts else 0.97,
        )


async def solve_case(
    case: dict[str, Any], gateway: ResilientGateway, trace: TraceWriter
) -> dict[str, Any]:
    investigation = Investigation(case, gateway, trace)
    try:
        output = await investigation.investigate()
    except (MissingEvidence, KeyError, TypeError, ArithmeticError) as exc:
        reason = str(exc) if isinstance(exc, MissingEvidence) else "REQUIRED_FACT_MISSING"
        output = investigation.fallback(reason)
    return investigation.verify(output)
