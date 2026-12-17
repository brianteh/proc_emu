`default_nettype none
`timescale 1ns / 1ps

/*
 * tb_top.v — unit bench for the chip top (pe_top): host SPI, register
 * file, three engines, host FIFOs and bridge. The cocotb driver owns
 * ui_in/uio_in and samples uo_out/uio_out/uio_oe.
 */

module tb_top ();

  reg clk = 1'b0;
  reg rst_n = 1'b0;
  always #5 clk = ~clk;

  reg  [7:0] ui_in  = 8'd0;
  reg  [7:0] uio_in = 8'd0;

  wire [7:0] uo_out;
  wire [7:0] uio_out;
  wire [7:0] uio_oe;

  tt_um_protoemu dut (
      .ui_in   (ui_in),
      .uo_out  (uo_out),
      .uio_in  (uio_in),
      .uio_out (uio_out),
      .uio_oe  (uio_oe),
      .ena     (1'b1),
      .clk     (clk),
      .rst_n   (rst_n)
  );

  // Wave dumping is for the zero-delay RTL runs; on gate-level/SDF runs it
  // dumps every one of the ~94 k cells and dominates runtime.
`ifndef SDF_ANNOTATE
`ifndef GL_TEST
  initial begin
    $dumpfile("tb_top.fst");
    $dumpvars(0, tb_top);
  end
`endif
`endif

  // Post-layout timing simulation: run_pls_test.sh writes sdf_annotate.vh
  // for the chosen corner and compiles with -DSDF_ANNOTATE -gspecify. The
  // default GATES run leaves this out (zero-delay gate-level sim).
`ifdef SDF_ANNOTATE
`include "sdf_annotate.vh"
`endif

  // Scalar probes of the resolved USB-LS pair pins for waveform decoders
  // whose VCD importer accepts only 1-bit channels (sigrok-cli):
  // vpin 8 = D+ (push-pull), vpin 9 = D- (open-drain with external pull-up).
  // RTL-only: the hardened netlist does not retain the `raw` bus name, so
  // guard these probes out of gate-level/SDF builds.
`ifndef GL_TEST
  wire usb_dp = dut.u_top.raw[8];
  wire usb_dm = dut.u_top.raw[9];
`endif

endmodule

`default_nettype wire
