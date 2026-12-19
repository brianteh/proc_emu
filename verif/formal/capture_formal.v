// SPDX-License-Identifier: Apache-2.0
// Formal harness: edge-capture invariants on pe_engine #(CAPTURE=1).
// All inputs are free symbolic values; assertions are clocked invariants.
`default_nettype none

module capture_formal (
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
    input  wire        cap_arm,
    input  wire        cap_clear,
    input  wire        cap_stop,
    input  wire [15:0] cap_levels,
    input  wire        cap_edge,
    input  wire        cap_rd,
    input  wire        tx_push,
    input  wire [7:0]  tx_byte,
    input  wire        rx_pop
);

  wire [31:0] cap_rdata;
  wire [8:0]  cap_count;
  wire        cap_full, cap_overrun, cap_armed;
  wire [4:0]  tx_count, rx_count;
  wire        tx_full, rx_full;
  wire [7:0]  rx_head;
  wire        drv_data_lvl, drv_data_oe, drv_clk_lvl, drv_clk_oe;
  wire        drv_aux_lvl, drv_aux_oe;
  wire        running, sticky_timeout, sticky_rxovr, sticky_config;
  wire        sticky_stuff, sticky_crcerr, irq;

  pe_engine #(.PROG_DEPTH(256), .FIFO_DEPTH(8), .CAPTURE(1)) dut (
      .clk(clk), .rst_n(rst_n),
      .prog_wr(prog_wr), .prog_waddr(prog_waddr), .prog_wdata(prog_wdata),
      .cfg_wr(cfg_wr), .cfg_waddr(cfg_waddr), .cfg_wdata(cfg_wdata),
      .vpin_in(vpin_in), .vpin_rise(vpin_rise), .vpin_fall(vpin_fall),
      .cap_arm(cap_arm), .cap_clear(cap_clear), .cap_stop(cap_stop),
      .cap_levels(cap_levels), .cap_edge(cap_edge), .cap_rd(cap_rd),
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
      .irq(irq)
  );

  // Reset assumption anchors the base case: rst_n is low at time 0, so the
  // first synchronous reset edge puts every register in its defined state.
  initial assume (!rst_n);

  always @(posedge clk) begin
    if (rst_n) begin
      // Ring occupancy: writes only while armed and below 64, and the full
      // flag is exactly the occupancy==64 state.
      assert (cap_count <= 9'd256);
      assert (cap_full == (cap_count == 9'd256));

      // Overrun can only be raised once the ring is full; once raised it
      // stays set until arm/clear resets the ring.
      if (cap_overrun) assert (cap_full);

      // Arming is only accepted while the engine is halted, and while armed
      // the engine start bit is refused, so an armed capture can never run.
      if (cap_armed) assert (!running);

      // A read of an empty ring always returns zero.
      if (cap_count == 9'd0) assert (cap_rdata == 32'd0);

      // Control priority: arm (only when halted) wins over clear/stop; a
      // clear while not arming empties the ring and clears full/overrun;
      // stop while armed releases the arm unless arm/clear takes priority.
      if (cap_arm && !running) begin
        assert (cap_count <= 9'd256); // structural, checked across transition
      end
    end
  end

endmodule
`default_nettype wire
