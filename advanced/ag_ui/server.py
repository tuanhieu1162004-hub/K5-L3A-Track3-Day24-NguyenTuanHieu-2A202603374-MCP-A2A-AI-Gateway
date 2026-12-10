from __future__ import annotations

import argparse
import asyncio
import contextvars
import copy
import json
import re
import unicodedata
from collections import OrderedDict
from collections.abc import Callable
from contextlib import asynccontextmanager, suppress
from pathlib import Path
from uuid import uuid4

import uvicorn
from ag_ui.core import (
    BaseEvent,
    CustomEvent,
    RunAgentInput,
    RunErrorEvent,
    RunFinishedEvent,
    RunStartedEvent,
    StateDeltaEvent,
    StateSnapshotEvent,
    StepFinishedEvent,
    StepStartedEvent,
    TextMessageContentEvent,
    TextMessageEndEvent,
    TextMessageStartEvent,
    ToolCallArgsEvent,
    ToolCallEndEvent,
    ToolCallResultEvent,
    ToolCallStartEvent,
)
from ag_ui.encoder import EventEncoder
from pydantic import ValidationError
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import HTMLResponse, JSONResponse, StreamingResponse
from starlette.routing import Route

from advanced.case_review.server import validate_case_id
from student_agent.cases import load_case_set
from student_agent.config import Settings
from student_agent.contracts import Contracts
from student_agent.mcp_gateway import connect_gateway
from student_agent.resilience import (
    ErrorKind,
    GatewayError,
    ResilientGateway,
    ToolOutcome,
    classify,
    idempotency_key,
)
from student_agent.trace import TraceWriter
from student_agent.workflow import solve_case

Emit = Callable[[BaseEvent], None]
CURRENT_CALL: contextvars.ContextVar[dict | None] = contextvars.ContextVar(
    "agui_call", default=None
)
IDENTIFIER = re.compile(r"^[A-Za-z0-9_-]{1,128}$")


class AttemptSource:
    """Observe actual MCP attempts inside the existing retry policy."""

    def __init__(self, inner, emit: Emit, max_attempts: int = 3):
        self.inner, self.emit, self.max_attempts = inner, emit, max_attempts

    async def list_tools(self):
        return await self.inner.list_tools()

    async def call(self, tool_name: str, *, case_id: str, **args):
        context = CURRENT_CALL.get()
        if context is not None:
            context["attempt"] += 1
        try:
            return await self.inner.call(tool_name, case_id=case_id, **args)
        except Exception as exc:
            kind = classify(exc)
            if context is not None:
                retrying = kind == ErrorKind.TRANSIENT and context["attempt"] < self.max_attempts
                self.emit(
                    CustomEvent(
                        name="mcp_attempt",
                        value={
                            "toolCallId": context["id"],
                            "toolName": tool_name,
                            "attempt": context["attempt"],
                            "status": "retrying" if retrying else "failed",
                            "errorKind": str(kind or "unknown"),
                        },
                    )
                )
            raise


