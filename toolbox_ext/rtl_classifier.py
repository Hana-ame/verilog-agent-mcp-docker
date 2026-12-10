"""RTL structural classifier built on top of fpga_toolbox.

Classifies Verilog / SystemVerilog designs along three axes:
  1. Buses      (reuses fpga_toolbox extract_interfaces + protocol grouping)
  2. Registers  (CSR config/status, FSM state, CDC sync, pipeline, counter/ptr, datapath)
  3. FIFOs      (sync vs async, FWFT vs standard, skid buffer, vendor IP / submodule FIFO)
"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional

from fpga_toolbox.core.sv_parser import parse_sv_file
from fpga_toolbox.core.types import err_result, ok_result
from fpga_toolbox.rtl.iface_extractor import tool_extract_interfaces

# ---------------------------------------------------------------------------
# 1. Bus Classification
# ---------------------------------------------------------------------------

_BUS_CATEGORY_MAP: Dict[str, str] = {
    "axi4_full": "memory_mapped",
    "axi4": "memory_mapped",
    "axi4_lite": "memory_mapped",
    "axil": "memory_mapped",
    "apb": "memory_mapped",
    "ahb_lite": "memory_mapped",
    "ahb": "memory_mapped",
    "wishbone": "memory_mapped",
    "axi4_stream": "streaming",
    "axis": "streaming",
    "ddr3": "memory_phy",
    "ddr4": "memory_phy",
    "ddr5": "memory_phy",
    "hbm": "memory_phy",
    "pcie": "high_speed_io",
    "ethernet": "high_speed_io",
    "spi": "peripheral",
    "i2c": "peripheral",
    "uart": "peripheral",
    "sv_interface": "sv_interface",
}


def _bus_category(protocol: str) -> str:
    key = protocol.lower().replace("-", "_").strip()
    if key in _BUS_CATEGORY_MAP:
        return _BUS_CATEGORY_MAP[key]
    for prefix, cat in _BUS_CATEGORY_MAP.items():
        if key.startswith(prefix):
            return cat
    return "custom_or_generic"


def classify_buses(
    rtl_path: str,
    module_name: Optional[str] = None,
    backend: str = "auto",
) -> Dict[str, Any]:
    """Classify bus interfaces in a Verilog/SV file using fpga_toolbox extract_interfaces."""
    p = Path(rtl_path)
    if not p.is_file():
        return err_result("classify_buses", f"RTL file not found: {rtl_path}")

    raw = tool_extract_interfaces(str(p), module_name=module_name, parser_backend=backend)
    if not raw.get("ok"):
        return err_result(
            "classify_buses",
            raw.get("error") or "extract_interfaces failed",
            diagnostics=raw.get("diagnostics") or [],
        )

    data = raw.get("data") or {}
    mod_entries = data.get("modules") or []
    buses: List[Dict[str, Any]] = []
    by_category: Dict[str, List[str]] = {}
    clocks: List[Any] = []
    resets: List[Any] = []
    resolved_module_name = module_name

    for mod in mod_entries:
        if not isinstance(mod, dict):
            continue
        mname = mod.get("module_name")
        if module_name is not None and mname != module_name:
            continue
        if resolved_module_name is None:
            resolved_module_name = mname
        clocks.extend(mod.get("clocks") or [])
        resets.extend(mod.get("resets") or [])

        for idx, iface in enumerate(mod.get("interfaces") or []):
            if not isinstance(iface, dict):
                continue
            proto = str(iface.get("protocol") or iface.get("type") or "unknown")
            cat = _bus_category(proto)
            prefix = iface.get("group_prefix") or iface.get("name") or f"{proto}_{idx}"
            port_map = iface.get("port_map") or iface.get("signals") or {}
            entry = {
                "module_name": mname,
                "name": str(prefix),
                "protocol": proto,
                "category": cat,
                "role": iface.get("role") or "unknown",
                "data_width": iface.get("data_width"),
                "addr_width": iface.get("addr_width"),
                "signal_count": len(port_map),
                "port_map": port_map,
            }
            buses.append(entry)
            by_category.setdefault(cat, []).append(entry["name"])

    # Also check SV interface ports from AST directly
    asts = parse_sv_file(p, backend=backend)
    existing_names = {b["name"] for b in buses}
    for m in asts:
        if module_name is not None and m.name != module_name:
            continue
        if resolved_module_name is None:
            resolved_module_name = m.name
        for port in m.ports:
            if getattr(port, "is_interface", False) and port.name not in existing_names:
                proto = port.interface_type or "sv_interface"
                cat = _bus_category(proto)
                buses.append({
                    "module_name": m.name,
                    "name": port.name,
                    "protocol": proto,
                    "category": cat,
                    "role": port.modport or "interface_port",
                    "data_width": None,
                    "addr_width": None,
                    "signal_count": 1,
                    "port_map": {port.name: f"{proto}.{port.modport}" if port.modport else proto},
                })
                by_category.setdefault(cat, []).append(port.name)

    return ok_result(
        "classify_buses",
        {
            "file_path": str(p),
            "module_name": resolved_module_name,
            "bus_count": len(buses),
            "summary_by_category": {k: len(v) for k, v in by_category.items()},
            "buses": buses,
            "clocks": clocks,
            "resets": resets,
        },
        diagnostics=raw.get("diagnostics") or [],
    )


# ---------------------------------------------------------------------------
# Helpers for RTL Source Stripping & Block Extraction
# ---------------------------------------------------------------------------

def _strip_comments_preserve_lines(code: str) -> str:
    """Remove // and /* ... */ comments while preserving newline line numbers."""
    def _repl_block(match: re.Match[str]) -> str:
        return "\n" * match.group(0).count("\n")

    no_block = re.sub(r"/\*[\s\S]*?\*/", _repl_block, code)
    return re.sub(r"//[^\n]*", "", no_block)


