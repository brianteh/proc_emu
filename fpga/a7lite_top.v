/*
 * a7lite_top.v — MicroPhase A7-Lite (XC7Z010) bench top for tt_um_protoemu.
 *
 * The ASIC has 24 digital pins (8 in, 8 out, 8 bidirectional) plus clk and
 * reset; this top brings all 24 to the GPIO1 header so an external SPI master
 * can act as the host. The design itself is unchanged: it is the same
 * tt_um_protoemu that was signed off, run at the board's 50 MHz oscillator.
 *
 * Clock: the design is signed off at 60 MHz with +1.25 ns setup margin, so
 * 50 MHz only adds margin. Nothing in the RTL is frequency-dependent, but the
 * host must scale the program's BIT_PERIOD (60 MHz cycles in the .cfg.json)
 * by clk_hz/60e6 — fpga/host_spi.py does that.
 *
 * Reset: KEY1 (AA1) is active-low; a 2-flop synchronizer plus an 8-bit
 * power-on counter holds the design in reset for ~5 us after configuration.
 *
 * SPDX-License-Identifier: Apache-2.0
 */

`default_nettype none

module a7lite_top #(
    parameter integer CLK_HZ = 50_000_000
) (
    input  wire       clk50,       // J19, 50 MHz oscillator
    input  wire       rst_btn_n,   // KEY1 / AA1, pressed = 0
    input  wire [7:0] ui_in,       // GPIO1 header: TT dedicated inputs
    output wire [7:0] uo_out,      // GPIO1 header: TT dedicated outputs
    inout  wire [7:0] uio,         // GPIO1 header: TT bidirectional pins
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
  // LED1 at ~1 Hz: the cheapest proof that the bitstream is configured and
  // the oscillator is real. Independent of the design's reset.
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

  assign led_heartbeat = hb;

endmodule

`default_nettype wire