class ObservingGateway:
    def __init__(self, inner: ResilientGateway, emit: Emit):
        self.inner, self.emit = inner, emit

    async def list_tools(self):
        return await self.inner.list_tools()

    async def call(self, tool_name: str, *, case_id: str, **args):
        call_id = "call_" + uuid4().hex
        context = {"id": call_id, "attempt": 0}
        self.emit(ToolCallStartEvent(tool_call_id=call_id, tool_call_name=tool_name))
        self.emit(
            ToolCallArgsEvent(
                tool_call_id=call_id,
                delta=json.dumps({"case_id": case_id, **args}, ensure_ascii=False),
            )
        )
        token = CURRENT_CALL.set(context)
        try:
            evidence = await self.inner.call(tool_name, case_id=case_id, **args)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            self._finish(
                call_id,
                {
                    "ok": False,
                    "errorKind": str(classify(exc) or "unknown"),
                    "attempts": context["attempt"],
                },
            )
            raise
        else:
            self._finish(
                call_id,
                {
                    "ok": True,
                    "evidence_ref": evidence["evidence_ref"],
                    "domain": evidence["domain"],
                    "found": evidence["data"].get("found", True),
                    "attempts": context["attempt"],
                },
            )
            return evidence
        finally:
            CURRENT_CALL.reset(token)

    def _finish(self, call_id: str, summary: dict):
        self.emit(ToolCallEndEvent(tool_call_id=call_id))
        self.emit(
            ToolCallResultEvent(
                tool_call_id=call_id,
                message_id="msg_" + uuid4().hex,
                role="tool",
                content=json.dumps(summary),
            )
        )

    async def try_call(self, tool_name: str, *, case_id: str, **args) -> ToolOutcome:
        key = idempotency_key(case_id, tool_name, args)
        try:
            evidence = await self.call(tool_name, case_id=case_id, **args)
            return ToolOutcome(True, evidence, None, None, key)
        except GatewayError as exc:
            return ToolOutcome(False, None, exc.kind, "MCP source unavailable", key)


class ObservingTrace:
    def __init__(self, writer: TraceWriter, emit: Emit):
        self.writer, self.emit_event = writer, emit
        self.active: dict[str, list[str]] = {}
        self.timeline: list[dict] = []
        self.serial = 0

    def emit(self, **kwargs):
        event = self.writer.emit(**kwargs)
        public = {
            key: event[key]
            for key in (
                "case_id",
                "event_type",
                "actor",
                "target",
                "decision_code",
                "tool_name",
                "evidence_refs",
                "occurred_at",
            )
            if key in event
        }
        if event["event_type"] == "task_assigned":
            self.serial += 1
            actor = event["target"]
            step = f"{actor}:{self.serial}"
            self.active.setdefault(actor, []).append(step)
            self.emit_event(StepStartedEvent(step_name=step))
        if event["event_type"] == "handoff":
            steps = self.active.get(event["actor"], [])
            if steps:
                self.emit_event(StepFinishedEvent(step_name=steps.pop(0)))
        self.timeline.append(public)
        self.emit_event(
            StateDeltaEvent(delta=[{"op": "add", "path": "/timeline/-", "value": public}])
        )
        return event

    def close_steps(self):
        for steps in self.active.values():
            while steps:
                self.emit_event(StepFinishedEvent(step_name=steps.pop(0)))


@asynccontextmanager
async def live_gateway(root: Path, emit: Emit):
    settings = Settings.load(root)
    async with connect_gateway(
        settings.mcp_endpoint, settings.team_api_key, Contracts(root / "contracts" / "schemas")
    ) as raw:
        yield ResilientGateway(AttemptSource(raw, emit))


def answer_from_output(question: str, output: dict | None) -> str:
    if output is None:
        return "Chưa có kết quả điều tra trong cuộc hội thoại này. Hãy chạy một case trước."
    normalized = unicodedata.normalize("NFKD", question.lower()).encode("ascii", "ignore").decode()
    if any(word in normalized for word in ("hoan", "refund", "bao nhieu", "amount")):
        return (
            f"Case {output['case_id']}: đề xuất hoàn "
            f"{output['financial_resolution']['recommended_refund_brl']:.2f} BRL; "
            f"trạng thái {output['assessment']['case_status']}."
        )
    if any(word in normalized for word in ("trach nhiem", "responsib", "party", "ai chiu")):
        parties = output["root_cause_analysis"]["responsible_parties"]
        return "Bên chịu trách nhiệm theo output: " + "; ".join(
            p["party_type"] + (f" ({p['party_id']})" if p["party_id"] else " (chưa có ID cụ thể)")
            for p in parties
        )
    if any(word in normalized for word in ("bang chung", "evidence", "ref")):
        return "Evidence đã trích trong output: " + (
            ", ".join(output["evidence_refs"]) or "chưa có"
        )
    if any(word in normalized for word in ("ket luan", "issue", "tom tat", "status")):
        return (
            f"{output['case_id']}: {output['assessment']['primary_issue']}; "
            f"confidence {output['assessment']['confidence']:.2f}."
        )
    return (
        "Output hiện có không đủ thông tin để trả lời câu hỏi này. "
        "Tôi chỉ dùng kết quả đã điều tra."
    )