def _extract_always_blocks(clean_code: str) -> List[Dict[str, Any]]:
    """Extract always / always_ff / always_comb blocks with line numbers and sensitivity."""
    blocks: List[Dict[str, Any]] = []
    pattern = re.compile(r"\b(always_ff|always_comb|always_latch|always)\b")
    for m in pattern.finditer(clean_code):
        kind = m.group(1)
        start_pos = m.start()
        start_line = clean_code.count("\n", 0, start_pos) + 1
        rest = clean_code[m.end():]

        sens = ""
        sens_match = re.match(r"\s*@\s*\(([^)]*)\)", rest)
        body_offset = m.end()
        if sens_match:
            sens = sens_match.group(1).strip()
            body_offset = m.end() + sens_match.end()

        tail = clean_code[body_offset:]
        begin_match = re.match(r"\s*\bbegin\b", tail)
        if begin_match:
            depth = 0
            end_rel = len(tail)
            for tok in re.finditer(r"\b(begin|end)\b", tail):
                if tok.group(1) == "begin":
                    depth += 1
                else:
                    depth -= 1
                    if depth == 0:
                        end_rel = tok.end()
                        break
            body = tail[:end_rel]
            end_line = clean_code.count("\n", 0, body_offset + end_rel) + 1
        else:
            semi = tail.find(";")
            end_rel = semi + 1 if semi != -1 else min(len(tail), 200)
            body = tail[:end_rel]
            end_line = clean_code.count("\n", 0, body_offset + end_rel) + 1

        is_seq = kind == "always_ff" or bool(re.search(r"\b(posedge|negedge)\b", sens))
        clk = None
        rst = None
        rst_type = "none"
        edges = re.findall(r"\b(posedge|negedge)\s+([A-Za-z_]\w*)", sens)
        if edges:
            clk = edges[0][1]
            if len(edges) >= 2:
                rst = edges[1][1]
                rst_type = "async"
            elif re.search(r"\bif\s*\(\s*!?\s*(?:[a-zA-Z0-9_]*rst[a-zA-Z0-9_]*|reset\w*)\b", body, re.I):
                m_rst = re.search(r"\bif\s*\(\s*!?\s*([a-zA-Z0-9_]*rst[a-zA-Z0-9_]*|reset\w*)\b", body, re.I)
                rst = m_rst.group(1) if m_rst else "sync_reset"
                rst_type = "sync"

        blocks.append({
            "kind": kind,
            "is_sequential": is_seq,
            "sensitivity": sens,
            "clock": clk,
            "reset": rst,
            "reset_type": rst_type,
            "start_line": start_line,
            "end_line": end_line,
            "body": body,
        })
    return blocks


def _extract_signal_decls(clean_code: str) -> Dict[str, Dict[str, Any]]:
    """Parse reg/logic/wire declarations including packed width and unpacked array depth."""
    decls: Dict[str, Dict[str, Any]] = {}
    decl_re = re.compile(
        r"^\s*(?:(?:input|output|inout)\s+)?(reg|logic|wire|bit)\s+"
        r"(?:(?:signed|unsigned)\s+)?"
        r"(\[[^\]]+\])?\s*"
        r"([A-Za-z_]\w*)\s*"
        r"(\[[^\]]+\])?\s*[;,)]",
        re.M,
    )
    for m in decl_re.finditer(clean_code):
        kind, packed, name, unpacked = m.groups()
        line = clean_code.count("\n", 0, m.start()) + 1
        decls[name] = {
            "kind": kind,
            "width_expr": packed.strip() if packed else "1",
            "unpacked_expr": unpacked.strip() if unpacked else None,
            "line": line,
        }
    return decls


