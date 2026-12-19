/*
 * pe_top.v — chip top: three protocol engines + host SPI slave + register
 * file + program loader + host FIFOs + 4x4 byte bridge.
 *
 * Pin map (24 digital pins, 19 engine virtual pins):
 *   ui_in[2:0]  host SPI CS_N, SCLK, MOSI      (input)
 *   ui_in[7:3]  engine vpins 0..4              (input-only)
 *   uio[7:0]    engine vpins 5..12             (bidirectional)
 *   uo_out[0]   host MISO                      (output)
 *   uo_out[1]   host IRQ                       (output)
 *   uo_out[7:2] engine vpins 13..18            (output-only)
 *
 * Host register map (7-bit address; the SPI transaction is 5 bytes):
 *   global 0x00..0x0F
 *     0x00 ID (RO) = 0x50450001
 *     0x01 STATUS: [0] irq, [1] htx not empty, [2] hrx not empty,
 *                  [3] bridge active, [6:4] engine running, [7] pin conflict
 *     0x02 IRQ_CLEAR / STICKY_CLR (WO, any data): clears the host IRQ
 *                  sticky, host/engine overflow stickies, and all engine
 *                  error stickies
 *     0x03 HOST_TX_DATA (WO push)
 *     0x04 HOST_RX_DATA (RO, pops)
 *     0x05 HOST_TX_STATUS: count[5:1], full[0], [6] host_tx_ovr
 *     0x06 HOST_RX_STATUS: head[15:8], count[5:1], full[0], [7:6]=0
 *     0x07 BRIDGE_EN (RW, 4 bits)
 *     0x08..0x0B ROUTE0..3 (RW): [2:0] dest, [7] valid
 *     0x0C PIN_CLASS (RW, 19 bits; 1 = open-drain)
 *     0x0D PIN_CONFLICT (RO)
 *     0x0E read: BRIDGE_EN[3:0] + sticky flags:
 *                  [4] HOST_TX_OVR, [10:8] ENG_RX_OVR0..2,
 *                  [13:11] ENG_TX_OVR0..2, [16:14] ENG_TIMEOUT0..2,
 *                  [19:17] ENG_CONFIG0..2, [22:20] ENG_STUFF0..2,
 *                  [25:23] ENG_CRCERR0..2, [31:26] = 0
 *     0x0F CAP_CTRL write / CAP_STATUS read (engine-2 capture):
 *                  CAP_STATUS: [6:0] count[6:0], [7] full, [8] overrun,
 *                  [9] armed, [11:10] count[8:7] (9-bit count, 0..256)
 *   per engine e, base 0x10 + 0x10*e
 *     +0x0..+0x8  engine config registers (same offsets as docs/ISA.md)
 *     +0x9  TX_DATA (WO push)
 *     +0xA  RX_DATA (RO, pops)
 *     +0xB  TX_STATUS (count[5:1], full[0], [6] tx_ovr)
 *     +0xC  RX_STATUS (head[15:8], count[5:1], full[0], [7:6]=0,
 *                      [16] rx_ovr, [17] timeout, [18] config,
 *                      [19] stuff, [20] crcerr, [31:21]=0)
 *     +0xD  PROG_ADDR (RW)
 *     +0xE  PROG_DATA (WO; writes prog[addr], then addr++); engine-2 read = CAP_DATA
 *     +0xF  OUT_MAP: [4:0] DATA vpin, [9:5] CLK, [14:10] AUX (31 = none)
 * Bridge sources: 0..2 = engine RX FIFOs, 3 = host TX FIFO.
 * Bridge destinations: 0..2 = engine TX FIFOs, 3 = host RX FIFO.
 * One route per source (the table has one entry per source), so two engines
 * can never subscribe to the same source. The toolchain (tools/sysgen.py)
 * additionally refuses two sources targeting one destination.
 *
 * SPDX-License-Identifier: Apache-2.0
 */

`default_nettype none
`timescale 1ns / 1ps

