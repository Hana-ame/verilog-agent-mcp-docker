"""Self-test verifying:
1. classify_buses / classify_registers / classify_fifos are registered and executable
   directly inside fpga_toolbox.registry (implementation lives in fpga_toolbox).
2. slim_mcp.server exposes ONLY the 5 allowlisted tools and blocks all other
   fpga_toolbox tools (e.g. run_mutation).
"""

from __future__ import annotations

import json
import tempfile
from pathlib import Path

from fpga_toolbox.registry import TOOL_REGISTRY, call_tool

from .server import ALLOWLIST, handle_message

SAMPLE_SV = """\
module demo_top #(
    parameter int DATA_W = 32,
    parameter int ADDR_W = 12
) (
    input  logic              pclk,
    input  logic              presetn,
    input  logic              wr_clk,
    input  logic              rd_clk,
    // APB slave bus
    input  logic              psel,
    input  logic              penable,
    input  logic              pwrite,
    input  logic [ADDR_W-1:0] paddr,
    input  logic [DATA_W-1:0] pwdata,
    output logic [DATA_W-1:0] prdata,
    output logic              pready,
    // AXI4-Stream master
    output logic [DATA_W-1:0] m_axis_tdata,
    output logic              m_axis_tvalid,
    input  logic              m_axis_tready,
    output logic              m_axis_tlast,
    // FIFO sideband
    input  logic              wr_en,
    input  logic              rd_en,
    output logic              fifo_full,
    output logic              fifo_empty
);
    logic [31:0] cfg_ctrl;
    logic [31:0] irq_status;
    logic [1:0]  fsm_state;
    logic [1:0]  req_sync;
    logic [7:0]  beat_cnt;
    logic [31:0] data_pipe_d1;
    logic [31:0] mem [0:15];
    logic [4:0]  wr_ptr_gray;
    logic [4:0]  rd_ptr_gray;

    always_ff @(posedge pclk or negedge presetn) begin
        if (!presetn) begin
            cfg_ctrl   <= 32'd0;
            irq_status <= 32'd0;
        end else begin
            if (psel && penable && pwrite) begin
                cfg_ctrl <= pwdata;
            end
            irq_status <= irq_status;
        end
    end

    always_ff @(posedge pclk or negedge presetn) begin
        if (!presetn) begin
            fsm_state    <= 2'd0;
            req_sync     <= 2'd0;
            beat_cnt     <= 8'd0;
            data_pipe_d1 <= 32'd0;
        end else begin
            req_sync     <= {req_sync[0], wr_en};
            beat_cnt     <= beat_cnt + 8'd1;
            data_pipe_d1 <= pwdata;
            case (fsm_state)
                2'd0: fsm_state <= 2'd1;
                default: fsm_state <= 2'd0;
            endcase
        end
    end

    always_ff @(posedge wr_clk) begin
        wr_ptr_gray <= wr_ptr_gray + 5'd1;
    end

    always_ff @(posedge rd_clk) begin
        rd_ptr_gray <= rd_ptr_gray + 5'd1;
    end

    assign prdata = mem[rd_ptr_gray[3:0]];
    assign pready = 1'b1;

    xpm_fifo_async #(
        .FIFO_READ_LATENCY(0),
        .READ_MODE("fwft")
    ) u_async_fifo (
        .wr_clk(wr_clk),
        .rd_clk(rd_clk)
    );
endmodule
"""


def run_tests() -> None:
    # 1. Verify implementations live inside fpga_toolbox.registry
    for name in ALLOWLIST:
        assert name in TOOL_REGISTRY, f"{name} not registered in fpga_toolbox.registry"
    print(f"[PASS] fpga_toolbox.registry has all 5 tools (total registry size: {len(TOOL_REGISTRY)})")

    with tempfile.TemporaryDirectory() as td:
        sv_path = Path(td) / "demo_top.sv"
        sv_path.write_text(SAMPLE_SV, encoding="utf-8")

        # 2. Call new tools directly via fpga_toolbox.registry.call_tool
        bus_res = call_tool("classify_buses", {"rtl_file": str(sv_path)})
        assert bus_res["ok"], f"classify_buses failed: {bus_res}"
        cats = bus_res["data"]["summary_by_category"]
        assert "memory_mapped" in cats and "streaming" in cats, f"Unexpected bus categories: {cats}"
        print(f"[PASS] fpga_toolbox.call_tool('classify_buses'): {cats}")

        reg_res = call_tool("classify_registers", {"rtl_file": str(sv_path)})
        assert reg_res["ok"], f"classify_registers failed: {reg_res}"
        rcats = reg_res["data"]["summary_by_category"]
        for expected in ("fsm_state", "cdc_sync", "counter_ptr", "csr_config", "csr_status", "pipeline"):
            assert expected in rcats, f"Missing register category {expected} in {rcats}"
        print(f"[PASS] fpga_toolbox.call_tool('classify_registers'): {rcats}")

        fifo_res = call_tool("classify_fifos", {"rtl_file": str(sv_path)})
        assert fifo_res["ok"], f"classify_fifos failed: {fifo_res}"
        ftypes = fifo_res["data"]["summary_by_type"]
        assert "vendor_ip_async_fifo" in ftypes and "rtl_async_fifo" in ftypes, f"Unexpected FIFOs: {ftypes}"
        print(f"[PASS] fpga_toolbox.call_tool('classify_fifos'): {ftypes}")

        # 3. Verify slim_mcp.server exposes ONLY the 5 allowlisted tools
        resp = handle_message({"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}})
        tool_names = [t["name"] for t in resp["result"]["tools"]]
        assert tool_names == list(ALLOWLIST), f"Unexpected allowlist: {tool_names}"

        # 4. Verify slim_mcp.server dispatches allowed tool via fpga_toolbox.registry
        call_resp = handle_message({
            "jsonrpc": "2.0",
            "id": 2,
            "method": "tools/call",
            "params": {"name": "classify_buses", "arguments": {"rtl_file": str(sv_path)}},
        })
        assert not call_resp["result"]["isError"], f"Allowed tool failed via MCP: {call_resp}"

        # 5. Verify slim_mcp.server blocks non-allowlisted fpga_toolbox tools
        blocked = handle_message({
            "jsonrpc": "2.0",
            "id": 3,
            "method": "tools/call",
            "params": {"name": "run_mutation", "arguments": {}},
        })
        assert blocked["result"]["isError"] is True
        payload = json.loads(blocked["result"]["content"][0]["text"])
        assert "allowlist" in payload["error"].lower()
        print(f"[PASS] slim_mcp.server allowlist enforced ({len(tool_names)} tools exposed, run_mutation blocked)")


if __name__ == "__main__":
    run_tests()