# ---------------------------------------------------------------------------
# 2. Register Classification
# ---------------------------------------------------------------------------

_CSR_WRITE_COND_RE = re.compile(
    r"\b(psel|penable|pwrite|paddr|awvalid|wvalid|wstrb|reg_we|csr_we|cfg_we|wr_en_reg|bus_we)\b",
    re.I,
)
_FSM_NAME_RE = re.compile(r"(?:^|_)(state|fsm|st_cur|cur_st|cs|ns)(?:$|_)", re.I)
_CDC_NAME_RE = re.compile(r"(?:_sync\d*|_meta\d*|_cdc\d*|sync_ff|ff[12]|_s[12]$)", re.I)
_PIPE_NAME_RE = re.compile(r"(?:_d\d+|_q\d*|_r\d+|_pipe\d*|_stg\d+|_delay\d*)$", re.I)
_STATUS_NAME_RE = re.compile(r"(?:^|_)(status|stat|sr|irq|intr|int_st|err|error|flag|w1c|ovf|udf)(?:$|_)", re.I)
_CSR_NAME_RE = re.compile(r"(?:^|_)(cfg|ctrl|cr|csr|reg_|mask|en_reg|thresh|limit|base_addr)(?:$|_)", re.I)
_COUNTER_NAME_RE = re.compile(r"(?:^|_)(cnt|count|counter|ptr|wr_ptr|rd_ptr|addr_ptr|timer|timeout|idx|beat)(?:$|_)", re.I)


def classify_registers(
    rtl_path: str,
    module_name: Optional[str] = None,
) -> Dict[str, Any]:
    """Classify sequential registers in a Verilog/SV file by hardware role."""
    p = Path(rtl_path)
    if not p.is_file():
        return err_result("classify_registers", f"RTL file not found: {rtl_path}")

    raw_code = p.read_text(encoding="utf-8", errors="replace")
    clean_code = _strip_comments_preserve_lines(raw_code)
    decls = _extract_signal_decls(clean_code)
    blocks = _extract_always_blocks(clean_code)

    case_selectors = set(re.findall(r"\bcase[xz]?\s*\(\s*([A-Za-z_]\w*)\s*\)", clean_code))
    enum_names = set(re.findall(r"\benum\b[\s\S]*?\}\s*([A-Za-z_]\w*)\s*;", clean_code))

    registers: Dict[str, Dict[str, Any]] = {}

    for blk in blocks:
        if not blk["is_sequential"]:
            continue
        body = blk["body"]
        has_csr_cond = bool(_CSR_WRITE_COND_RE.search(body))

        for assign_m in re.finditer(r"\b([A-Za-z_]\w*)(?:\s*\[[^\]]+\])?\s*<=\s*([^;]+);", body):
            lhs = assign_m.group(1)
            rhs = assign_m.group(2).strip()
            if lhs in ("if", "else", "case", "begin", "end"):
                continue
            decl = decls.get(lhs, {})
            if decl.get("unpacked_expr"):
                continue

            evidence: List[str] = []
            category = "datapath_general"

            if lhs in case_selectors or lhs in enum_names or _FSM_NAME_RE.search(lhs):
                category = "fsm_state"
                if lhs in case_selectors:
                    evidence.append("used as case() selector")
                if _FSM_NAME_RE.search(lhs):
                    evidence.append("FSM naming pattern")
            elif _CDC_NAME_RE.search(lhs) or re.search(rf"\{{\s*{re.escape(lhs)}\s*\[", rhs):
                category = "cdc_sync"
                evidence.append("CDC sync naming or shift-chain assignment")
            elif re.search(rf"\b{re.escape(lhs)}\s*[+-]\s*(?:1|\d+'[bdh]0*1)\b", rhs) or _COUNTER_NAME_RE.search(lhs):
                category = "counter_ptr"
                evidence.append("increment/decrement expression or counter/pointer naming")
            elif has_csr_cond or _CSR_NAME_RE.search(lhs):
                if _STATUS_NAME_RE.search(lhs):
                    category = "csr_status"
                    evidence.append("status/irq/w1c naming in bus block")
                else:
                    category = "csr_config"
                    evidence.append("written under bus/CSR write condition or cfg/ctrl naming")
            elif _STATUS_NAME_RE.search(lhs):
                category = "csr_status"
                evidence.append("status/error/interrupt flag naming")
            elif _PIPE_NAME_RE.search(lhs):
                category = "pipeline"
                evidence.append("pipeline/delay stage naming")
            else:
                evidence.append("sequential non-blocking assignment")

            priority = {
                "fsm_state": 6,
                "cdc_sync": 5,
                "counter_ptr": 4,
                "csr_config": 3,
                "csr_status": 3,
                "pipeline": 2,
                "datapath_general": 1,
            }
            existing = registers.get(lhs)
            if existing is None or priority[category] > priority[existing["category"]]:
                registers[lhs] = {
                    "name": lhs,
                    "category": category,
                    "width_expr": decl.get("width_expr", "1"),
                    "clock": blk["clock"],
                    "reset": blk["reset"],
                    "reset_type": blk["reset_type"],
                    "decl_line": decl.get("line"),
                    "always_line": blk["start_line"],
                    "evidence": evidence,
                }

    reg_list = sorted(registers.values(), key=lambda r: (r["always_line"] or 0, r["name"]))
    summary: Dict[str, int] = {}
    for r in reg_list:
        summary[r["category"]] = summary.get(r["category"], 0) + 1

    return ok_result(
        "classify_registers",
        {
            "file_path": str(p),
            "module_name": module_name,
            "register_count": len(reg_list),
            "summary_by_category": summary,
            "registers": reg_list,
        },
    )


