// Behavioural 256x32 two-port program store for Marlin/Verilator stress tests.
// Same one-cycle read latency and four sources as src/pe_sram_256x32.v's
// PE_SRAM_BEHAV branch; Marlin does not expose Verilator -D flags, so the
// behavioural module is supplied directly here instead of defining
// PE_SRAM_BEHAV for the PDK macro branch.
`default_nettype none

module pe_sram_256x32 (
    input  wire        clk,
    input  wire        a_en,
    input  wire        a_wen,
    input  wire [7:0]  a_addr,
    input  wire [31:0] a_din,
    output wire [31:0] a_dout,
    input  wire        b_en,
    input  wire        b_wen,
    input  wire [7:0]  b_addr,
    input  wire [31:0] b_din,
    output wire [31:0] b_dout
);
  reg [31:0] mem [0:255];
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
endmodule

`default_nettype wire
