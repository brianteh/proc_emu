// SPDX-License-Identifier: Apache-2.0
// Formal harness: config width clamps, CRC mask/linearity and stuffer range.
`default_nettype none

module config_crc_formal (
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
  wire [8:0]  dbg_crc_ctrl;
  wire [5:0]  dbg_crc_w;
  wire [31:0] dbg_crc_poly, dbg_crc_mask, dbg_crc_poly_m;
  wire [31:0] dbg_crc_base_m, dbg_crc_fb0, dbg_crc_fb1;
  wire [3:0]  dbg_stuff_thr;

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
      .dbg_crc_ctrl(dbg_crc_ctrl), .dbg_crc_w(dbg_crc_w),
      .dbg_crc_poly(dbg_crc_poly), .dbg_crc_mask(dbg_crc_mask),
      .dbg_crc_poly_m(dbg_crc_poly_m), .dbg_crc_base_m(dbg_crc_base_m),
      .dbg_crc_fb0(dbg_crc_fb0), .dbg_crc_fb1(dbg_crc_fb1),
      .dbg_stuff_thr(dbg_stuff_thr)
  );

  initial assume (!rst_n);

  always @(posedge clk) begin
    if (rst_n) begin
      // CRC_CTRL[5:0] is programmed to 1..32 (0 maps to 1, >32 clamps to
      // 32).  Reset holds 0, which decodes to an all-zero mask; no reachable
      // state has a width above 32.
      assert (dbg_crc_ctrl[5:0] <= 6'd32);
      // Feed toggle (CRC_OP imm=3) touches only bit 7, so a width of 0
      // (reset value) can coexist with non-zero init/feed/reflect bits;
      // the mask rules below still hold for that reset state.

      // The per-bit width mask is contiguous: width W enables bits [W-1:0].
      if (dbg_crc_ctrl[5:0] == 6'd0)
        assert (dbg_crc_mask == 32'd0);
      else if (dbg_crc_ctrl[5:0] == 6'd32)
        assert (dbg_crc_mask == 32'hFFFF_FFFF);
      else
        assert (dbg_crc_mask == ((32'd1 << dbg_crc_ctrl[5:0]) - 32'd1));

      // Both feedback candidates and the masked polynomial/base terms stay
      // inside the programmed width, and fb1 is fb0 with the polynomial
      // XORed in (linearity of the serial CRC step).
      assert (dbg_crc_poly_m == (dbg_crc_poly & dbg_crc_mask));
      assert ((dbg_crc_base_m & ~dbg_crc_mask) == 32'd0);
      assert ((dbg_crc_poly_m & ~dbg_crc_mask) == 32'd0);
      assert ((dbg_crc_fb0 & ~dbg_crc_mask) == 32'd0);
      assert ((dbg_crc_fb1 & ~dbg_crc_mask) == 32'd0);
      assert (dbg_crc_fb1 == (dbg_crc_fb0 ^ dbg_crc_poly_m));
      assert (dbg_crc_w == dbg_crc_ctrl[5:0]);

      // Stuff threshold: explicit 1..15 override, else USB=6 / CAN=5 /
      // never=15.  It is never zero for any decoded codec configuration.
      assert (dbg_stuff_thr >= 4'd1);
      assert (dbg_stuff_thr <= 4'd15);
    end
  end

endmodule
`default_nettype wire
