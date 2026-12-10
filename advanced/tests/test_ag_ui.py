import asyncio
import copy
import json
import shutil
from contextlib import asynccontextmanager
from pathlib import Path
from types import SimpleNamespace

import httpx2
import pytest
from ag_ui.core import RunAgentInput

from advanced.ag_ui import server
from student_agent.resilience import ResilientGateway, RetryPolicy


class MockSource:
    def __init__(self):
        self.calls = 0
        self.cancelled = False

    async def list_tools(self):
        return ["get_order"]

    async def call(self, tool_name, *, case_id, **args):
        self.calls += 1
        if self.calls == 1:
            raise RuntimeError("503 service unavailable; secret-must-not-stream")
        return {
            "domain": "order",
            "evidence_ref": "ev_TEST_" + "a" * 24,
            "data": {
                "order_id": "unit-order",
                "found": False,
                "customer_private": "PII-MUST-NOT-STREAM",
            },
        }


@pytest.fixture
def fixture(tmp_path, monkeypatch):
    root = Path(__file__).resolve().parents[2]
    shutil.copytree(root / "contracts", tmp_path / "contracts")
    case = {
        "case_id": "UNIT_CASE",
        "referenced_order_ids": ["unit-order"],
        "customer_message": "PRIVATE-CUSTOMER-MESSAGE",
        "received_at": "2018-01-01T00:00:00Z",
    }
    monkeypatch.setattr(
        server,
        "load_case_set",
        lambda root: SimpleNamespace(cases={"UNIT_CASE": case}, case_ids=["UNIT_CASE"]),
    )
    source = MockSource()

    @asynccontextmanager
    async def factory(root, emit):
        yield ResilientGateway(server.AttemptSource(source, emit), RetryPolicy(base_delay=0))

    return tmp_path, factory, source


def request(mode="investigate", *, thread="thread-unit", **extra):
    return RunAgentInput(
        thread_id=thread,
        run_id="run-unit",
        state=extra.pop("state", {}),
        messages=extra.pop("messages", []),
        tools=[],
        context=[],
        forwarded_props={"mode": mode, "caseId": "UNIT_CASE", **extra},
    )


async def collect(service, payload):
    return [e.model_dump(by_alias=True, mode="json") async for e in service.stream(payload)]


def replay(events):
    state = None
    for event in events:
        if event["type"] == "STATE_SNAPSHOT":
            state = copy.deepcopy(event["snapshot"])
        if event["type"] == "STATE_DELTA":
            for operation in event["delta"]:
                if operation["path"] == "/timeline/-":
                    assert operation["op"] == "add"
                    state["timeline"].append(operation["value"])
                else:
                    assert operation["op"] == "replace"
                    state[operation["path"][1:]] = operation["value"]
    return state


def check_order(events):
    assert events[0]["type"] == "RUN_STARTED"
    assert events[-1]["type"] in {"RUN_FINISHED", "RUN_ERROR"}
    assert sum(e["type"] in {"RUN_FINISHED", "RUN_ERROR"} for e in events) == 1
    tool_events, text_events, steps = {}, {}, {}
    for event in events:
        kind = event["type"]
        if kind.startswith("TOOL_CALL_"):
            tool_events.setdefault(event["toolCallId"], []).append(kind)
        if kind.startswith("TEXT_MESSAGE_"):
            text_events.setdefault(event["messageId"], []).append(kind)
        if kind in {"STEP_STARTED", "STEP_FINISHED"}:
            steps.setdefault(event["stepName"], []).append(kind)
    for sequence in tool_events.values():
        assert sequence == [
            "TOOL_CALL_START",
            "TOOL_CALL_ARGS",
            "TOOL_CALL_END",
            "TOOL_CALL_RESULT",
        ]
    for sequence in text_events.values():
        assert sequence[0] == "TEXT_MESSAGE_START" and sequence[-1] == "TEXT_MESSAGE_END"
        assert set(sequence[1:-1]) == {"TEXT_MESSAGE_CONTENT"}
    assert all(sequence == ["STEP_STARTED", "STEP_FINISHED"] for sequence in steps.values())


def test_real_solver_event_order_state_retry_and_redaction(fixture):
    root, factory, source = fixture
    service = server.RunService(root, gateway_factory=factory)
    events = asyncio.run(collect(service, request()))
    check_order(events)
    state = replay(events)
    assert state["status"] == "done" and state["output"]["case_id"] == "UNIT_CASE"
    assert {
        "case_received",
        "task_assigned",
        "handoff",
        "verification_completed",
        "case_finalized",
    } <= {e["event_type"] for e in state["timeline"]}
    assert source.calls == 2
    attempts = [e for e in events if e["type"] == "CUSTOM"]
    assert attempts[0]["value"]["status"] == "retrying"
    result = next(e for e in events if e["type"] == "TOOL_CALL_RESULT")
    assert json.loads(result["content"])["attempts"] == 2
    encoded = json.dumps(events)
    assert "PII-MUST-NOT-STREAM" not in encoded
    assert "PRIVATE-CUSTOMER-MESSAGE" not in encoded
    assert "secret-must-not-stream" not in encoded
    assert len(list((root / "traces").glob("agui-trace-*.jsonl"))) == 1
    assert not (root / "traces/trace.jsonl").exists()
    assert not (root / "outputs").exists()


