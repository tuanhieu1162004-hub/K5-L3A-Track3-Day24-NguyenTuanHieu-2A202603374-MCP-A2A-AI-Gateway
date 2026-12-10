import asyncio
import hashlib
import json

import httpx2
import pytest
from mcp import Client

from advanced.case_review.host import create_app
from advanced.case_review.server import RESOURCE_URI, ReviewStore, build_server
from student_agent.fallback import insufficient_evidence_output


@pytest.fixture
def review_root(tmp_path):
    (tmp_path / "outputs").mkdir()
    (tmp_path / "traces").mkdir()
    refs = ["ev_TEST_" + "a" * 24, "ev_TEST_" + "b" * 24]
    output = insufficient_evidence_output("UNIT_CASE", reason="TEST_SOURCE", evidence_refs=refs)
    (tmp_path / "outputs" / "UNIT_CASE.json").write_text(json.dumps(output), encoding="utf-8")
    events = [
        {
            "case_id": "UNIT_CASE",
            "event_type": "tool_result_consumed",
            "actor": "order-agent",
            "evidence_refs": refs[:1],
            "occurred_at": "2026-12-10T00:00:00Z",
        }
    ]
    (tmp_path / "traces" / "trace.jsonl").write_text(
        "\n".join(json.dumps(e) for e in events), encoding="utf-8"
    )
    return tmp_path


def test_mcp_apps_discovery_resource_and_linkage(review_root):
    async def check():
        async with Client(build_server(review_root)) as client:
            tools = {t.name: t for t in (await client.list_tools()).tools}
            assert tools["review_case"].meta["ui"]["resourceUri"] == RESOURCE_URI
            assert tools["flag_case"].meta["ui"]["visibility"] == ["app"]
            resource = (await client.read_resource(RESOURCE_URI)).contents[0]
            assert resource.mime_type == "text/html;profile=mcp-app"
            response = await client.call_tool("review_case", {"case_id": "UNIT_CASE"})
            assert response.content[0].text
            data = response.structured_content
            assert data["evidence_refs"][0]["consumed_by"] == ["order-agent"]
            assert data["evidence_refs"][1]["linked"] is False
            assert data["unlinked_evidence_refs"] == ["ev_TEST_" + "b" * 24]
            assert (await client.call_tool("list_cases")).structured_content["count"] == 1

    asyncio.run(check())


@pytest.mark.parametrize("case_id", ["../secrets", "..\\secrets", "/absolute", "UNIT/CASE"])
def test_traversal_refused_by_real_mcp_client(review_root, case_id):
    async def check():
        async with Client(build_server(review_root)) as client:
            response = await client.call_tool("review_case", {"case_id": case_id})
            assert response.is_error

    asyncio.run(check())


def test_flag_idempotent_across_calls_and_server_restart(review_root):
    watched = [review_root / "outputs/UNIT_CASE.json", review_root / "traces/trace.jsonl"]
    before = [hashlib.sha256(p.read_bytes()).hexdigest() for p in watched]

    async def check():
        async with Client(build_server(review_root)) as client:
            responses = await asyncio.gather(
                *[
                    client.call_tool(
                        "flag_case", {"case_id": "UNIT_CASE", "reason_code": "MANUAL_REVIEW"}
                    )
                    for _ in range(2)
                ]
            )
            assert sum(r.structured_content["created"] for r in responses) == 1
        async with Client(build_server(review_root)) as client:
            response = await client.call_tool(
                "flag_case", {"case_id": "UNIT_CASE", "reason_code": "MANUAL_REVIEW"}
            )
            assert response.structured_content["created"] is False
            assert len((await client.call_tool("list_flagged")).structured_content["flags"]) == 1

    asyncio.run(check())
    assert len((review_root / "review/flags.jsonl").read_text().splitlines()) == 1
    assert before == [hashlib.sha256(p.read_bytes()).hexdigest() for p in watched]


@pytest.mark.parametrize("reason", ["bad reason", "../BAD", "A", "X" * 81])
def test_bad_reason_does_not_write_flags(review_root, reason):
    with pytest.raises(ValueError):
        ReviewStore(review_root).flag("UNIT_CASE", reason)
    assert not (review_root / "review").exists()


def test_host_enforces_app_only_visibility(review_root):
    async def check():
        async with httpx2.AsyncClient(
            transport=httpx2.ASGITransport(app=create_app(review_root)), base_url="http://host"
        ) as client:
            payload = {
                "name": "flag_case",
                "arguments": {"case_id": "UNIT_CASE", "reason_code": "MANUAL_REVIEW"},
            }
            assert (await client.post("/api/model-tool", json=payload)).status_code == 403
            response = await client.post("/api/app-tool", json=payload)
            assert response.status_code == 200
            assert response.json()["structuredContent"]["created"] is True
            response = await client.post(
                "/api/app-tool", json=payload, headers={"Origin": "http://another-host"}
            )
            assert response.status_code == 403

    asyncio.run(check())
