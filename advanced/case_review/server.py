from __future__ import annotations

import argparse
import json
import re
import threading
from collections import defaultdict
from datetime import UTC, datetime
from pathlib import Path

from mcp import types
from mcp.server.apps import Apps
from mcp.server.mcpserver import MCPServer

from student_agent.cases import CASE_ID_PATTERN

RESOURCE_URI = "ui://case-review/review.html"
REASON_PATTERN = re.compile(r"^[A-Z][A-Z0-9_]{2,79}$")


def validate_case_id(case_id: str) -> str:
    if not CASE_ID_PATTERN.fullmatch(case_id):
        raise ValueError("Invalid case_id; use the case identifier, not a file path")
    return case_id


class ReviewStore:
    def __init__(self, root: Path):
        self.root = root.resolve()
        self._flag_lock = threading.Lock()

    def output(self, case_id: str) -> dict:
        validate_case_id(case_id)
        directory = (self.root / "outputs").resolve()
        path = (directory / f"{case_id}.json").resolve()
        if not path.is_relative_to(directory):
            raise ValueError("Case path leaves the outputs directory")
        try:
            output = json.loads(path.read_text(encoding="utf-8"))
        except FileNotFoundError as exc:
            raise ValueError("Case has no saved output; run day24 first") from exc
        if output.get("case_id") != case_id:
            raise ValueError("Saved output has a mismatched case_id")
        return output

    def list_cases(self) -> dict:
        cases = []
        for path in sorted((self.root / "outputs").glob("*.json")):
            if CASE_ID_PATTERN.fullmatch(path.stem):
                output = self.output(path.stem)
                cases.append({"case_id": path.stem, **output["assessment"]})
        return {"cases": cases, "count": len(cases)}

    def review(self, case_id: str) -> dict:
        output = self.output(case_id)
        timeline = []
        consumers: dict[str, set[str]] = defaultdict(set)
        path = self.root / "traces" / "trace.jsonl"
        if path.exists():
            for line in path.read_text(encoding="utf-8").splitlines():
                if not line.strip():
                    continue
                event = json.loads(line)
                if event.get("case_id") != case_id:
                    continue
                # Only the public, observable fields; no arbitrary attributes in the UI.
                timeline.append(
                    {
                        key: event[key]
                        for key in (
                            "actor",
                            "target",
                            "event_type",
                            "decision_code",
                            "occurred_at",
                            "tool_name",
                            "evidence_refs",
                        )
                        if key in event
                    }
                )
                if event["event_type"] == "tool_result_consumed":
                    for ref in event.get("evidence_refs", []):
                        consumers[ref].add(event["actor"])
        links = [
            {
                "evidence_ref": ref,
                "consumed_by": sorted(consumers[ref]),
                "linked": bool(consumers[ref]),
            }
            for ref in output["evidence_refs"]
        ]
        return {
            "case_id": case_id,
            "assessment": output["assessment"],
            "financial_resolution": output["financial_resolution"],
            "responsible_parties": output["root_cause_analysis"]["responsible_parties"],
            "data_conflicts": output["data_conflicts"],
            "timeline": timeline,
            "evidence_refs": links,
            "unlinked_evidence_refs": [row["evidence_ref"] for row in links if not row["linked"]],
        }

    def flags(self) -> list[dict]:
        path = self.root / "review" / "flags.jsonl"
        if not path.exists():
            return []
        return [
            json.loads(line)
            for line in path.read_text(encoding="utf-8").splitlines()
            if line.strip()
        ]

    def flag(self, case_id: str, reason_code: str) -> dict:
        self.output(case_id)  # Validate scope and existence before creating any file.
        if not REASON_PATTERN.fullmatch(reason_code):
            raise ValueError("reason_code must match ^[A-Z][A-Z0-9_]{2,79}$")
        with self._flag_lock:
            for flag in self.flags():
                if (flag["case_id"], flag["reason_code"]) == (case_id, reason_code):
                    return {"created": False, "flag": flag}
            flag = {
                "case_id": case_id,
                "reason_code": reason_code,
                "created_at": datetime.now(UTC).isoformat(),
            }
            path = self.root / "review" / "flags.jsonl"
            path.parent.mkdir(parents=True, exist_ok=True)
            with path.open("a", encoding="utf-8") as handle:
                handle.write(json.dumps(flag, ensure_ascii=False) + "\n")
            return {"created": True, "flag": flag}


def result(data: dict, summary: str) -> types.CallToolResult:
    return types.CallToolResult(
        content=[types.TextContent(type="text", text=summary)], structured_content=data
    )


def build_server(root: Path | None = None) -> MCPServer:
    store = ReviewStore(root or Path.cwd())
    apps = Apps()
    apps.add_html_resource(
        RESOURCE_URI,
        Path(__file__).with_name("review.html").read_text(encoding="utf-8"),
        name="case-review",
        title="Case review",
        prefers_border=True,
    )

    @apps.tool(resource_uri=RESOURCE_URI, description="Review a saved case and evidence links")
    def review_case(case_id: str) -> types.CallToolResult:
        data = store.review(case_id)
        assessment = data["assessment"]
        financial = data["financial_resolution"]
        return result(
            data,
            f"{case_id}: {assessment['primary_issue']}; "
            f"refund {financial['recommended_refund_brl']:.2f} BRL; "
            f"{len(data['timeline'])} trace events; "
            f"{len(data['unlinked_evidence_refs'])} unlinked evidence refs.",
        )

    @apps.tool(
        resource_uri=RESOURCE_URI,
        visibility=["app"],
        description="Flag a saved case for human review; never changes the output",
    )
    def flag_case(case_id: str, reason_code: str) -> types.CallToolResult:
        data = store.flag(case_id, reason_code)
        return result(
            data,
            f"{case_id}: flag {reason_code} "
            + ("saved." if data["created"] else "already saved; no duplicate."),
        )

    server = MCPServer("case-review", extensions=[apps])

    @server.tool(description="List saved cases available for review")
    def list_cases() -> types.CallToolResult:
        data = store.list_cases()
        return result(data, f"{data['count']} saved cases available for review.")

    @server.tool(description="List the human review flags")
    def list_flagged() -> types.CallToolResult:
        flags = store.flags()
        return result({"flags": flags}, f"{len(flags)} human review flags saved.")

    return server


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Case review MCP Apps server (stdio)")
    parser.add_argument("--root", type=Path, default=Path.cwd())
    build_server(parser.parse_args().root).run()