class RunService:
    def __init__(self, root: Path, *, gateway_factory=live_gateway, solver=solve_case):
        self.root = root.resolve()
        self.gateway_factory, self.solver = gateway_factory, solver
        self.sessions: OrderedDict[str, dict] = OrderedDict()
        self.running: set[str] = set()

    async def stream(self, request: RunAgentInput):
        yield RunStartedEvent(thread_id=request.thread_id, run_id=request.run_id)
        if not IDENTIFIER.fullmatch(request.thread_id) or not IDENTIFIER.fullmatch(request.run_id):
            yield RunErrorEvent(message="threadId/runId không hợp lệ", code="INVALID_ID")
            return
        if request.thread_id in self.running:
            yield RunErrorEvent(
                message="Thread này đang chạy. Chờ kết thúc trước khi gửi tiếp.", code="THREAD_BUSY"
            )
            return
        props = request.forwarded_props or {}
        if not isinstance(props, dict) or props.get("mode", "investigate") not in {
            "investigate",
            "chat",
        }:
            yield RunErrorEvent(message="Chế độ yêu cầu không hợp lệ", code="INVALID_MODE")
            return
        mode = props.get("mode", "investigate")
        self.running.add(request.thread_id)
        producer = None
        try:
            cached = self.sessions.get(request.thread_id, {"output": None, "timeline": []})
            if mode == "investigate":
                self.sessions.pop(request.thread_id, None)
                cached = {"output": None, "timeline": []}
            yield StateSnapshotEvent(
                snapshot={"status": "running", "error": None, **copy.deepcopy(cached)}
            )
            queue: asyncio.Queue[BaseEvent] = asyncio.Queue()
            producer = asyncio.create_task(self._produce(request, props, cached, queue.put_nowait))
            while True:
                event = await queue.get()
                yield event
                if event.type in {"RUN_FINISHED", "RUN_ERROR"}:
                    break
            await producer
        finally:
            if producer is not None:
                if not producer.done():
                    producer.cancel()
                with suppress(asyncio.CancelledError):
                    await producer
            self.running.discard(request.thread_id)

    def text(self, emit: Emit, text: str):
        message_id = "msg_" + uuid4().hex
        emit(TextMessageStartEvent(message_id=message_id, role="assistant"))
        emit(TextMessageContentEvent(message_id=message_id, delta=text))
        emit(TextMessageEndEvent(message_id=message_id))

    async def _produce(self, request: RunAgentInput, props: dict, cached: dict, emit: Emit):
        trace = None
        try:
            if props.get("mode", "investigate") == "chat":
                question = next(
                    (
                        m.content
                        for m in reversed(request.messages)
                        if m.role == "user" and isinstance(m.content, str)
                    ),
                    "",
                )
                self.text(emit, answer_from_output(question, cached["output"]))
                emit(StateDeltaEvent(delta=[{"op": "replace", "path": "/status", "value": "done"}]))
            else:
                case_id = validate_case_id(props.get("caseId", ""))
                cases = load_case_set(self.root)
                if case_id not in cases.cases:
                    raise ValueError("Case ID is not in the input inventory")
                contracts = Contracts(self.root / "contracts" / "schemas")
                writer = TraceWriter(
                    self.root / "traces" / f"agui-trace-{uuid4().hex}.jsonl", contracts
                )
                trace = ObservingTrace(writer, emit)
                trace.emit(case_id=case_id, event_type="case_received", actor="coordinator")
                async with asyncio.timeout(240):
                    async with self.gateway_factory(self.root, emit) as inner:
                        gateway = ObservingGateway(inner, emit)
                        if not await gateway.list_tools():
                            raise RuntimeError("MCP returned no tools")
                        output = await self.solver(cases.cases[case_id], gateway, trace)
                contracts.validate_output(output, "AG-UI output")
                if output["case_id"] != case_id:
                    raise ValueError("Solver returned another case")
                trace.emit(case_id=case_id, event_type="case_finalized", actor="coordinator")
                trace.close_steps()
                emit(
                    StateDeltaEvent(
                        delta=[
                            {"op": "replace", "path": "/output", "value": output},
                            {"op": "replace", "path": "/status", "value": "done"},
                        ]
                    )
                )
                self.sessions[request.thread_id] = copy.deepcopy(
                    {"output": output, "timeline": trace.timeline}
                )
                self.sessions.move_to_end(request.thread_id)
                while len(self.sessions) > 128:
                    self.sessions.popitem(last=False)
                self.text(
                    emit,
                    answer_from_output("kết luận", output)
                    + " "
                    + answer_from_output("hoàn bao nhiêu", output),
                )
            emit(RunFinishedEvent(thread_id=request.thread_id, run_id=request.run_id))
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            if trace is not None:
                trace.close_steps()
            if isinstance(exc, NotImplementedError):
                code, message = "SOLVER_NOT_IMPLEMENTED", "solve_case chưa được triển khai."
            elif isinstance(exc, GatewayError):
                code = "MCP_UNAVAILABLE"
                message = f"Nguồn MCP {exc.tool_name} không khả dụng sau retry ({exc.kind})."
            elif isinstance(exc, TimeoutError):
                code, message = "RUN_TIMEOUT", "Điều tra vượt quá giới hạn 240 giây."
            elif isinstance(exc, ValueError | KeyError | TypeError):
                code, message = "INVALID_CASE_OR_RESULT", "Case, dữ liệu hoặc kết quả không hợp lệ."
            else:
                code, message = "SOLVER_ERROR", "Điều tra gặp lỗi; xem log backend để chẩn đoán."
            emit(
                StateDeltaEvent(
                    delta=[
                        {"op": "replace", "path": "/status", "value": "error"},
                        {"op": "replace", "path": "/error", "value": message},
                    ]
                )
            )
            emit(RunErrorEvent(message=message, code=code))


