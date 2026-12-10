"""Browser smoke test and reproducible screenshots against the real local MCP server."""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import os
import re
import socket
import subprocess
import sys
import tempfile
from pathlib import Path
from time import monotonic

from playwright.async_api import async_playwright, expect


def artifact_hashes(root: Path) -> dict[str, str]:
    paths = [
        *sorted((root / "outputs").glob("*.json")),
        root / "traces/trace.jsonl",
        root / "results/runs.csv",
        root / "submission/submission.zip",
        root / "src/student_agent/workflow.py",
    ]
    return {
        str(path.relative_to(root)): hashlib.sha256(path.read_bytes()).hexdigest() for path in paths
    }


async def wait_port(port: int, process: subprocess.Popen):
    deadline = monotonic() + 60
    while monotonic() < deadline:
        if process.poll() is not None:
            raise RuntimeError(f"Demo server for port {port} exited; inspect the temporary log")
        try:
            with socket.create_connection(("127.0.0.1", port), timeout=0.2):
                return
        except OSError:
            await asyncio.sleep(0.2)
    raise TimeoutError(f"Demo server on port {port} did not start")


async def demo(args):
    root = Path(__file__).resolve().parents[1]
    evidence = root / "advanced/evidence"
    evidence.mkdir(parents=True, exist_ok=True)
    before = artifact_hashes(root)
    processes, handles = [], []
    metrics = {"fault_rate": 0.05, "reviewed_cases": [], "investigation_attempts": []}
    errors = []
    try:
        specs = [
            (
                args.mcp_port,
                [
                    "student_agent.cli",
                    "mock-server",
                    "--fault-rate",
                    "0.05",
                    "--port",
                    str(args.mcp_port),
                ],
            ),
            (args.review_port, ["advanced.case_review.host", "--port", str(args.review_port)]),
            (args.agui_port, ["advanced.ag_ui.server", "--port", str(args.agui_port)]),
        ]
        for port, command in specs:
            # Do not connect to or stop a pre-existing service on the selected port.
            try:
                with socket.create_connection(("127.0.0.1", port), timeout=0.1):
                    raise RuntimeError(f"Port {port} is already used; choose another demo port")
            except (ConnectionRefusedError, TimeoutError):
                pass
            log = (Path(tempfile.gettempdir()) / f"day24-bonus-{port}.log").open(
                "w", encoding="utf-8"
            )
            handles.append(log)
            env = dict(os.environ, MCP_ENDPOINT=f"http://127.0.0.1:{args.mcp_port}/mcp")
            process = subprocess.Popen(
                [sys.executable, "-m", *command],
                cwd=root,
                env=env,
                stdout=log,
                stderr=log,
                creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
            )
            processes.append(process)
            await wait_port(port, process)
            print(f"Demo server ready on {port}.", flush=True)
        async with async_playwright() as playwright:
            browser_path = args.browser
            if browser_path is None:
                candidates = [
                    Path("C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe"),
                    Path("C:/Program Files/Google/Chrome/Application/chrome.exe"),
                ]
                browser_path = next((str(path) for path in candidates if path.exists()), None)
            browser = await playwright.chromium.launch(executable_path=browser_path, headless=True)
            try:
                page = await browser.new_page(
                    viewport={"width": 1440, "height": 1100}, device_scale_factor=1
                )
                page.on("pageerror", lambda error: errors.append(str(error)))
                await page.goto(f"http://127.0.0.1:{args.review_port}/")
                await expect(page.locator("#status")).to_have_text(
                    "Đã kết nối UI trong sandbox", timeout=25000
                )
                view = page.frame_locator("#sandbox").frame_locator("iframe")
                for case_id in ("L3A_MOCK_001", "L3A_MOCK_007", "L3A_MOCK_021"):
                    await page.locator("#cases").select_option(case_id)
                    await page.locator("#review").click()
                    await expect(view.locator("#case")).to_have_text(case_id)
                    metrics["reviewed_cases"].append(case_id)
                await view.locator("#reason").select_option("DATA_CONFLICT")
                await view.locator("#flag").click()
                await expect(view.locator("#flags")).to_contain_text(
                    re.compile("đánh dấu", re.IGNORECASE), timeout=15000
                )
                await expect(page.locator("#flag-count")).not_to_have_text("0 đánh dấu")
                metrics["flag_status"] = await view.locator("#flags").inner_text()
                metrics["flag_case"] = "L3A_MOCK_021"
                # Clicking inside nested frames may scroll each viewport independently.
                # Restore the top in all three documents before a full-page capture.
                await view.locator("body").evaluate("() => window.scrollTo(0, 0)")
                await (
                    page.frame_locator("#sandbox")
                    .locator("body")
                    .evaluate("() => window.scrollTo(0, 0)")
                )
                await page.evaluate("window.scrollTo(0, 0)")
                # Chromium may leave out-of-viewport, cross-origin iframe tiles blank
                # in fullPage screenshots. Paint the entire host in one viewport.
                review_height = await page.locator("body").evaluate("body => body.scrollHeight")
                await page.set_viewport_size({"width": 1440, "height": min(6000, review_height)})
                await expect(view.locator("#case")).to_be_in_viewport()
                await expect(view.locator("#timeline tr").last).to_be_in_viewport()
                await page.screenshot(path=evidence / "mcp-apps-review.png", full_page=True)
                print(
                    "MCP Apps: reviewed 3 cases, flagged case 021, screenshot captured.", flush=True
                )

                await page.set_viewport_size({"width": 1440, "height": 1100})
                await page.goto(f"http://127.0.0.1:{args.agui_port}/")
                await page.locator("#case-id").fill("L3A_MOCK_021")
                # Retry is probabilistic at fault=0.05. Repeat only the bonus demo, never
                # the submission experiment, until one actual retry can be demonstrated.
                for number in range(1, 41):
                    await page.locator("#investigate").click()
                    await page.wait_for_function(
                        "['done','error'].includes(window.bonusDemo.getState().status) "
                        "&& !document.getElementById('investigate').disabled",
                        timeout=240000,
                    )
                    state = await page.evaluate("window.bonusDemo.getState()")
                    events = await page.evaluate("window.bonusDemo.getEvents()")
                    retry_events = [
                        e
                        for e in events
                        if e["type"] == "CUSTOM"
                        and e["name"] == "mcp_attempt"
                        and e["value"]["status"] == "retrying"
                    ]
                    metrics["investigation_attempts"].append(
                        {
                            "demo_run": number,
                            "status": state["status"],
                            "retries": len(retry_events),
                        }
                    )
                    if state["status"] == "done" and retry_events:
                        break
                else:
                    raise AssertionError("No successful retry demo in 40 attempts; rerun the demo")
                assert state["output"]["case_id"] == "L3A_MOCK_021"
                assert state["output"]["financial_resolution"]["recommended_refund_brl"] == 14.1
                tools_before = sum(e["type"] == "TOOL_CALL_START" for e in events)
                finished_before = sum(e["type"] == "RUN_FINISHED" for e in events)
                await page.locator("#question").fill("Hoàn bao nhiêu?")
                await page.locator("#send").click()
                await page.wait_for_function(
                    "count => window.bonusDemo.getEvents()"
                    ".filter(e => e.type === 'RUN_FINISHED').length "
                    "> count && !document.getElementById('send').disabled",
                    arg=finished_before,
                    timeout=15000,
                )
                await expect(page.locator("#messages .message").last).to_contain_text("14.10 BRL")
                events = await page.evaluate("window.bonusDemo.getEvents()")
                assert sum(e["type"] == "TOOL_CALL_START" for e in events) == tools_before
                metrics["successful_demo_retries"] = len(retry_events)
                metrics["tool_calls"] = tools_before
                metrics["chat_answer"] = await page.locator("#messages .message").last.inner_text()
                metrics["timeline_events"] = len(state["timeline"])
                metrics["browser_errors"] = errors
                await page.screenshot(path=evidence / "agui-timeline-chat.png", full_page=True)
                (evidence / "agui-events.json").write_text(
                    json.dumps(events, ensure_ascii=False, indent=2), encoding="utf-8"
                )
                assert not errors, errors
                print(
                    f"AG-UI: {len(retry_events)} actual retry; chat answered from output.",
                    flush=True,
                )
            finally:
                await browser.close()
        assert artifact_hashes(root) == before, "Bonus demo changed a submission artifact"
        metrics["submission_artifacts_unchanged"] = True
        (evidence / "demo-results.json").write_text(
            json.dumps(metrics, ensure_ascii=False, indent=2), encoding="utf-8"
        )
    finally:
        for process in reversed(processes):
            process.terminate()
            try:
                process.wait(timeout=10)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=5)
        for handle in handles:
            handle.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--browser", help="Path to Chromium/Edge/Chrome (headless)")
    parser.add_argument("--mcp-port", type=int, default=8031)
    parser.add_argument("--review-port", type=int, default=8010)
    parser.add_argument("--agui-port", type=int, default=8020)
    asyncio.run(demo(parser.parse_args()))
