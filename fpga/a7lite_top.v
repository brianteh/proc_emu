/*
 * a7lite_top.v — MicroPhase A7-Lite (XC7Z010-CLG400) header bench top.
 *
 * The 24 TT pins come from the GPIO header exactly as on the chip, for an
 * external SPI master (FT232H / Raspberry Pi) acting as the host.
 *
 * PREREQUISITE: fpga/pins_7010.csv must be filled in from the board's own
 * 7010 schematic. The vendor table in fpga_board/7010 describes the
 * 7020-CLG484 variant (GPIO1 on banks 15/16); a 7010-CLG400 exposes only
 * banks 34/35, and Vivado confirms AA1/D17/... do not exist there.
 *
 * For a build that works today with no header wiring, use the self-test:
 * fpga/a7lite_selftest_top.v (see fpga/README.md).
 *
 * Clock: 50 MHz on J19, which is a valid I/O but not clock-capable on the
 * 7010; build.tcl demotes that routing rule to a warning.
 *
 * SPDX-License-Identifier: Apache-2.0
 */

`default_nettype none

module a7lite_top #(
    parameter integer CLK_HZ = 50_000_000
) (
    input  wire       clk50,       // J19, 50 MHz oscillator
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
