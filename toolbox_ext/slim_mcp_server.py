"""Slim, allowlisted MCP stdio server for fpga_toolbox.

Exposes ONLY 5 vetted, read-only structural analysis tools to prevent context
bloat and avoid exposing untested EDA/mutation/QoR tools:
  1. resolve_deps        (from fpga_toolbox #2)
  2. extract_interfaces  (from fpga_toolbox #4)
  3. classify_buses      (new)
  4. classify_registers  (new)
  5. classify_fifos      (new)
"""

from __future__ import annotations

import io
import json
import sys
from typing import Any, Callable, Dict, List

from fpga_toolbox.core.types import err_result
from fpga_toolbox.registry import TOOL_REGISTRY, call_tool

from .rtl_classifier import classify_buses, classify_fifos, classify_registers

SERVER_NAME = "fpga-toolbox-slim"
SERVER_VERSION = "0.1.0"
PROTOCOL_VERSIONS = ("2025-06-18", "2025-03-26", "2024-11-05", "2024-10-07")

# Strict allowlist from upstream fpga_toolbox
UPSTREAM_ALLOWLIST = ("resolve_deps", "extract_interfaces")

_CUSTOM_TOOLS: Dict[str, Dict[str, Any]] = {
    "classify_buses": {
        "description": (
            "Classify bus interfaces in a Verilog/SystemVerilog file into protocol categories "
            "(memory_mapped: AXI4/AXI4-Lite/APB/AHB/Wishbone; streaming: AXI4-Stream; "
            "memory_phy: DDR/HBM; high_speed_io: PCIe/Ethernet; peripheral: SPI/I2C/UART; sv_interface) "
            "with parameter-resolved port widths."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "rtl_path": {"type": "string", "description": "Path to .v or .sv file"},
                "module_name": {"type": "string", "description": "Optional target module name"},
                "backend": {
                    "type": "string",
                    "enum": ["auto", "slang", "builtin"],
                    "default": "auto",
                    "description": "Parser backend (defaults to auto: slang if installed else builtin)",
                },
            },
            "required": ["rtl_path"],
        },
        "fn": lambda args: classify_buses(
            rtl_path=args["rtl_path"],
            module_name=args.get("module_name"),
            backend=args.get("backend", "auto"),
        ),
    },
    "classify_registers": {
        "description": (
            "Classify sequential registers in a Verilog/SystemVerilog file into hardware roles: "
            "csr_config, csr_status, fsm_state, cdc_sync, pipeline, counter_ptr, and datapath_general, "
            "with clock domain, reset type, width expression, and line numbers."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "rtl_path": {"type": "string", "description": "Path to .v or .sv file"},
                "module_name": {"type": "string", "description": "Optional target module name"},
            },
            "required": ["rtl_path"],
        },
        "fn": lambda args: classify_registers(
            rtl_path=args["rtl_path"],
            module_name=args.get("module_name"),
        ),
    },
    "classify_fifos": {
        "description": (
            "Identify and classify FIFOs in a Verilog/SystemVerilog file: "
            "sync vs async (dual-clock / gray-code), FWFT vs standard read, skid_buffer, "
            "vendor IP (xpm_fifo, dcfifo, scfifo), and inferred RTL FIFOs."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "rtl_path": {"type": "string", "description": "Path to .v or .sv file"},
                "module_name": {"type": "string", "description": "Optional target module name"},
            },
            "required": ["rtl_path"],
        },
        "fn": lambda args: classify_fifos(
            rtl_path=args["rtl_path"],
            module_name=args.get("module_name"),
        ),
    },
}


def list_allowlisted_tools() -> List[Dict[str, Any]]:
    schemas: List[Dict[str, Any]] = []
    for name in UPSTREAM_ALLOWLIST:
        meta = TOOL_REGISTRY.get(name)
        if not meta:
            continue
        schemas.append({
            "name": name,
            "description": meta.get("description", ""),
            "inputSchema": meta.get("inputSchema") or meta.get("input_schema") or {"type": "object", "properties": {}},
        })
    for name, spec in _CUSTOM_TOOLS.items():
        schemas.append({
            "name": name,
            "description": spec["description"],
            "inputSchema": spec["inputSchema"],
        })
    return schemas


def dispatch_tool(name: str, arguments: Dict[str, Any]) -> Dict[str, Any]:
    if name in UPSTREAM_ALLOWLIST:
        return call_tool(name, arguments)
    if name in _CUSTOM_TOOLS:
        fn: Callable[[Dict[str, Any]], Dict[str, Any]] = _CUSTOM_TOOLS[name]["fn"]
        return fn(arguments)
    return err_result(
        name,
        f"Tool '{name}' is disabled or not in the slim MCP allowlist "
        f"(allowed: {', '.join(list(UPSTREAM_ALLOWLIST) + list(_CUSTOM_TOOLS.keys()))}).",
    )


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
