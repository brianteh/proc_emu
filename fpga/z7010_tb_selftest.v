// z7010_tb_selftest.v — simulation check for the 3-pin FPGA self-test build.
//
//   iverilog -g2012 -DPE_SRAM_BEHAV -o /tmp/st.vvp \
//       src/project.v src/pe_top.v src/pe_engine.v src/pe_sram_256x32.v \
//       src/pe_sync.v src/spi_slave.v fpga/selftest_spi.v \
//       fpga/z7010_selftest_top.v fpga/z7010_tb_selftest.v
//   vvp /tmp/st.vvp          # prints SELFTEST PASS / SELFTEST FAIL
//
// The self-test drives the design's real host SPI port, so this is the same
// check that LED2 performs in the bitstream. Add -DDEBUG for a trace.

`timescale 1ns / 1ps
`default_nettype none

module tb_selftest;

  reg clk = 1'b0;
  always #10 clk = ~clk;          // 50 MHz

  wire led_hb, led_status;

  z7010_selftest_top #(.CLK_HZ(50_000_000)) dut (
      .clk50        (clk),
      .led_heartbeat(led_hb),
      .led_status   (led_status)
  );

`ifdef DEBUG
  reg [3:0] dbg_stage = 4'hf;
  always @(posedge clk) begin
    if (dut.u_selftest.stage != dbg_stage) begin
      dbg_stage <= dut.u_selftest.stage;
      $display("%t stage=%0d rdata=%08x status=%b",
               $time, dut.u_selftest.stage, dut.u_selftest.m_rdata, led_status);
    end
  end
`endif

  initial begin
    #400_000;                     // power-on hold + three transactions
    if (dut.u_selftest.pass && !dut.u_selftest.fail) begin
      $display("SELFTEST PASS");
    end else begin
      $display("SELFTEST FAIL (pass=%b fail=%b stage=%0d)",
               dut.u_selftest.pass, dut.u_selftest.fail,
               dut.u_selftest.stage);
    end
    $finish;
  end

endmodule

`default_nettype wire
