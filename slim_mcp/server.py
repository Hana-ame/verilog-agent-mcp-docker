"""Pure allowlist MCP stdio proxy for fpga_toolbox.

Contains ZERO tool implementations and ZERO custom schemas.
All tool implementations and JSON schemas live inside fpga_toolbox.registry;
this module strictly filters tools/list and tools/call to the 5 vetted tools:
  1. resolve_deps
  2. extract_interfaces
  3. classify_buses
  4. classify_registers
  5. classify_fifos
"""

from __future__ import annotations

import io
import json
import sys
from typing import Any, Dict, List

from fpga_toolbox.core.types import err_result
from fpga_toolbox.registry import TOOL_REGISTRY, call_tool

SERVER_NAME = "fpga-toolbox-slim"
SERVER_VERSION = "0.2.0"
PROTOCOL_VERSIONS = ("2025-06-18", "2025-03-26", "2024-11-05", "2024-10-07")

ALLOWLIST = (
    "resolve_deps",
    "extract_interfaces",
    "classify_buses",
    "classify_registers",
    "classify_fifos",
)


def list_allowlisted_tools() -> List[Dict[str, Any]]:
    schemas: List[Dict[str, Any]] = []
    for name in ALLOWLIST:
        meta = TOOL_REGISTRY.get(name)
        if not meta:
            raise RuntimeError(
                f"Allowlisted tool '{name}' is missing from fpga_toolbox.registry.TOOL_REGISTRY. "
                "Apply fpga_toolbox-rtl-classifier.patch to your fpga_toolbox repository first."
            )
        schemas.append({
            "name": name,
            "description": meta["description"],
            "inputSchema": meta["inputSchema"],
        })
    return schemas


def dispatch_tool(name: str, arguments: Dict[str, Any]) -> Dict[str, Any]:
    if name not in ALLOWLIST:
        return err_result(
            name,
            f"Tool '{name}' is disabled by slim MCP allowlist "
            f"(allowed: {', '.join(ALLOWLIST)}).",
        )
    return call_tool(name, arguments)


def handle_message(msg: Dict[str, Any]) -> Dict[str, Any] | None:
    msg_id = msg.get("id")
    has_id = "id" in msg
    method = msg.get("method")
    params = msg.get("params") or {}

    if method == "initialize":
        req_ver = params.get("protocolVersion")
        ver = req_ver if req_ver in PROTOCOL_VERSIONS else PROTOCOL_VERSIONS[0]
        return {
            "jsonrpc": "2.0",
            "id": msg_id,
            "result": {
                "protocolVersion": ver,
                "serverInfo": {"name": SERVER_NAME, "version": SERVER_VERSION},
                "capabilities": {"tools": {}},
            },
        }
    if method == "notifications/initialized":
        return None
    if method == "ping":
        return {"jsonrpc": "2.0", "id": msg_id, "result": {}}
    if method == "tools/list":
        return {"jsonrpc": "2.0", "id": msg_id, "result": {"tools": list_allowlisted_tools()}}
    if method == "tools/call":
        tname = params.get("name", "")
        targs = params.get("arguments") or {}
        real_stdout = sys.stdout
        buf = io.StringIO()
        try:
            sys.stdout = buf
            res = dispatch_tool(tname, targs)
        except Exception as exc:  # noqa: BLE001
            res = err_result(tname, f"{type(exc).__name__}: {exc}")
        finally:
            sys.stdout = real_stdout
            if buf.getvalue():
                sys.stderr.write(buf.getvalue())
        return {
            "jsonrpc": "2.0",
            "id": msg_id,
            "result": {
                "content": [{"type": "text", "text": json.dumps(res, ensure_ascii=False, indent=2)}],
                "isError": not bool(res.get("ok", False)),
            },
        }
    if not has_id:
        return None
    return {
        "jsonrpc": "2.0",
        "id": msg_id,
        "error": {"code": -32601, "message": f"Method not found: {method}"},
    }


def serve_stdio() -> int:
    for raw_line in sys.stdin:
        line = raw_line.strip()
        if not line:
            continue
        try:
            msg = json.loads(line)
        except json.JSONDecodeError as exc:
            resp = {"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": f"Parse error: {exc}"}}
        else:
            resp = handle_message(msg)
        if resp is not None:
            sys.stdout.write(json.dumps(resp, ensure_ascii=False) + "\n")
            sys.stdout.flush()
    return 0


if __name__ == "__main__":
    raise SystemExit(serve_stdio())
