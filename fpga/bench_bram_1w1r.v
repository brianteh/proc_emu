/*
 * bench_bram_1w1r.v — simple dual-port BRAM (1 write port, 1 read port).
 *
 * Used by the JTAG/AXI hardware bench for the pattern memory (AXI writes,
 * playback reads) and the edge recorder memory (recorder writes, AXI
 * reads). Synchronous read with a one-cycle `rvalid` pipeline register; maps
 * to RAMB36 on the Zynq-7010.
 *
 * SPDX-License-Identifier: Apache-2.0
 */

`default_nettype none

module bench_bram_1w1r #(
    parameter integer AW = 12,
    parameter integer DW = 32
) (
    input  wire          clk,
    input  wire          we,
    input  wire [AW-1:0] waddr,
    input  wire [DW-1:0] wdata,
    input  wire          re,
    input  wire [AW-1:0] raddr,
    output reg  [DW-1:0] rdata,
    output reg           rvalid
);

  (* ram_style = "block" *) reg [DW-1:0] mem [0:(1 << AW) - 1];

  always @(posedge clk) begin
    if (we)
      mem[waddr] <= wdata;
    if (re)
      rdata <= mem[raddr];
    rvalid <= re;
  end

endmodule

`default_nettype wire
