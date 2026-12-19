// SPDX-License-Identifier: Apache-2.0
// Formal harness: TX/RX FIFO occupancy, pointer and full-flag invariants.
`default_nettype none

module fifo_formal (
    input  wire        clk,
    input  wire        rst_n,
    input  wire        prog_wr,
    input  wire [7:0]  prog_waddr,
    input  wire [31:0] prog_wdata,
    input  wire        cfg_wr,
    input  wire [3:0]  cfg_waddr,
    input  wire [31:0] cfg_wdata,
    input  wire [18:0] vpin_in,
    input  wire [18:0] vpin_rise,
    input  wire [18:0] vpin_fall,
    input  wire        tx_push,
    input  wire [7:0]  tx_byte,
    input  wire        rx_pop
);

  wire [4:0]  tx_count, rx_count;
  wire        tx_full, rx_full;
  wire [7:0]  rx_head;
  wire        drv_data_lvl, drv_data_oe, drv_clk_lvl, drv_clk_oe;
  wire        drv_aux_lvl, drv_aux_oe;
  wire        running, sticky_timeout, sticky_rxovr, sticky_config;
  wire        sticky_stuff, sticky_crcerr, irq;
  wire [31:0] cap_rdata;
  wire [8:0]  cap_count;
  wire        cap_full, cap_overrun, cap_armed;
  wire [4:0]  dbg_tx_diff, dbg_rx_diff;

  pe_engine #(.PROG_DEPTH(256), .FIFO_DEPTH(8), .CAPTURE(0)) dut (
      .clk(clk), .rst_n(rst_n),
      .prog_wr(prog_wr), .prog_waddr(prog_waddr), .prog_wdata(prog_wdata),
      .cfg_wr(cfg_wr), .cfg_waddr(cfg_waddr), .cfg_wdata(cfg_wdata),
      .vpin_in(vpin_in), .vpin_rise(vpin_rise), .vpin_fall(vpin_fall),
      .cap_arm(1'b0), .cap_clear(1'b0), .cap_stop(1'b0),
      .cap_levels(16'd0), .cap_edge(1'b0), .cap_rd(1'b0),
      .cap_rdata(cap_rdata), .cap_count(cap_count),
      .cap_full(cap_full), .cap_overrun(cap_overrun),
      .cap_armed(cap_armed),
      .tx_push(tx_push), .tx_byte(tx_byte),
      .tx_count(tx_count), .tx_full(tx_full),
      .rx_pop(rx_pop), .rx_count(rx_count), .rx_full(rx_full),
      .rx_head(rx_head),
      .drv_data_lvl(drv_data_lvl), .drv_data_oe(drv_data_oe),
      .drv_clk_lvl(drv_clk_lvl), .drv_clk_oe(drv_clk_oe),
      .drv_aux_lvl(drv_aux_lvl), .drv_aux_oe(drv_aux_oe),
      .running(running), .sticky_timeout(sticky_timeout),
      .sticky_rxovr(sticky_rxovr), .sticky_config(sticky_config),
      .sticky_stuff(sticky_stuff), .sticky_crcerr(sticky_crcerr),
      .irq(irq),
      .dbg_tx_diff(dbg_tx_diff), .dbg_rx_diff(dbg_rx_diff)
  );

  initial assume (!rst_n);

  wire [4:0] tx_occ  = (tx_full && (dbg_tx_diff == 5'd0)) ? 5'd8
                                                          : dbg_tx_diff;
  wire [4:0] rx_occ  = (rx_full && (dbg_rx_diff == 5'd0)) ? 5'd8
                                                          : dbg_rx_diff;

  always @(posedge clk) begin
    if (rst_n) begin
      // Counts never exceed FIFO_DEPTH (8 in pe_top) and the full flags are
      // exactly the count==8 states.
      assert (tx_count <= 5'd8);
      assert (rx_count <= 5'd8);
      assert (tx_full == (tx_count == 5'd8));
      assert (rx_full == (rx_count == 5'd8));

      // Pointer/count consistency: for 0..7 entries the count is the
      // wr-rd pointer distance; for a full FIFO (8 entries) the 3-bit
      // pointers wrap to equal.  This rules out pointer aliasing/over-write,
      // the F65 error class.
      assert (tx_count == tx_occ);
      assert (rx_count == rx_occ);
      if (tx_count == 5'd8) assert (dbg_tx_diff == 5'd0);
      if (rx_count == 5'd8) assert (dbg_rx_diff == 5'd0);
    end
  end

endmodule
`default_nettype wire