module pe_top #(
    parameter FIFO_DEPTH = 8,
    parameter HOST_DEPTH = 8
) (
    input  wire [7:0] ui_in,
    output wire [7:0] uo_out,
    input  wire [7:0] uio_in,
    output wire [7:0] uio_out,
    output wire [7:0] uio_oe,
    input  wire       ena,
    input  wire       clk,
    input  wire       rst_n
`ifdef FORMAL
    ,
    // Formal-only observation outputs (absent from synthesis/simulation).
    output wire [3:0] dbg_br_en,
    output wire [7:0] dbg_route0, dbg_route1, dbg_route2, dbg_route3,
    output wire       dbg_rx_pop0, dbg_rx_pop1, dbg_rx_pop2, dbg_htx_pop,
    output wire       dbg_b_tx_push0, dbg_b_tx_push1, dbg_b_tx_push2,
    output wire       dbg_b_hrx_push,
    output wire       dbg_h_tx_push0, dbg_h_tx_push1, dbg_h_tx_push2,
    output wire [4:0] dbg_rx_count0, dbg_rx_count1, dbg_rx_count2,
    output wire [4:0] dbg_tx_count0, dbg_tx_count1, dbg_tx_count2,
    output wire [4:0] dbg_htx_count, dbg_hrx_count,
    output wire [4:0] dbg_om0_d, dbg_om0_c, dbg_om0_a,
    output wire [4:0] dbg_om1_d, dbg_om1_c, dbg_om1_a,
    output wire [4:0] dbg_om2_d, dbg_om2_c, dbg_om2_a,
    output wire       dbg_d_oe0, dbg_d_oe1, dbg_d_oe2,
    output wire       dbg_c_oe0, dbg_c_oe1, dbg_c_oe2,
    output wire       dbg_a_oe0, dbg_a_oe1, dbg_a_oe2,
    output wire       dbg_pin_conflict_next
`endif
);

  localparam PROG_DEPTH = 256;
  localparam [4:0] FIFO_FULL = FIFO_DEPTH[4:0];
  localparam [4:0] HOST_FULL = HOST_DEPTH[4:0];
  // Host FIFO pointers must wrap at HOST_DEPTH, not at 16 (F65). The arrays
  // below are HOST_DEPTH entries; a wider pointer indexes past the end and
  // makes simulation and synthesis disagree.
  localparam HPTRW = $clog2(HOST_DEPTH);

  wire _unused = &{ena, 1'b0};

  // ------------------------------------------------------------- host SPI
  wire host_cs_n = ui_in[0];
  wire host_sclk = ui_in[1];
  wire host_mosi = ui_in[2];
  wire host_miso;

  wire [6:0]  h_addr;
  wire [31:0] h_wdata;
  wire        h_wr, h_rd;
  reg  [31:0] h_rdata;

  spi_slave u_spi (
      .clk   (clk),
      .rst_n (rst_n),
      .cs_n  (host_cs_n),
      .sclk  (host_sclk),
      .mosi  (host_mosi),
      .miso  (host_miso),
      .addr  (h_addr),
      .wdata (h_wdata),
      .wr    (h_wr),
      .rd    (h_rd),
      .rdata (h_rdata)
  );

  // ------------------------------------------------------- virtual pin bus
  reg  [18:0] raw;
  wire [18:0] vpin_sync, vpin_rise, vpin_fall;

  pe_sync #(.W(19)) u_sync (
      .clk   (clk),
      .rst_n (rst_n),
      .raw   (raw),
      .sync  (vpin_sync),
      .rise  (vpin_rise),
      .fall  (vpin_fall)
  );

  // ------------------------------------------------------------ engines
  // host / bridge byte paths
  wire h_tx_push0, h_tx_push1, h_tx_push2;
  wire h_rx_pop0,  h_rx_pop1,  h_rx_pop2;

  reg  b_tx_push0, b_tx_push1, b_tx_push2;
  reg  [7:0] b_tx_byte0, b_tx_byte1, b_tx_byte2;
  reg  b_rx_pop0, b_rx_pop1, b_rx_pop2;

  wire eng_tx_push0 = h_tx_push0 | b_tx_push0;
  wire eng_tx_push1 = h_tx_push1 | b_tx_push1;
  wire eng_tx_push2 = h_tx_push2 | b_tx_push2;
  wire [7:0] eng_tx_byte0 = h_tx_push0 ? h_wdata[7:0] : b_tx_byte0;
  wire [7:0] eng_tx_byte1 = h_tx_push1 ? h_wdata[7:0] : b_tx_byte1;
  wire [7:0] eng_tx_byte2 = h_tx_push2 ? h_wdata[7:0] : b_tx_byte2;
  wire eng_rx_pop0 = h_rx_pop0 | b_rx_pop0;
  wire eng_rx_pop1 = h_rx_pop1 | b_rx_pop1;
  wire eng_rx_pop2 = h_rx_pop2 | b_rx_pop2;

  // program / config ports
  reg        prog_wr0, prog_wr1, prog_wr2;
  reg  [7:0] prog_waddr0, prog_waddr1, prog_waddr2;
  reg  [31:0] prog_wdata0, prog_wdata1, prog_wdata2;
  reg        cfg_wr0, cfg_wr1, cfg_wr2;
  reg  [3:0] cfg_waddr0, cfg_waddr1, cfg_waddr2;
  reg  [31:0] cfg_wdata0, cfg_wdata1, cfg_wdata2;

  wire [4:0] tx_count0, tx_count1, tx_count2;
  wire       tx_full0, tx_full1, tx_full2;
  wire [4:0] rx_count0, rx_count1, rx_count2;
  wire       rx_full0, rx_full1, rx_full2;
  wire [7:0] rx_head0, rx_head1, rx_head2;

  wire d_lvl0, d_oe0, d_lvl1, d_oe1, d_lvl2, d_oe2;
  wire c_lvl0, c_oe0, c_lvl1, c_oe1, c_lvl2, c_oe2;
  wire a_lvl0, a_oe0, a_lvl1, a_oe1, a_lvl2, a_oe2;

  wire run0, run1, run2;
  wire irq0, irq1, irq2;
  wire st_to0, st_to1, st_to2;
  wire st_ro0, st_ro1, st_ro2;
  wire st_cf0, st_cf1, st_cf2;
  wire st_st0, st_st1, st_st2;
  wire st_ce0, st_ce1, st_ce2;

  // edge capture control (engine 2's store is the 256x32 capture ring)
  wire cap_ctrl_wr = h_wr && (h_addr[6:4] == 3'd0) && (h_addr[3:0] == 4'hF);
  wire cap_arm   = cap_ctrl_wr && h_wdata[0];
  wire cap_clear = cap_ctrl_wr && h_wdata[1];
  wire cap_stop  = cap_ctrl_wr && h_wdata[2];
  wire cap_edge  = |(vpin_rise[15:0] | vpin_fall[15:0]);
  wire cap_rd    = h_rd && (h_addr[6:4] == 3'd3) && (h_addr[3:0] == 4'hE);
  wire [31:0] cap_rdata2;
  wire [8:0]  cap_count2;
  wire        cap_full2, cap_overrun2, cap_armed2;

  // Capture outputs are intentionally unconnected on the two non-capture
  // engines (CAPTURE=0 prunes the logic).
  /* verilator lint_off PINCONNECTEMPTY */
  pe_engine #(.PROG_DEPTH(PROG_DEPTH), .FIFO_DEPTH(FIFO_DEPTH)) u_e0 (
      .clk(clk), .rst_n(rst_n),
      .prog_wr(prog_wr0), .prog_waddr(prog_waddr0), .prog_wdata(prog_wdata0),
      .cfg_wr(cfg_wr0), .cfg_waddr(cfg_waddr0), .cfg_wdata(cfg_wdata0),
      .vpin_in(vpin_sync), .vpin_rise(vpin_rise), .vpin_fall(vpin_fall),
      .cap_arm(1'b0), .cap_clear(1'b0), .cap_stop(1'b0),
      .cap_levels(16'd0), .cap_edge(1'b0), .cap_rd(1'b0),
      .cap_rdata(), .cap_count(), .cap_full(), .cap_overrun(), .cap_armed(),
      .tx_push(eng_tx_push0), .tx_byte(eng_tx_byte0),
      .tx_count(tx_count0), .tx_full(tx_full0),
      .rx_pop(eng_rx_pop0), .rx_count(rx_count0), .rx_full(rx_full0),
      .rx_head(rx_head0),
      .drv_data_lvl(d_lvl0), .drv_data_oe(d_oe0),
      .drv_clk_lvl(c_lvl0), .drv_clk_oe(c_oe0),
      .drv_aux_lvl(a_lvl0), .drv_aux_oe(a_oe0),
      .running(run0), .sticky_timeout(st_to0), .sticky_rxovr(st_ro0),
      .sticky_config(st_cf0), .sticky_stuff(st_st0),
      .sticky_crcerr(st_ce0), .irq(irq0)
  );

  pe_engine #(.PROG_DEPTH(PROG_DEPTH), .FIFO_DEPTH(FIFO_DEPTH)) u_e1 (
      .clk(clk), .rst_n(rst_n),
      .prog_wr(prog_wr1), .prog_waddr(prog_waddr1), .prog_wdata(prog_wdata1),
      .cfg_wr(cfg_wr1), .cfg_waddr(cfg_waddr1), .cfg_wdata(cfg_wdata1),
      .vpin_in(vpin_sync), .vpin_rise(vpin_rise), .vpin_fall(vpin_fall),
      .cap_arm(1'b0), .cap_clear(1'b0), .cap_stop(1'b0),
      .cap_levels(16'd0), .cap_edge(1'b0), .cap_rd(1'b0),
      .cap_rdata(), .cap_count(), .cap_full(), .cap_overrun(), .cap_armed(),
      .tx_push(eng_tx_push1), .tx_byte(eng_tx_byte1),
      .tx_count(tx_count1), .tx_full(tx_full1),
      .rx_pop(eng_rx_pop1), .rx_count(rx_count1), .rx_full(rx_full1),
      .rx_head(rx_head1),
      .drv_data_lvl(d_lvl1), .drv_data_oe(d_oe1),
      .drv_clk_lvl(c_lvl1), .drv_clk_oe(c_oe1),
      .drv_aux_lvl(a_lvl1), .drv_aux_oe(a_oe1),
      .running(run1), .sticky_timeout(st_to1), .sticky_rxovr(st_ro1),
      .sticky_config(st_cf1), .sticky_stuff(st_st1),
      .sticky_crcerr(st_ce1), .irq(irq1)
  );
  /* verilator lint_on PINCONNECTEMPTY */

  // Third engine (SRAM variant): the register map, the bridge table and the
  // pin mux already had engine 2's slots, so it only needed the sequencer.
  // CAPTURE=1: its 256x32 store doubles as the edge-capture ring.
  pe_engine #(.PROG_DEPTH(PROG_DEPTH), .FIFO_DEPTH(FIFO_DEPTH),
              .CAPTURE(1)) u_e2 (
      .clk(clk), .rst_n(rst_n),
      .prog_wr(prog_wr2), .prog_waddr(prog_waddr2), .prog_wdata(prog_wdata2),
      .cfg_wr(cfg_wr2), .cfg_waddr(cfg_waddr2), .cfg_wdata(cfg_wdata2),
      .vpin_in(vpin_sync), .vpin_rise(vpin_rise), .vpin_fall(vpin_fall),
      .cap_arm(cap_arm), .cap_clear(cap_clear), .cap_stop(cap_stop),
      .cap_levels(vpin_sync[15:0]), .cap_edge(cap_edge), .cap_rd(cap_rd),
      .cap_rdata(cap_rdata2), .cap_count(cap_count2),
      .cap_full(cap_full2), .cap_overrun(cap_overrun2),
      .cap_armed(cap_armed2),
      .tx_push(eng_tx_push2), .tx_byte(eng_tx_byte2),
      .tx_count(tx_count2), .tx_full(tx_full2),
      .rx_pop(eng_rx_pop2), .rx_count(rx_count2), .rx_full(rx_full2),
      .rx_head(rx_head2),
      .drv_data_lvl(d_lvl2), .drv_data_oe(d_oe2),
      .drv_clk_lvl(c_lvl2), .drv_clk_oe(c_oe2),
      .drv_aux_lvl(a_lvl2), .drv_aux_oe(a_oe2),
      .running(run2), .sticky_timeout(st_to2), .sticky_rxovr(st_ro2),
      .sticky_config(st_cf2), .sticky_stuff(st_st2),
      .sticky_crcerr(st_ce2), .irq(irq2)
  );

  // --------------------------------------------------- per-engine shadows
  reg [15:0] sh0_1, sh0_2, sh0_3, sh0_4, sh0_5, sh0_6, sh0_7, sh0_8;
  reg [15:0] sh1_1, sh1_2, sh1_3, sh1_4, sh1_5, sh1_6, sh1_7, sh1_8;
  reg [15:0] sh2_1, sh2_2, sh2_3, sh2_4, sh2_5, sh2_6, sh2_7, sh2_8;
  // 32-bit config word: {resid[31:16], poly[31:16]} for the CRC-32 halves
  reg [31:0] sh0_0, sh1_0, sh2_0;

  reg [4:0] om0_d, om0_c, om0_a;
  reg [4:0] om1_d, om1_c, om1_a;
  reg [4:0] om2_d, om2_c, om2_a;

  reg [7:0] pa0, pa1, pa2;

  // ---------------------------------------------------------- host FIFOs
  reg [7:0]  htx_mem [0:HOST_DEPTH-1];
  reg [HPTRW-1:0] htx_wr, htx_rd;
  reg [4:0]  htx_count;

  reg [7:0]  hrx_mem [0:HOST_DEPTH-1];
  reg [HPTRW-1:0] hrx_wr, hrx_rd;
  reg [4:0]  hrx_count;

  // ------------------------------------------------------- bridge control
  reg [7:0] route0, route1, route2, route3;
  reg [3:0] br_en;
  reg [18:0] pin_class;

  reg [2:0] irq_sticky;
  reg       host_tx_ovr;          // host push into full HOST_TX FIFO
  reg       tx_ovr0, tx_ovr1, tx_ovr2;  // direct host push into full engine TX
  reg       pin_conflict;
  reg       pin_conflict_next;

  // bridge combinational outputs (declared before the FIFO block uses them)
  reg        b_htx_pop;
  reg        b_hrx_push;
  reg  [7:0] b_hrx_byte;
  reg  [3:0] dst_taken;
  reg  [2:0] dsel;

  wire host_irq = |irq_sticky;
  wire bridge_active;

  // --------------------------------------------------- direct host access
  wire h_htx_push = h_wr && (h_addr[6:4] == 3'd0) && (h_addr[3:0] == 4'h3);
  wire h_hrx_pop  = h_rd && (h_addr[6:4] == 3'd0) && (h_addr[3:0] == 4'h4);

  assign h_tx_push0 = h_wr && (h_addr[6:4] == 3'd1) && (h_addr[3:0] == 4'h9);
  assign h_tx_push1 = h_wr && (h_addr[6:4] == 3'd2) && (h_addr[3:0] == 4'h9);
  assign h_tx_push2 = h_wr && (h_addr[6:4] == 3'd3) && (h_addr[3:0] == 4'h9);
  assign h_rx_pop0  = h_rd && (h_addr[6:4] == 3'd1) && (h_addr[3:0] == 4'hA);
  assign h_rx_pop1  = h_rd && (h_addr[6:4] == 3'd2) && (h_addr[3:0] == 4'hA);
  assign h_rx_pop2  = h_rd && (h_addr[6:4] == 3'd3) && (h_addr[3:0] == 4'hA);

  // ------------------------------------------------------ write decode
  always @(posedge clk) begin
    if (!rst_n) begin
      cfg_wr0 <= 1'b0; cfg_waddr0 <= 4'd0; cfg_wdata0 <= 32'd0;
      cfg_wr1 <= 1'b0; cfg_waddr1 <= 4'd0; cfg_wdata1 <= 32'd0;
      cfg_wr2 <= 1'b0; cfg_waddr2 <= 4'd0; cfg_wdata2 <= 32'd0;
      prog_wr0 <= 1'b0; prog_waddr0 <= 8'd0; prog_wdata0 <= 32'd0;
      prog_wr1 <= 1'b0; prog_waddr1 <= 8'd0; prog_wdata1 <= 32'd0;
      prog_wr2 <= 1'b0; prog_waddr2 <= 8'd0; prog_wdata2 <= 32'd0;

      sh0_1 <= 16'h7FFF; sh0_2 <= 16'hFF00; sh0_3 <= 16'd0; sh0_4 <= 16'd0; sh0_5 <= 16'd0;
      sh0_6 <= 16'd0; sh0_7 <= 16'd0; sh0_8 <= 16'd0; sh0_0 <= 32'd0;
      sh1_1 <= 16'h7FFF; sh1_2 <= 16'hFF00; sh1_3 <= 16'd0; sh1_4 <= 16'd0; sh1_5 <= 16'd0;
      sh1_6 <= 16'd0; sh1_7 <= 16'd0; sh1_8 <= 16'd0; sh1_0 <= 32'd0;
      sh2_1 <= 16'h7FFF; sh2_2 <= 16'hFF00; sh2_3 <= 16'd0; sh2_4 <= 16'd0; sh2_5 <= 16'd0;
      sh2_6 <= 16'd0; sh2_7 <= 16'd0; sh2_8 <= 16'd0; sh2_0 <= 32'd0;

      om0_d <= 5'd31; om0_c <= 5'd31; om0_a <= 5'd31;
      om1_d <= 5'd31; om1_c <= 5'd31; om1_a <= 5'd31;
      om2_d <= 5'd31; om2_c <= 5'd31; om2_a <= 5'd31;

      pa0 <= 8'd0; pa1 <= 8'd0; pa2 <= 8'd0;

      route0 <= 8'd0; route1 <= 8'd0; route2 <= 8'd0; route3 <= 8'd0;
      br_en <= 4'd0;
      pin_class <= 19'd0;
      irq_sticky <= 3'd0;
      host_tx_ovr <= 1'b0;
      tx_ovr0 <= 1'b0; tx_ovr1 <= 1'b0; tx_ovr2 <= 1'b0;
      pin_conflict <= 1'b0;
    end else begin
      cfg_wr0 <= 1'b0; cfg_wr1 <= 1'b0; cfg_wr2 <= 1'b0;
      prog_wr0 <= 1'b0; prog_wr1 <= 1'b0; prog_wr2 <= 1'b0;

      if (h_wr) begin
        if (h_addr[6:4] == 3'd0) begin
          case (h_addr[3:0])
            4'h2: begin
            irq_sticky <= 3'd0;
            host_tx_ovr <= 1'b0;
            tx_ovr0 <= 1'b0; tx_ovr1 <= 1'b0; tx_ovr2 <= 1'b0;
            cfg_wr0 <= 1'b1; cfg_waddr0 <= 4'h9; cfg_wdata0 <= 32'd0;
            cfg_wr1 <= 1'b1; cfg_waddr1 <= 4'h9; cfg_wdata1 <= 32'd0;
            cfg_wr2 <= 1'b1; cfg_waddr2 <= 4'h9; cfg_wdata2 <= 32'd0;
          end
            4'h7: br_en <= h_wdata[3:0];
            4'h8: route0 <= h_wdata[7:0];
            4'h9: route1 <= h_wdata[7:0];
            4'hA: route2 <= h_wdata[7:0];
            4'hB: route3 <= h_wdata[7:0];
            4'hC: pin_class <= h_wdata[18:0];
            default: ;
          endcase
        end else begin
          case (h_addr[6:4])
            3'd1: begin
              case (h_addr[3:0])
                4'h0: begin cfg_wr0 <= 1; cfg_waddr0 <= 4'h0; cfg_wdata0 <= h_wdata; sh0_0 <= h_wdata; end
                4'h1: begin cfg_wr0 <= 1; cfg_waddr0 <= 4'h1; cfg_wdata0 <= h_wdata; sh0_1 <= h_wdata[15:0]; end
                4'h2: begin cfg_wr0 <= 1; cfg_waddr0 <= 4'h2; cfg_wdata0 <= h_wdata; sh0_2 <= h_wdata[15:0]; end
                4'h3: begin cfg_wr0 <= 1; cfg_waddr0 <= 4'h3; cfg_wdata0 <= h_wdata; sh0_3 <= h_wdata[15:0]; end
                4'h4: begin cfg_wr0 <= 1; cfg_waddr0 <= 4'h4; cfg_wdata0 <= h_wdata; sh0_4 <= h_wdata[15:0]; end
                4'h5: begin cfg_wr0 <= 1; cfg_waddr0 <= 4'h5; cfg_wdata0 <= h_wdata; sh0_5 <= h_wdata[15:0]; end
                4'h6: begin cfg_wr0 <= 1; cfg_waddr0 <= 4'h6; cfg_wdata0 <= h_wdata; sh0_6 <= h_wdata[15:0]; end
                4'h7: begin cfg_wr0 <= 1; cfg_waddr0 <= 4'h7; cfg_wdata0 <= h_wdata; sh0_7 <= h_wdata[15:0]; end
                4'h8: begin cfg_wr0 <= 1; cfg_waddr0 <= 4'h8; cfg_wdata0 <= h_wdata; sh0_8 <= h_wdata[15:0]; end
                4'hD: pa0 <= h_wdata[7:0];
                4'hE: begin prog_wr0 <= 1; prog_waddr0 <= pa0; prog_wdata0 <= h_wdata; pa0 <= pa0 + 8'd1; end
                4'hF: begin om0_d <= h_wdata[4:0]; om0_c <= h_wdata[9:5]; om0_a <= h_wdata[14:10]; end
                default: ;
              endcase
            end
            3'd2: begin
              case (h_addr[3:0])
                4'h0: begin cfg_wr1 <= 1; cfg_waddr1 <= 4'h0; cfg_wdata1 <= h_wdata; sh1_0 <= h_wdata; end
                4'h1: begin cfg_wr1 <= 1; cfg_waddr1 <= 4'h1; cfg_wdata1 <= h_wdata; sh1_1 <= h_wdata[15:0]; end
                4'h2: begin cfg_wr1 <= 1; cfg_waddr1 <= 4'h2; cfg_wdata1 <= h_wdata; sh1_2 <= h_wdata[15:0]; end
                4'h3: begin cfg_wr1 <= 1; cfg_waddr1 <= 4'h3; cfg_wdata1 <= h_wdata; sh1_3 <= h_wdata[15:0]; end
                4'h4: begin cfg_wr1 <= 1; cfg_waddr1 <= 4'h4; cfg_wdata1 <= h_wdata; sh1_4 <= h_wdata[15:0]; end
                4'h5: begin cfg_wr1 <= 1; cfg_waddr1 <= 4'h5; cfg_wdata1 <= h_wdata; sh1_5 <= h_wdata[15:0]; end
                4'h6: begin cfg_wr1 <= 1; cfg_waddr1 <= 4'h6; cfg_wdata1 <= h_wdata; sh1_6 <= h_wdata[15:0]; end
                4'h7: begin cfg_wr1 <= 1; cfg_waddr1 <= 4'h7; cfg_wdata1 <= h_wdata; sh1_7 <= h_wdata[15:0]; end
                4'h8: begin cfg_wr1 <= 1; cfg_waddr1 <= 4'h8; cfg_wdata1 <= h_wdata; sh1_8 <= h_wdata[15:0]; end
                4'hD: pa1 <= h_wdata[7:0];
                4'hE: begin prog_wr1 <= 1; prog_waddr1 <= pa1; prog_wdata1 <= h_wdata; pa1 <= pa1 + 8'd1; end
                4'hF: begin om1_d <= h_wdata[4:0]; om1_c <= h_wdata[9:5]; om1_a <= h_wdata[14:10]; end
                default: ;
              endcase
            end
            3'd3: begin
              case (h_addr[3:0])
                4'h0: begin cfg_wr2 <= 1; cfg_waddr2 <= 4'h0; cfg_wdata2 <= h_wdata; sh2_0 <= h_wdata; end
                4'h1: begin cfg_wr2 <= 1; cfg_waddr2 <= 4'h1; cfg_wdata2 <= h_wdata; sh2_1 <= h_wdata[15:0]; end
                4'h2: begin cfg_wr2 <= 1; cfg_waddr2 <= 4'h2; cfg_wdata2 <= h_wdata; sh2_2 <= h_wdata[15:0]; end
                4'h3: begin cfg_wr2 <= 1; cfg_waddr2 <= 4'h3; cfg_wdata2 <= h_wdata; sh2_3 <= h_wdata[15:0]; end
                4'h4: begin cfg_wr2 <= 1; cfg_waddr2 <= 4'h4; cfg_wdata2 <= h_wdata; sh2_4 <= h_wdata[15:0]; end
                4'h5: begin cfg_wr2 <= 1; cfg_waddr2 <= 4'h5; cfg_wdata2 <= h_wdata; sh2_5 <= h_wdata[15:0]; end
                4'h6: begin cfg_wr2 <= 1; cfg_waddr2 <= 4'h6; cfg_wdata2 <= h_wdata; sh2_6 <= h_wdata[15:0]; end
                4'h7: begin cfg_wr2 <= 1; cfg_waddr2 <= 4'h7; cfg_wdata2 <= h_wdata; sh2_7 <= h_wdata[15:0]; end
                4'h8: begin cfg_wr2 <= 1; cfg_waddr2 <= 4'h8; cfg_wdata2 <= h_wdata; sh2_8 <= h_wdata[15:0]; end
                4'hD: pa2 <= h_wdata[7:0];
                4'hE: begin prog_wr2 <= 1; prog_waddr2 <= pa2; prog_wdata2 <= h_wdata; pa2 <= pa2 + 8'd1; end
                4'hF: begin om2_d <= h_wdata[4:0]; om2_c <= h_wdata[9:5]; om2_a <= h_wdata[14:10]; end
                default: ;
              endcase
            end
            default: ;
          endcase
        end
      end

      if (irq0) irq_sticky[0] <= 1'b1;
      if (irq1) irq_sticky[1] <= 1'b1;
      if (irq2) irq_sticky[2] <= 1'b1;

      // Overflow stickies: host push into a full host TX FIFO, or a direct
      // host push into a full engine TX FIFO (the bridge checks dst_ok before
      // pushing, so only direct host writes can be dropped here).
      if (h_htx_push && (htx_count == HOST_FULL)) host_tx_ovr <= 1'b1;
      if (h_tx_push0 && tx_full0) tx_ovr0 <= 1'b1;
      if (h_tx_push1 && tx_full1) tx_ovr1 <= 1'b1;
      if (h_tx_push2 && tx_full2) tx_ovr2 <= 1'b1;

      pin_conflict <= pin_conflict | pin_conflict_next;
    end
  end

  // --------------------------------------------------------- read decode
  always @* begin
    h_rdata = 32'd0;
    if (h_addr[6:4] == 3'd0) begin
      case (h_addr[3:0])
        4'h0: h_rdata = 32'h50450001;
        4'h1: h_rdata = {24'd0, pin_conflict, run2, run1, run0,
                         bridge_active, (hrx_count != 5'd0),
                         (htx_count != 5'd0), host_irq};
        4'h4: h_rdata = (hrx_count != 5'd0) ? {24'd0, hrx_mem[hrx_rd]}
                                            : 32'd0;
        4'h5: h_rdata = {25'd0, host_tx_ovr, htx_count,
                         (htx_count == HOST_FULL)};
        4'h6: h_rdata = {16'd0,
                         (hrx_count != 5'd0) ? hrx_mem[hrx_rd] : 8'd0,
                         2'd0, hrx_count, (hrx_count == HOST_FULL)};
        4'h7: h_rdata = {28'd0, br_en};
        4'h8: h_rdata = {24'd0, route0};
        4'h9: h_rdata = {24'd0, route1};
        4'hA: h_rdata = {24'd0, route2};
        4'hB: h_rdata = {24'd0, route3};
        4'hC: h_rdata = {13'd0, pin_class};
        4'hD: h_rdata = {31'd0, pin_conflict};
        4'hE: h_rdata = {6'd0,
                         st_ce2, st_ce1, st_ce0,
                         st_st2, st_st1, st_st0,
                         st_cf2, st_cf1, st_cf0,
                         st_to2, st_to1, st_to0,
                         tx_ovr2, tx_ovr1, tx_ovr0,
                         st_ro2, st_ro1, st_ro0,
                         3'd0, host_tx_ovr, br_en};
        4'hF: h_rdata = {20'd0, cap_count2[8:7],
                         cap_armed2, cap_overrun2, cap_full2,
                         cap_count2[6:0]};
        default: ;
      endcase
    end else begin
      case (h_addr[6:4])
        3'd1: begin
          case (h_addr[3:0])
            4'h0: h_rdata = sh0_0;
            4'h1: h_rdata = {16'd0, sh0_1};
            4'h2: h_rdata = {16'd0, sh0_2};
            4'h3: h_rdata = {16'd0, sh0_3};
            4'h4: h_rdata = {16'd0, sh0_4};
            4'h5: h_rdata = {16'd0, sh0_5};
            4'h6: h_rdata = {16'd0, sh0_6};
            4'h7: h_rdata = {16'd0, sh0_7};
            4'h8: h_rdata = {16'd0, sh0_8};
            4'hA: h_rdata = (rx_count0 != 5'd0) ? {24'd0, rx_head0} : 32'd0;
            4'hB: h_rdata = {25'd0, tx_ovr0, tx_count0, tx_full0};
            4'hC: h_rdata = {11'd0, st_ce0, st_st0, st_cf0,
                             st_to0, st_ro0,
                             (rx_count0 != 5'd0) ? rx_head0 : 8'd0,
                             2'd0, rx_count0, rx_full0};
            4'hD: h_rdata = {24'd0, pa0};
            4'hF: h_rdata = {17'd0, om0_a, om0_c, om0_d};
            default: ;
          endcase
        end
        3'd2: begin
          case (h_addr[3:0])
            4'h0: h_rdata = sh1_0;
            4'h1: h_rdata = {16'd0, sh1_1};
            4'h2: h_rdata = {16'd0, sh1_2};
            4'h3: h_rdata = {16'd0, sh1_3};
            4'h4: h_rdata = {16'd0, sh1_4};
            4'h5: h_rdata = {16'd0, sh1_5};
            4'h6: h_rdata = {16'd0, sh1_6};
            4'h7: h_rdata = {16'd0, sh1_7};
            4'h8: h_rdata = {16'd0, sh1_8};
            4'hA: h_rdata = (rx_count1 != 5'd0) ? {24'd0, rx_head1} : 32'd0;
            4'hB: h_rdata = {25'd0, tx_ovr1, tx_count1, tx_full1};
            4'hC: h_rdata = {11'd0, st_ce1, st_st1, st_cf1,
                             st_to1, st_ro1,
                             (rx_count1 != 5'd0) ? rx_head1 : 8'd0,
                             2'd0, rx_count1, rx_full1};
            4'hD: h_rdata = {24'd0, pa1};
            4'hF: h_rdata = {17'd0, om1_a, om1_c, om1_d};
            default: ;
          endcase
        end
        3'd3: begin
          case (h_addr[3:0])
            4'h0: h_rdata = sh2_0;
            4'h1: h_rdata = {16'd0, sh2_1};
            4'h2: h_rdata = {16'd0, sh2_2};
            4'h3: h_rdata = {16'd0, sh2_3};
            4'h4: h_rdata = {16'd0, sh2_4};
            4'h5: h_rdata = {16'd0, sh2_5};
            4'h6: h_rdata = {16'd0, sh2_6};
            4'h7: h_rdata = {16'd0, sh2_7};
            4'h8: h_rdata = {16'd0, sh2_8};
            4'hA: h_rdata = (rx_count2 != 5'd0) ? {24'd0, rx_head2} : 32'd0;
            4'hB: h_rdata = {25'd0, tx_ovr2, tx_count2, tx_full2};
            4'hC: h_rdata = {11'd0, st_ce2, st_st2, st_cf2,
                             st_to2, st_ro2,
                             (rx_count2 != 5'd0) ? rx_head2 : 8'd0,
                             2'd0, rx_count2, rx_full2};
            4'hD: h_rdata = {24'd0, pa2};
            4'hE: h_rdata = cap_rdata2;
            4'hF: h_rdata = {17'd0, om2_a, om2_c, om2_d};
            default: ;
          endcase
        end
        default: ;
      endcase
    end
  end

  // ---------------------------------------------------- host FIFO updates
  always @(posedge clk) begin
    if (!rst_n) begin
      htx_wr <= {HPTRW{1'b0}}; htx_rd <= {HPTRW{1'b0}}; htx_count <= 5'd0;
      hrx_wr <= {HPTRW{1'b0}}; hrx_rd <= {HPTRW{1'b0}}; hrx_count <= 5'd0;
    end else begin
      if (h_htx_push && (htx_count != HOST_FULL)) begin
        htx_mem[htx_wr] <= h_wdata[7:0];
        htx_wr <= htx_wr + 1'b1;
      end
      if (b_htx_pop && (htx_count != 5'd0))
        htx_rd <= htx_rd + 1'b1;
      htx_count <= htx_count
                   + ((h_htx_push && (htx_count != HOST_FULL)) ? 5'd1 : 5'd0)
                   - ((b_htx_pop && (htx_count != 5'd0))       ? 5'd1 : 5'd0);

      if (b_hrx_push && (hrx_count != HOST_FULL)) begin
        hrx_mem[hrx_wr] <= b_hrx_byte;
        hrx_wr <= hrx_wr + 1'b1;
      end
      if (h_hrx_pop && (hrx_count != 5'd0))
        hrx_rd <= hrx_rd + 1'b1;
      hrx_count <= hrx_count
                   + ((b_hrx_push && (hrx_count != HOST_FULL)) ? 5'd1 : 5'd0)
                   - ((h_hrx_pop && (hrx_count != 5'd0))       ? 5'd1 : 5'd0);
    end
  end

  // --------------------------------------------------------- bridge mux
  // The destination counts and host-push flags are passed as ARGUMENTS, not
  // read from the enclosing scope. `always @*` must be sensitive to them:
  // Icarus does not include signals read only inside a function body, which
  // left b_rx_pop0 low after the destination TX FIFO filled once and froze
  // the bridge (F64). Passing them makes the dependency explicit and
  // portable; the logic is unchanged.
  function dst_ok;
    input [2:0] d;
    input [4:0] t0;
    input [4:0] t1;
    input [4:0] t2;
    input [4:0] hc;
    input       hp0;
    input       hp1;
    input       hp2;
    begin
      case (d)
        3'd0: dst_ok = (t0 != FIFO_FULL) && !hp0;
        3'd1: dst_ok = (t1 != FIFO_FULL) && !hp1;
        3'd2: dst_ok = (t2 != FIFO_FULL) && !hp2;
        default: dst_ok = (hc != HOST_FULL);
      endcase
    end
  endfunction

  task do_dst;
    input [2:0] d;
    input [7:0] b;
    begin
      case (d)
        3'd0: begin b_tx_push0 = 1'b1; b_tx_byte0 = b; end
        3'd1: begin b_tx_push1 = 1'b1; b_tx_byte1 = b; end
        3'd2: begin b_tx_push2 = 1'b1; b_tx_byte2 = b; end
        default: begin b_hrx_push = 1'b1; b_hrx_byte = b; end
      endcase
    end
  endtask

  always @* begin
    b_tx_push0 = 1'b0; b_tx_push1 = 1'b0; b_tx_push2 = 1'b0;
    b_tx_byte0 = 8'd0; b_tx_byte1 = 8'd0; b_tx_byte2 = 8'd0;
    b_rx_pop0  = 1'b0; b_rx_pop1  = 1'b0; b_rx_pop2  = 1'b0;
    b_htx_pop  = 1'b0;
    b_hrx_push = 1'b0;
    b_hrx_byte = 8'd0;
    dst_taken  = 4'd0;
    dsel       = 3'd0;

    if (br_en[0] && route0[7]) begin
      dsel = route0[2:0];
      if ((rx_count0 != 5'd0) && !h_rx_pop0 && !dst_taken[dsel[1:0]] && dst_ok(dsel, tx_count0, tx_count1, tx_count2, hrx_count, h_tx_push0, h_tx_push1, h_tx_push2)) begin
        dst_taken[dsel[1:0]] = 1'b1;
        b_rx_pop0 = 1'b1;
        do_dst(dsel, rx_head0);
      end
    end
    if (br_en[1] && route1[7]) begin
      dsel = route1[2:0];
      if ((rx_count1 != 5'd0) && !h_rx_pop1 && !dst_taken[dsel[1:0]] && dst_ok(dsel, tx_count0, tx_count1, tx_count2, hrx_count, h_tx_push0, h_tx_push1, h_tx_push2)) begin
        dst_taken[dsel[1:0]] = 1'b1;
        b_rx_pop1 = 1'b1;
        do_dst(dsel, rx_head1);
      end
    end
    if (br_en[2] && route2[7]) begin
      dsel = route2[2:0];
      if ((rx_count2 != 5'd0) && !h_rx_pop2 && !dst_taken[dsel[1:0]] && dst_ok(dsel, tx_count0, tx_count1, tx_count2, hrx_count, h_tx_push0, h_tx_push1, h_tx_push2)) begin
        dst_taken[dsel[1:0]] = 1'b1;
        b_rx_pop2 = 1'b1;
        do_dst(dsel, rx_head2);
      end
    end
    if (br_en[3] && route3[7]) begin
      dsel = route3[2:0];
      if ((htx_count != 5'd0) && !dst_taken[dsel[1:0]] && dst_ok(dsel, tx_count0, tx_count1, tx_count2, hrx_count, h_tx_push0, h_tx_push1, h_tx_push2)) begin
        dst_taken[dsel[1:0]] = 1'b1;
        b_htx_pop = 1'b1;
        do_dst(dsel, htx_mem[htx_rd]);
      end
    end
  end

  assign bridge_active = (b_tx_push0 | b_tx_push1 | b_tx_push2 |
                          b_rx_pop0 | b_rx_pop1 | b_rx_pop2 |
                          b_htx_pop | b_hrx_push);

  // ------------------------------------------------------- pin resolution
  reg [7:0]  uio_out_r, uio_oe_r, uo_out_r;
  reg        drv_any, drv_lvl_sel, drv_low;
  reg        slot_hit, hit_lvl;
  integer    vp, e;

  always @* begin
    raw              = 19'd0;
    uio_out_r        = 8'd0;
    uio_oe_r         = 8'd0;
    uo_out_r         = 8'd0;
    pin_conflict_next = 1'b0;

    for (vp = 0; vp < 19; vp = vp + 1) begin
      drv_any     = 1'b0;
      drv_lvl_sel = 1'b0;
      drv_low     = 1'b0;

      for (e = 0; e < 3; e = e + 1) begin
        slot_hit = 1'b0;
        hit_lvl  = 1'b0;
        if (e == 0) begin
          if      ((om0_d == vp[4:0]) && d_oe0) begin slot_hit = 1'b1; hit_lvl = d_lvl0; end
          else if ((om0_c == vp[4:0]) && c_oe0) begin slot_hit = 1'b1; hit_lvl = c_lvl0; end
          else if ((om0_a == vp[4:0]) && a_oe0) begin slot_hit = 1'b1; hit_lvl = a_lvl0; end
        end else if (e == 1) begin
          if      ((om1_d == vp[4:0]) && d_oe1) begin slot_hit = 1'b1; hit_lvl = d_lvl1; end
          else if ((om1_c == vp[4:0]) && c_oe1) begin slot_hit = 1'b1; hit_lvl = c_lvl1; end
          else if ((om1_a == vp[4:0]) && a_oe1) begin slot_hit = 1'b1; hit_lvl = a_lvl1; end
        end else begin
          if      ((om2_d == vp[4:0]) && d_oe2) begin slot_hit = 1'b1; hit_lvl = d_lvl2; end
          else if ((om2_c == vp[4:0]) && c_oe2) begin slot_hit = 1'b1; hit_lvl = c_lvl2; end
          else if ((om2_a == vp[4:0]) && a_oe2) begin slot_hit = 1'b1; hit_lvl = a_lvl2; end
        end

        if (slot_hit) begin
          if (!drv_any) begin
            drv_lvl_sel = hit_lvl;
            drv_any     = 1'b1;
          end else begin
            pin_conflict_next = 1'b1;
          end
          if (!hit_lvl) drv_low = 1'b1;
        end
      end

      if (vp < 5) begin
        if (drv_any) pin_conflict_next = 1'b1;
        raw[vp] = ui_in[vp+3];
      end else if (vp < 13) begin
        if (pin_class[vp]) begin
          if (drv_low) begin
            raw[vp]          = 1'b0;
            uio_out_r[vp-5]  = 1'b0;
            uio_oe_r[vp-5]   = 1'b1;
          end else begin
            raw[vp]          = uio_in[vp-5];
            uio_out_r[vp-5]  = 1'b0;
            uio_oe_r[vp-5]   = 1'b0;
          end
        end else begin
          if (drv_any) begin
            raw[vp]          = drv_lvl_sel;
            uio_out_r[vp-5]  = drv_lvl_sel;
            uio_oe_r[vp-5]   = 1'b1;
          end else begin
            raw[vp]          = uio_in[vp-5];
            uio_out_r[vp-5]  = 1'b0;
            uio_oe_r[vp-5]   = 1'b0;
          end
        end
      end else begin
        if (pin_class[vp]) begin
          if (drv_low) begin
            raw[vp]         = 1'b0;
            uo_out_r[vp-11] = 1'b0;
          end else begin
            raw[vp]         = 1'b1;
            uo_out_r[vp-11] = 1'b1;
          end
        end else begin
          if (drv_any) begin
            raw[vp]         = drv_lvl_sel;
            uo_out_r[vp-11] = drv_lvl_sel;
          end else begin
            raw[vp]         = 1'b0;
            uo_out_r[vp-11] = 1'b0;
          end
        end
      end
    end

    uo_out_r[0] = host_miso;
    uo_out_r[1] = host_irq;
  end

  assign uio_out = uio_out_r;
  assign uio_oe  = uio_oe_r;
  assign uo_out  = uo_out_r;

`ifdef FORMAL
  assign dbg_br_en           = br_en;
  assign dbg_route0          = route0;
  assign dbg_route1          = route1;
  assign dbg_route2          = route2;
  assign dbg_route3          = route3;
  assign dbg_rx_pop0         = b_rx_pop0;
  assign dbg_rx_pop1         = b_rx_pop1;
  assign dbg_rx_pop2         = b_rx_pop2;
  assign dbg_htx_pop         = b_htx_pop;
  assign dbg_b_tx_push0      = b_tx_push0;
  assign dbg_b_tx_push1      = b_tx_push1;
  assign dbg_b_tx_push2      = b_tx_push2;
  assign dbg_b_hrx_push      = b_hrx_push;
  assign dbg_h_tx_push0      = h_tx_push0;
  assign dbg_h_tx_push1      = h_tx_push1;
  assign dbg_h_tx_push2      = h_tx_push2;
  assign dbg_rx_count0       = rx_count0;
  assign dbg_rx_count1       = rx_count1;
  assign dbg_rx_count2       = rx_count2;
  assign dbg_tx_count0       = tx_count0;
  assign dbg_tx_count1       = tx_count1;
  assign dbg_tx_count2       = tx_count2;
  assign dbg_htx_count       = htx_count;
  assign dbg_hrx_count       = hrx_count;
  assign dbg_om0_d           = om0_d;
  assign dbg_om0_c           = om0_c;
  assign dbg_om0_a           = om0_a;
  assign dbg_om1_d           = om1_d;
  assign dbg_om1_c           = om1_c;
  assign dbg_om1_a           = om1_a;
  assign dbg_om2_d           = om2_d;
  assign dbg_om2_c           = om2_c;
  assign dbg_om2_a           = om2_a;
  assign dbg_d_oe0           = d_oe0;
  assign dbg_d_oe1           = d_oe1;
  assign dbg_d_oe2           = d_oe2;
  assign dbg_c_oe0           = c_oe0;
  assign dbg_c_oe1           = c_oe1;
  assign dbg_c_oe2           = c_oe2;
  assign dbg_a_oe0           = a_oe0;
  assign dbg_a_oe1           = a_oe1;
  assign dbg_a_oe2           = a_oe2;
  assign dbg_pin_conflict_next = pin_conflict_next;
`endif

endmodule

`default_nettype wire