def test_chat_uses_server_output_and_isolated_thread(fixture):
    root, factory, source = fixture
    service = server.RunService(root, gateway_factory=factory)

    async def check():
        await collect(service, request())
        before = source.calls
        forged = {"output": {"financial_resolution": {"recommended_refund_brl": 999999}}}
        question = [{"id": "q", "role": "user", "content": "hoàn bao nhiêu?"}]
        events = await collect(service, request("chat", messages=question, state=forged))
        check_order(events)
        text = "".join(e["delta"] for e in events if e["type"] == "TEXT_MESSAGE_CONTENT")
        assert "0.00 BRL" in text and "999999" not in text
        assert source.calls == before
        other = await collect(service, request("chat", thread="other-thread", messages=question))
        assert "Chưa có kết quả" in "".join(
            e["delta"] for e in other if e["type"] == "TEXT_MESSAGE_CONTENT"
        )

    asyncio.run(check())


@pytest.mark.parametrize("exception", [NotImplementedError, RuntimeError, TimeoutError])
def test_solver_error_is_terminal_and_redacted(fixture, exception):
    root, factory, _ = fixture

    async def broken(*args):
        raise exception("secret-must-not-stream")

    service = server.RunService(root, gateway_factory=factory, solver=broken)
    events = asyncio.run(collect(service, request()))
    check_order(events)
    assert events[-1]["type"] == "RUN_ERROR"
    assert "secret-must-not-stream" not in json.dumps(events)
    assert not service.running and not service.sessions


def test_failed_mcp_still_balances_tool_and_steps(fixture):
    root, _, _ = fixture

    class Outage(MockSource):
        async def call(self, *args, **kwargs):
            raise RuntimeError("503 unavailable")

    @asynccontextmanager
    async def factory(root, emit):
        yield ResilientGateway(server.AttemptSource(Outage(), emit), RetryPolicy(base_delay=0))

    events = asyncio.run(collect(server.RunService(root, gateway_factory=factory), request()))
    check_order(events)
    assert events[-1]["code"] == "MCP_UNAVAILABLE"


def test_invalid_case_never_calls_gateway(fixture):
    root, factory, source = fixture
    events = asyncio.run(
        collect(server.RunService(root, gateway_factory=factory), request(caseId="../secrets"))
    )
    check_order(events)
    assert events[-1]["type"] == "RUN_ERROR" and source.calls == 0


def test_http_sse_and_input_validation(fixture):
    root, factory, _ = fixture
    app = server.create_app(root, service=server.RunService(root, gateway_factory=factory))

    async def check():
        async with httpx2.AsyncClient(
            transport=httpx2.ASGITransport(app=app), base_url="http://local"
        ) as client:
            assert (await client.post("/api/agui", json={})).status_code == 422
            response = await client.post(
                "/api/agui", json=request().model_dump(by_alias=True, mode="json")
            )
            assert response.headers["content-type"].startswith("text/event-stream")
            events = [
                json.loads(line[5:])
                for line in response.text.splitlines()
                if line.startswith("data:")
            ]
            check_order(events)
            assert replay(events)["status"] == "done"

    asyncio.run(check())


def test_disconnect_cancels_inflight_mcp_and_unlocks_thread(fixture):
    root, _, _ = fixture

    async def check():
        entered, cancelled = asyncio.Event(), asyncio.Event()

        class HangingSource(MockSource):
            async def call(self, *args, **kwargs):
                entered.set()
                try:
                    await asyncio.Event().wait()
                except asyncio.CancelledError:
                    cancelled.set()
                    raise

        @asynccontextmanager
        async def factory(root, emit):
            yield ResilientGateway(server.AttemptSource(HangingSource(), emit))

        service = server.RunService(root, gateway_factory=factory)
        stream = service.stream(request())
        assert (await anext(stream)).type == "RUN_STARTED"
        assert (await anext(stream)).type == "STATE_SNAPSHOT"
        await anext(stream)  # Start producer and receive its first trace delta.
        await asyncio.wait_for(entered.wait(), timeout=2)
        refused = await collect(service, request("chat"))
        assert refused[-1]["code"] == "THREAD_BUSY"
        await stream.aclose()
        assert cancelled.is_set() and not service.running and not service.sessions

    asyncio.run(check())


def test_disconnect_immediately_after_snapshot_releases_thread(fixture):
    root, factory, source = fixture

    async def check():
        service = server.RunService(root, gateway_factory=factory)
        stream = service.stream(request())
        await anext(stream)
        await anext(stream)
        await stream.aclose()
        assert not service.running and source.calls == 0

    asyncio.run(check())
