/*
 * z7010_selftest_top.v — 3-pin FPGA build for the MicroPhase Z7-Lite (7010).
 *
 * Use this while the GPIO header map is unresolved: it needs only the 50 MHz
 * oscillator and the two LEDs. The design's host SPI is driven on-chip, so a
 * steady LED2 proves the hardened netlist runs in the real bitstream.
 *
 *   LED1 (M18): 1 Hz heartbeat  -> clock + configuration alive
 *   LED2 (N18): steady on       -> self-test passed
 *               1 Hz blink      -> self-test failed (see fpga/selftest_spi.v)
 *
 * Why this exists: fpga_board/7010 carries the 7020-CLG484 pin table (GPIO1
 * on banks 15/16), which an XC7Z010-CLG400 does not have. Only J19 (clock),
 * M18 and N18 are verified valid on the 7010. See fpga/README.md.
 *
 * SPDX-License-Identifier: Apache-2.0
 */

`default_nettype none

module z7010_selftest_top #(
    parameter integer CLK_HZ = 50_000_000
) (
    input  wire clk50,          // J19, 50 MHz, not clock-capable: see build.tcl
    output wire led_heartbeat,  // M18
    output wire led_status      // N18
);

  // --------------------------------------------------------- power-on reset
  reg [1:0] rst_sync;
  reg [7:0] por_cnt;

  // Power-on values (synthesised as FF INIT on 7-series): without them the
  // POR counter would sit at x in simulation and reset would never release.
  initial begin
    rst_sync = 2'b00;
    por_cnt  = 8'd0;
  end

  always @(posedge clk50) begin
    rst_sync <= {rst_sync[0], 1'b1};
    if (!(&por_cnt))
      por_cnt <= por_cnt + 8'd1;
  end

  wire rst_n = rst_sync[1] & (&por_cnt);

  // ------------------------------------------------------------- self-test
  wire st_cs, st_sclk, st_mosi, st_pass, st_fail;
  wire [7:0] uo_out;
  wire [7:0] uio_out, uio_oe;

  // No header connected: leave the bidirectional pins undriven from outside.
  wire [7:0] uio_in = uio_oe & uio_out;

  selftest_seq u_selftest (
      .clk  (clk50),
      .rst_n(rst_n),
      .cs   (st_cs),
      .sclk (st_sclk),
      .mosi (st_mosi),
      .miso (uo_out[0]),
      .pass (st_pass),
      .fail (st_fail),
      .stage()
  );

  // ---------------------------------------------------------------- design
  tt_um_protoemu u_dut (
      .ui_in   ({5'b0, st_mosi, st_sclk, st_cs}),
      .uo_out  (uo_out),
      .uio_in  (uio_in),
      .uio_out (uio_out),
      .uio_oe  (uio_oe),
      .ena     (1'b1),
      .clk     (clk50),
      .rst_n   (rst_n)
  );

  // ------------------------------------------------------------- heartbeat
  localparam integer HB_HALF = CLK_HZ / 2;      // 1 Hz toggle

  reg [($clog2(HB_HALF) - 1):0] hb_cnt;
  reg hb;

  initial begin
    hb_cnt = {($clog2(HB_HALF)) {1'b0}};
    hb     = 1'b1;
  end

  always @(posedge clk50) begin
    if (hb_cnt == HB_HALF - 1) begin
      hb_cnt <= {($clog2(HB_HALF)) {1'b0}};
      hb     <= ~hb;
    end else begin
      hb_cnt <= hb_cnt + 1'b1;
    end
  end

  // The Z7-Lite LEDs are active low (pin low = lit).
  assign led_heartbeat = ~hb;
  assign led_status    = st_pass ? 1'b0 : (st_fail ? hb : 1'b1);

endmodule

`default_nettype wire
