// SPDX-License-Identifier: Apache-2.0
//
// pe_sram_64x32.v — program store for the SRAM variant.
//
// The engine's 64 x 32 program memory as an IHP two-port macro:
//   port A: instruction fetch (read, one-cycle latency)
//   port B: host program load (write) and chain prefetch (read)
//
// The macro is synchronous, so the fetch costs a pipeline stage in
// pe_engine (S_FETCH -> S_FETCH2). PE_SRAM_BEHAV selects a behavioural
// model with the same one-cycle latency for RTL simulation; without it the
// PDK macro is instantiated and the flow supplies its .lib/.lef/.gds.
`default_nettype none

module pe_sram_64x32 (
    input  wire        clk,
    // port A: fetch
    input  wire        a_en,
    input  wire        a_wen,
    input  wire [5:0]  a_addr,
    input  wire [31:0] a_din,
    output wire [31:0] a_dout,
    // port B: load / prefetch
    input  wire        b_en,
    input  wire        b_wen,
    input  wire [5:0]  b_addr,
    input  wire [31:0] b_din,
    output wire [31:0] b_dout
);

`ifdef PE_SRAM_BEHAV
  reg [31:0] mem [0:63];
  reg [31:0] a_q, b_q;

  always @(posedge clk) begin
    if (a_en && !a_wen) a_q <= mem[a_addr];
    if (b_en) begin
      if (b_wen) mem[b_addr] <= b_din;
      else       b_q <= mem[b_addr];
    end
  end

  assign a_dout = a_q;
  assign b_dout = b_q;
`else
  RM_IHPSG13_2P_64x32_c2 u_macro (
      .A_CLK(clk), .A_MEN(a_en), .A_WEN(a_wen), .A_REN(a_en),
      .A_ADDR(a_addr), .A_DIN(a_din), .A_DLY(1'b1), .A_DOUT(a_dout),
      .B_CLK(clk), .B_MEN(b_en), .B_WEN(b_wen), .B_REN(b_en),
      .B_ADDR(b_addr), .B_DIN(b_din), .B_DLY(1'b1), .B_DOUT(b_dout));
`endif

endmodule

`default_nettype wire