def create_app(root: Path | None = None, *, service: RunService | None = None) -> Starlette:
    root = (root or Path.cwd()).resolve()
    service = service or RunService(root)

    async def index(request: Request):
        return HTMLResponse(Path(__file__).with_name("index.html").read_text(encoding="utf-8"))

    async def cases(request: Request):
        return JSONResponse({"case_ids": list(load_case_set(root).case_ids)})

    async def run(request: Request):
        origin = request.headers.get("origin")
        if origin and origin != str(request.base_url).rstrip("/"):
            return JSONResponse({"error": "Cross-origin request refused"}, status_code=403)
        try:
            payload = RunAgentInput.model_validate(await request.json())
        except (ValidationError, ValueError):
            return JSONResponse({"error": "Invalid RunAgentInput"}, status_code=422)
        encoder = EventEncoder(accept="text/event-stream")

        async def encoded():
            # Explicitly close the producer when the browser aborts the fetch.
            stream = service.stream(payload)
            try:
                async for event in stream:
                    yield encoder.encode(event)
            finally:
                await stream.aclose()

        return StreamingResponse(
            encoded(),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
        )

    return Starlette(
        routes=[
            Route("/", index),
            Route("/api/cases", cases),
            Route("/api/agui", run, methods=["POST"]),
        ]
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Local AG-UI investigation and chat")
    parser.add_argument("--root", type=Path, default=Path.cwd())
    parser.add_argument("--port", type=int, default=8020)
    args = parser.parse_args()
    uvicorn.run(create_app(args.root), host="127.0.0.1", port=args.port, log_level="warning")
