"""Small local MCP Apps host: sandbox proxy, lifecycle and visibility-aware tool bridge."""

from __future__ import annotations

import argparse
from pathlib import Path

import uvicorn
from mcp import Client
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import HTMLResponse, JSONResponse
from starlette.routing import Route

from .server import RESOURCE_URI, build_server


def create_app(root: Path | None = None) -> Starlette:
    server = build_server(root)

    async def page(request: Request):
        name = "sandbox.html" if request.url.path == "/sandbox" else "host.html"
        return HTMLResponse(
            Path(__file__).with_name(name).read_text(encoding="utf-8"),
            headers={"Cache-Control": "no-store"},
        )

    async def resource(request: Request):
        async with Client(server) as client:
            response = await client.read_resource(RESOURCE_URI)
            item = response.contents[0]
            return JSONResponse(
                {"html": item.text, "mimeType": item.mime_type, "uri": RESOURCE_URI}
            )

    async def tool(request: Request):
        # The opaque app iframe cannot fetch; it goes through the checked parent bridge.
        origin = request.headers.get("origin")
        if origin and origin != str(request.base_url).rstrip("/"):
            return JSONResponse({"error": "Cross-origin request refused"}, status_code=403)
        try:
            payload = await request.json()
            name = payload["name"]
            surface = "app" if request.url.path == "/api/app-tool" else "model"
            async with Client(server) as client:
                tools = (await client.list_tools()).tools
                declared = next((t for t in tools if t.name == name), None)
                if declared is None:
                    return JSONResponse({"error": "Unknown tool"}, status_code=404)
                visibility = (declared.meta or {}).get("ui", {}).get("visibility", ["model", "app"])
                if surface not in visibility:
                    return JSONResponse(
                        {"error": "Tool not visible to this surface"}, status_code=403
                    )
                response = await client.call_tool(name, payload.get("arguments", {}))
                return JSONResponse(response.model_dump(by_alias=True, exclude_none=True))
        except (ValueError, KeyError, TypeError):
            return JSONResponse({"error": "Invalid tool request"}, status_code=400)

    return Starlette(
        routes=[
            Route("/", page),
            Route("/sandbox", page),
            Route("/api/resource", resource),
            Route("/api/model-tool", tool, methods=["POST"]),
            Route("/api/app-tool", tool, methods=["POST"]),
        ]
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Local MCP Apps host")
    parser.add_argument("--root", type=Path, default=Path.cwd())
    parser.add_argument("--port", type=int, default=8010)
    args = parser.parse_args()
    uvicorn.run(create_app(args.root), host="127.0.0.1", port=args.port, log_level="warning")