# ---------------------------------------------------------------------------
# 3. FIFO Classification
# ---------------------------------------------------------------------------

_VENDOR_ASYNC_FIFOS = re.compile(r"^(?:xpm_fifo_async|dcfifo|dcfifo_mixed_widths|afifo|async_fifo\w*)$", re.I)
_VENDOR_SYNC_FIFOS = re.compile(r"^(?:xpm_fifo_sync|xpm_fifo_axis|scfifo|sfifo|sync_fifo\w*)$", re.I)
_GENERIC_FIFO_MOD = re.compile(r"(?:fifo|skid_buf|skid_buffer)", re.I)


def classify_fifos(
    rtl_path: str,
    module_name: Optional[str] = None,
) -> Dict[str, Any]:
    """Identify and classify FIFO structures (vendor IP, submodules, and inferred RTL FIFOs)."""
    p = Path(rtl_path)
    if not p.is_file():
        return err_result("classify_fifos", f"RTL file not found: {rtl_path}")

    raw_code = p.read_text(encoding="utf-8", errors="replace")
    clean_code = _strip_comments_preserve_lines(raw_code)
    decls = _extract_signal_decls(clean_code)
    blocks = _extract_always_blocks(clean_code)

    fifos: List[Dict[str, Any]] = []

    _paren_body = r"(?:\([^()]*\)|[^()])*"
    inst_re = re.compile(
        rf"^\s*([A-Za-z_]\w*)\s*(?:#\s*\(({_paren_body})\)\s*)?([A-Za-z_]\w*)\s*\(({_paren_body})\)\s*;",
        re.M,
    )
    reserved = {"module", "endmodule", "if", "else", "for", "while", "case", "always", "assign", "function", "task", "generate"}
    for m in inst_re.finditer(clean_code):
        mod_type, params_str, inst_name, conns_str = m.groups()
        if mod_type in reserved:
            continue
        if not _GENERIC_FIFO_MOD.search(mod_type) and not _GENERIC_FIFO_MOD.search(inst_name):
            continue

        line = clean_code.count("\n", 0, m.start()) + 1
        has_dual_clk = bool(
            re.search(r"\.\s*(?:wr_clk|wclk|clk_wr)\b", conns_str, re.I)
            and re.search(r"\.\s*(?:rd_clk|rclk|clk_rd)\b", conns_str, re.I)
        )
        is_fwft = bool(re.search(r"\bfwft\b", (params_str or "") + " " + mod_type, re.I))

        if "skid" in mod_type.lower() or "skid" in inst_name.lower():
            fifo_type = "skid_buffer"
            clock_mode = "sync"
        elif _VENDOR_ASYNC_FIFOS.match(mod_type) or has_dual_clk or "async" in mod_type.lower():
            fifo_type = "vendor_ip_async_fifo" if mod_type.lower().startswith(("xpm_", "dcfifo")) else "submodule_async_fifo"
            clock_mode = "async"
        elif _VENDOR_SYNC_FIFOS.match(mod_type) or "sync" in mod_type.lower():
            fifo_type = "vendor_ip_sync_fifo" if mod_type.lower().startswith(("xpm_", "scfifo")) else "submodule_sync_fifo"
            clock_mode = "sync"
        else:
            fifo_type = "submodule_fifo"
            clock_mode = "async" if has_dual_clk else "sync"

        fifos.append({
            "name": inst_name,
            "source": "instantiation",
            "module_type": mod_type,
            "fifo_type": fifo_type,
            "clock_mode": clock_mode,
            "read_mode": "fwft" if is_fwft else "standard_or_unspecified",
            "line": line,
            "evidence": [f"instantiates {mod_type}"],
        })

    mem_arrays = [
        (name, info) for name, info in decls.items()
        if info.get("unpacked_expr") is not None
    ]
    has_wr_ptr = bool(re.search(r"\b(?:wr_ptr|wptr|write_ptr|head_ptr)\b", clean_code, re.I))
    has_rd_ptr = bool(re.search(r"\b(?:rd_ptr|rptr|read_ptr|tail_ptr)\b", clean_code, re.I))
    has_full_empty = bool(
        re.search(r"\b(?:full|fifo_full|o_full)\b", clean_code, re.I)
        and re.search(r"\b(?:empty|fifo_empty|o_empty)\b", clean_code, re.I)
    )

    if mem_arrays and (has_wr_ptr and has_rd_ptr or has_full_empty):
        seq_clocks = sorted({b["clock"] for b in blocks if b["is_sequential"] and b["clock"]})
        has_gray = bool(re.search(r"\b\w*gray\w*\b", clean_code, re.I))
        is_async = len(seq_clocks) >= 2 or has_gray

        for mem_name, mem_info in mem_arrays:
            is_fwft = bool(
                re.search(rf"\bassign\s+[^;]*\b{re.escape(mem_name)}\s*\[", clean_code)
            )
            has_almost = bool(re.search(r"\b(?:almost_full|almost_empty|afull|aempty|prog_full|prog_empty)\b", clean_code, re.I))
            evidence = [f"memory array {mem_name}{mem_info['unpacked_expr']}"]
            if has_wr_ptr and has_rd_ptr:
                evidence.append("wr_ptr + rd_ptr detected")
            if has_gray:
                evidence.append("gray-code pointer detected")
            if len(seq_clocks) >= 2:
                evidence.append(f"dual clocks: {', '.join(seq_clocks)}")
            if is_fwft:
                evidence.append("combinational read (FWFT)")
            if has_almost:
                evidence.append("almost_full/almost_empty threshold flags")

            fifos.append({
                "name": mem_name,
                "source": "inferred_rtl",
                "module_type": module_name or p.stem,
                "fifo_type": "rtl_async_fifo" if is_async else "rtl_sync_fifo",
                "clock_mode": "async" if is_async else "sync",
                "read_mode": "fwft" if is_fwft else "standard",
                "width_expr": mem_info["width_expr"],
                "depth_expr": mem_info["unpacked_expr"],
                "clocks": seq_clocks,
                "has_almost_flags": has_almost,
                "line": mem_info["line"],
                "evidence": evidence,
            })

    summary: Dict[str, int] = {}
    for f in fifos:
        summary[f["fifo_type"]] = summary.get(f["fifo_type"], 0) + 1

    return ok_result(
        "classify_fifos",
        {
            "file_path": str(p),
            "module_name": module_name,
            "fifo_count": len(fifos),
            "summary_by_type": summary,
            "fifos": fifos,
        },
    )


def main(argv: Optional[List[str]] = None) -> int:
    args = argv if argv is not None else sys.argv[1:]
    if len(args) < 2 or args[0] not in ("buses", "registers", "fifos", "all"):
        print("Usage: python3 -m toolbox_ext.rtl_classifier <buses|registers|fifos|all> <rtl_file> [module_name]")
        return 2
    mode, rtl_file = args[0], args[1]
    mod_name = args[2] if len(args) > 2 else None
    if mode == "buses":
        out = classify_buses(rtl_file, module_name=mod_name)
    elif mode == "registers":
        out = classify_registers(rtl_file, module_name=mod_name)
    elif mode == "fifos":
        out = classify_fifos(rtl_file, module_name=mod_name)
    else:
        out = {
            "buses": classify_buses(rtl_file, module_name=mod_name),
            "registers": classify_registers(rtl_file, module_name=mod_name),
            "fifos": classify_fifos(rtl_file, module_name=mod_name),
        }
    print(json.dumps(out, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
