`default_nettype none
`timescale 1ns / 1ps

/*
 * tb_engine.v — unit bench for one pe_engine + the pe_sync input stage.
 * The cocotb driver (test_engine.py) drives `raw` (19 virtual pins),
 * models the wire/pull-up behaviour, and co-simulates the RTL against the
 * Python golden model cycle by cycle.
 */

module tb_engine ();

  reg clk = 1'b0;
  reg rst_n = 1'b0;
  // Single clock driver for the whole bench. Tests must not start a second
  // cocotb Clock(): two drivers race and occasionally skip an edge, which
  // desynchronises the golden model from the RTL.
  always #5 clk = ~clk;

  // raw virtual pins (driven each cycle by the test driver)
  reg [18:0] raw = 19'd0;

  wire [18:0] sync, rise, fall;
  pe_sync #(.W(19)) u_sync (
      .clk(clk),
      .rst_n(rst_n),
      .raw(raw),
      .sync(sync),
      .rise(rise),
      .fall(fall)
  );

  // host/loader ports
  reg         prog_wr = 1'b0;
  reg  [7:0]  prog_waddr = 8'd0;
  reg  [31:0] prog_wdata = 32'd0;
  reg         cfg_wr = 1'b0;
  reg  [3:0]  cfg_waddr = 4'd0;
  reg  [31:0] cfg_wdata = 32'd0;
  reg         tx_push = 1'b0;
  reg  [7:0]  tx_byte = 8'd0;
  reg         rx_pop = 1'b0;

  wire [4:0]  tx_count, rx_count;
  wire        tx_full, rx_full;
  wire [7:0]  rx_head;
  wire        drv_data_lvl, drv_data_oe;
  wire        drv_clk_lvl, drv_clk_oe;
  wire        drv_aux_lvl, drv_aux_oe;
  wire        running, sticky_timeout, sticky_rxovr, sticky_config, irq;
  wire        sticky_stuff, sticky_crcerr;

  pe_engine #(
      .PROG_DEPTH(256),
      .FIFO_DEPTH(16)
  ) dut (
      .clk            (clk),
      .rst_n          (rst_n),
      .prog_wr        (prog_wr),
      .prog_waddr     (prog_waddr),
      .prog_wdata     (prog_wdata),
      .cfg_wr         (cfg_wr),
      .cfg_waddr      (cfg_waddr),
      .cfg_wdata      (cfg_wdata),
      .vpin_in        (sync),
      .vpin_rise      (rise),
      .vpin_fall      (fall),
      .cap_arm        (1'b0),
      .cap_clear      (1'b0),
      .cap_stop       (1'b0),
      .cap_levels     (16'd0),
      .cap_edge       (1'b0),
      .cap_rd         (1'b0),
      .cap_rdata      (),
      .cap_count      (),
      .cap_full       (),
      .cap_overrun    (),
      .cap_armed      (),
      .tx_push        (tx_push),
      .tx_byte        (tx_byte),
      .tx_count       (tx_count),
      .tx_full        (tx_full),
      .rx_pop         (rx_pop),
      .rx_count       (rx_count),
      .rx_full        (rx_full),
      .rx_head        (rx_head),
      .drv_data_lvl   (drv_data_lvl),
      .drv_data_oe    (drv_data_oe),
      .drv_clk_lvl    (drv_clk_lvl),
      .drv_clk_oe    (drv_clk_oe),
      .drv_aux_lvl    (drv_aux_lvl),
      .drv_aux_oe    (drv_aux_oe),
      .running        (running),
      .sticky_timeout (sticky_timeout),
      .sticky_rxovr   (sticky_rxovr),
      .sticky_config  (sticky_config),
      .sticky_stuff   (sticky_stuff),
      .sticky_crcerr  (sticky_crcerr),
      .irq            (irq)
  );

  initial begin
    $dumpfile("tb_engine.fst");
    $dumpvars(0, tb_engine);
  end

endmodule

`default_nettype wire
