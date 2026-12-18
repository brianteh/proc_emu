/*
 * z7010_top.v — MicroPhase Z7-Lite (XC7Z010-CLG400) header bench top.
 *
 * The 24 TT pins are constrained in fpga/z7010_header.xdc (JP1 map verified
 * against the Z7-Lite reference manual), driven by an external SPI master
 * (FT232H / Raspberry Pi / Pico 2 W) acting as the host. The earlier
 * fpga_board/7010 material is A7-Lite/7020 and does not apply to this board.
 *
 * Clock: 50 MHz on PL_CLK_50M = N18, clock-capable on the 7010-CLG400.
 *
 * SPDX-License-Identifier: Apache-2.0
 */

`default_nettype none

module z7010_top #(
    parameter integer CLK_HZ = 50_000_000
) (
    input  wire       clk50,       // N18, 50 MHz oscillator (clock-capable)
    input  wire       rst_btn_n,   // board reset, active low
    input  wire [7:0] ui_in,       // GPIO header: TT dedicated inputs
    output wire [7:0] uo_out,      // GPIO header: TT dedicated outputs
    inout  wire [7:0] uio,         // GPIO header: TT bidirectional pins
    output wire       led_heartbeat
);

  // ---------------------------------------------------------------- reset
  reg [1:0] rst_sync;
  reg [7:0] por_cnt;

  always @(posedge clk50 or negedge rst_btn_n) begin
    if (!rst_btn_n) begin
      rst_sync <= 2'b00;
      por_cnt  <= 8'h00;
    end else begin
      rst_sync <= {rst_sync[0], 1'b1};
      if (!(&por_cnt))
        por_cnt <= por_cnt + 8'd1;
    end
  end

  wire rst_n = rst_sync[1] & (&por_cnt);

  // ------------------------------------------------------- bidirectional
  wire [7:0] uio_in;
  wire [7:0] uio_out;
  wire [7:0] uio_oe;

  genvar i;
  generate
    for (i = 0; i < 8; i = i + 1) begin : g_uio
      assign uio[i]    = uio_oe[i] ? uio_out[i] : 1'bz;
      assign uio_in[i] = uio[i];
    end
  endgenerate

  // ------------------------------------------------------------- design
  tt_um_protoemu u_dut (
      .ui_in   (ui_in),
      .uo_out  (uo_out),
      .uio_in  (uio_in),
      .uio_out (uio_out),
      .uio_oe  (uio_oe),
      .ena     (1'b1),
      .clk     (clk50),
      .rst_n   (rst_n)
  );

  // ---------------------------------------------------------- heartbeat
  localparam integer HB_HALF = CLK_HZ / 2;

  reg [($clog2(HB_HALF) - 1):0] hb_cnt;
  reg hb;

  always @(posedge clk50 or negedge rst_btn_n) begin
    if (!rst_btn_n) begin
      hb_cnt <= {($clog2(HB_HALF)) {1'b0}};
      hb     <= 1'b1;
    end else if (hb_cnt == HB_HALF - 1) begin
      hb_cnt <= {($clog2(HB_HALF)) {1'b0}};
      hb     <= ~hb;
    end else begin
      hb_cnt <= hb_cnt + 1'b1;
    end
  end

  // The Z7-Lite LEDs are active low (pin low = lit).
  assign led_heartbeat = ~hb;

endmodule

`default_nettype wire
