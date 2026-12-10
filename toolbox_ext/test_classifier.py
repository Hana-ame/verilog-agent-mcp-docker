"""Self-test for rtl_classifier and slim_mcp_server allowlist."""

from __future__ import annotations

import json
import tempfile
from pathlib import Path

from toolbox_ext.rtl_classifier import classify_buses, classify_fifos, classify_registers
from toolbox_ext.slim_mcp_server import handle_message

SAMPLE_SV = """
module dma_channel_demo #(
    parameter int AW = 16,
    parameter int DW = 32,
    parameter int DEPTH = 16
) (
    input  logic          pclk,
    input  logic          presetn,
    input  logic          psel,
    input  logic          penable,
    input  logic          pwrite,
    input  logic [AW-1:0] paddr,
    input  logic [DW-1:0] pwdata,
    output logic          pready,
    output logic [DW-1:0] prdata,
    input  logic          wr_clk,
    input  logic          rd_clk,
    input  logic          wr_en,
    input  logic          rd_en,
    input  logic [DW-1:0] din,
    output logic [DW-1:0] dout,
    output logic          full,
    output logic          empty
);
    typedef enum logic [1:0] {IDLE, RUN, DONE} state_t;
    state_t state, next_state;

    logic [31:0] cfg_ctrl;
    logic [31:0] status_irq;
    logic [1:0]  rst_sync;
    logic [DW-1:0] data_d1;
    logic [3:0]  wr_ptr;
    logic [3:0]  rd_ptr;
    logic [3:0]  wr_ptr_gray;
    logic [DW-1:0] mem [0:DEPTH-1];

    // CSR register block
    always_ff @(posedge pclk or negedge presetn) begin
        if (!presetn) begin
            cfg_ctrl   <= '0;
            status_irq <= '0;
        end else if (psel && penable && pwrite) begin
            cfg_ctrl   <= pwdata;
            status_irq <= pwdata;
        end
    end

    // FSM + CDC sync + pipeline + counter
    always_ff @(posedge wr_clk or negedge presetn) begin
        if (!presetn) begin
            state    <= IDLE;
            rst_sync <= 2'b00;
            data_d1  <= '0;
            wr_ptr   <= '0;
        end else begin
            state    <= next_state;
            rst_sync <= {rst_sync[0], 1'b1};
            data_d1  <= din;
            if (wr_en && !full) begin
                mem[wr_ptr] <= din;
                wr_ptr <= wr_ptr + 1'b1;
            end
        end
    end

    always_ff @(posedge rd_clk or negedge presetn) begin
        if (!presetn) begin
            rd_ptr <= '0;
        end else if (rd_en && !empty) begin
            rd_ptr <= rd_ptr + 1'b1;
        end
    end

    always_comb begin
        case (state)
            IDLE: next_state = RUN;
            RUN:  next_state = DONE;
            default: next_state = IDLE;
        endcase
    end

    // FWFT combinational read
    assign dout = mem[rd_ptr];

    // Vendor IP FIFO instantiation example
    xpm_fifo_sync #(
        .FIFO_READ_LATENCY(0)
    ) u_cmd_fifo (
        .wr_clk(pclk),
        .din(pwdata)
    );
endmodule
"""


def run_tests() -> None:
    with tempfile.TemporaryDirectory() as td:
        sv_path = Path(td) / "dma_channel_demo.sv"
        sv_path.write_text(SAMPLE_SV, encoding="utf-8")

        # 1. Test bus classification
        b_res = classify_buses(str(sv_path))
        assert b_res["ok"], f"classify_buses failed: {b_res}"
        assert b_res["data"]["bus_count"] >= 1, f"Expected APB bus: {b_res}"
        print("[PASS] classify_buses:", json.dumps(b_res["data"]["summary_by_category"]))

        # 2. Test register classification
        r_res = classify_registers(str(sv_path))
        assert r_res["ok"], f"classify_registers failed: {r_res}"
        cats = {r["name"]: r["category"] for r in r_res["data"]["registers"]}
        assert cats.get("state") == "fsm_state", cats
        assert cats.get("rst_sync") == "cdc_sync", cats
        assert cats.get("wr_ptr") == "counter_ptr", cats
        assert cats.get("cfg_ctrl") == "csr_config", cats
        assert cats.get("status_irq") == "csr_status", cats
        assert cats.get("data_d1") == "pipeline", cats
        print("[PASS] classify_registers:", json.dumps(r_res["data"]["summary_by_category"]))

        # 3. Test FIFO classification
        f_res = classify_fifos(str(sv_path))
        assert f_res["ok"], f"classify_fifos failed: {f_res}"
        ftypes = {f["name"]: f["fifo_type"] for f in f_res["data"]["fifos"]}
        assert ftypes.get("u_cmd_fifo") == "vendor_ip_sync_fifo", ftypes
        assert ftypes.get("mem") == "rtl_async_fifo", ftypes
        mem_fifo = [f for f in f_res["data"]["fifos"] if f["name"] == "mem"][0]
        assert mem_fifo["read_mode"] == "fwft", mem_fifo
        print("[PASS] classify_fifos:", json.dumps(f_res["data"]["summary_by_type"]))

        # 4. Test strict MCP allowlist (must expose ONLY 5 tools and reject others)
        list_resp = handle_message({"jsonrpc": "2.0", "id": 1, "method": "tools/list"})
        tool_names = [t["name"] for t in list_resp["result"]["tools"]]
        assert tool_names == [
            "resolve_deps",
            "extract_interfaces",
            "classify_buses",
            "classify_registers",
            "classify_fifos",
        ], f"Unexpected exposed tools: {tool_names}"

        blocked = handle_message({
            "jsonrpc": "2.0",
            "id": 2,
            "method": "tools/call",
            "params": {"name": "run_mutation", "arguments": {}},
        })
        assert blocked["result"]["isError"] is True, f"Blocked tool should return isError: {blocked}"
        print("[PASS] slim_mcp_server allowlist:", tool_names)


if __name__ == "__main__":
    run_tests()
