/*
 * bench_core.v — on-chip hardware test controller for tt_um_protoemu.
 *
 * Instantiates the real chip top (tt_um_protoemu) and gives a PC a
 * memory-mapped (AXI4-Lite) bench around it:
 *   - a host-SPI mode-0 master (5-byte transactions, real host interface)
 *   - a 4096-entry external-pin pattern player (drives vpins 0..12)
 *   - a 4096-entry edge-change recorder over all 19 vpins
 *   - soft DUT reset and status registers
 *
 * Pin model: vpins are resolved as wired-AND with pull-ups:
 *   vpins 0..4  = ~ext_low[4:0]                       (input-only)
 *   vpins 5..12 = ~(dut_drive_low | ext_low[5+gi])     (bidirectional uio)
 *   vpins 13..18 = uo_out[7:2]                        (output-only)
 * This matches open-drain buses (I2C, USB D-, deferred pins) and normal
 * push-pull protocol pins.
 *
 * AXI4-Lite register map (byte offsets):
 *   0x0000 BENCH_ID        RO  0x5A374231
 *   0x0004 BENCH_STATUS    RO  [0]spi_busy [1]spi_done [2]pat_busy
 *                              [3]pat_done [4]rec_active [5]rec_full
 *                              [6]host_irq [7]dut_rst_hold
 *   0x0008 BENCH_CTRL      WO  [1]dut_rst_hold (1 holds the DUT in reset)
 *   0x0010 SPI_TX_DATA     RW  host-SPI write data (bytes 1..4)
 *   0x0014 SPI_CMD         WO  [7]R/W [6:0]addr; writing starts a transaction
 *   0x0018 SPI_RX_DATA     RO  MISO bytes 1..4 of the last transaction
 *   0x001C SPI_STATUS      RO  [0]busy [1]done
 *   0x0020 PAT_CTRL        WO  [0]start [1]abort
 *   0x0024 PAT_LEN         RW  number of pattern entries (0..4096)
 *   0x0028 PAT_MANUAL      RW  [12:0] ext_low while idle
 *   0x002C PAT_STATUS      RO  [0]busy [1]done
 *   0x0030 REC_CTRL        WO  [0]start(clear+arm) [1]stop [2]clear
 *   0x0034 REC_COUNT       RO  entries recorded (0..4096)
 *   0x0038 REC_STATUS      RO  [0]active [1]full
 *   0x003C PINS_LIVE       RO  [18:0] current resolved vpins
 *   0x0040 EXT_LOW_LIVE    RO  [12:0] current ext_low drive
 *   0x1000..0x4FFF PAT_MEM 4096x32 pattern entries
 *   0x5000..0x8FFF REC_MEM 4096x32 recorder entries
 *
 * SPDX-License-Identifier: Apache-2.0
 */

`default_nettype none

module bench_core (
    input  wire        clk,
    input  wire        rst_n,

    // AXI4-Lite slave
    input  wire [31:0] s_axi_awaddr,
    input  wire [2:0]  s_axi_awprot,
    input  wire        s_axi_awvalid,
    output wire        s_axi_awready,
    input  wire [31:0] s_axi_wdata,
    input  wire [3:0]  s_axi_wstrb,
    input  wire        s_axi_wvalid,
    output wire        s_axi_wready,
    output wire [1:0]  s_axi_bresp,
    output wire        s_axi_bvalid,
    input  wire        s_axi_bready,
    input  wire [31:0] s_axi_araddr,
    input  wire [2:0]  s_axi_arprot,
    input  wire        s_axi_arvalid,
    output wire        s_axi_arready,
    output wire [31:0] s_axi_rdata,
    output wire [1:0]  s_axi_rresp,
    output wire        s_axi_rvalid,
    input  wire        s_axi_rready,

    output wire        irq_o,
    output wire [18:0] pins_o
);

  localparam [31:0] BENCH_ID = 32'h5A37_4231;   // "Z7B1"

  // ------------------------------------------------------------ AXI write
  reg        aw_full, w_full;
  reg [31:0] awaddr_q, wdata_q;
  reg [3:0]  wstrb_q;
  reg        bvalid_r;

  assign s_axi_awready = !aw_full && !bvalid_r;
  assign s_axi_wready  = !w_full && !bvalid_r;
  assign s_axi_bvalid  = bvalid_r;
  assign s_axi_bresp   = 2'b00;

  // ------------------------------------------------------------- AXI read
  localparam [1:0] RS_IDLE = 2'd0, RS_WAIT = 2'd1, RS_CAP = 2'd2, RS_RESP = 2'd3;
  reg [1:0]  rd_state;
  reg [31:0] r_addr_q;
  reg [31:0] rdata_q;
  reg        rec_mem_re;
  reg [11:0] rec_mem_raddr;

  assign s_axi_arready = (rd_state == RS_IDLE);
  assign s_axi_rvalid  = (rd_state == RS_RESP);
  assign s_axi_rdata   = rdata_q;
  assign s_axi_rresp   = 2'b00;

  // -------------------------------------------------------- register regs
  reg [31:0] spi_tx_data;
  reg [7:0]  spi_cmd;
  reg        spi_start;
  reg        pat_start, pat_abort;
  reg [12:0] pat_len, pat_manual;
  reg        rec_start, rec_stop, rec_clear;
  reg        dut_rst_hold;
  reg        pat_we;
  reg [11:0] pat_waddr;
  reg [31:0] pat_wdata;

  wire [31:0] aw_off = awaddr_q - 32'h0000_1000;
  wire [31:0] ar_off = s_axi_araddr - 32'h0000_5000;
  wire        wr_is_pat = (awaddr_q[31:16] == 16'd0) &&
                          (awaddr_q >= 32'h0000_1000) &&
                          (awaddr_q <  32'h0000_5000);
  wire        rd_is_pat = (s_axi_araddr[31:16] == 16'd0) &&
                          (s_axi_araddr >= 32'h0000_1000) &&
                          (s_axi_araddr <  32'h0000_5000);
  wire        rd_is_rec = (s_axi_araddr[31:16] == 16'd0) &&
                          (s_axi_araddr >= 32'h0000_5000) &&
                          (s_axi_araddr <  32'h0000_9000);

  // -------------------------------------------------------- host SPI master
  wire        spi_busy, spi_done;
  wire [31:0] spi_rdata;
  wire        host_cs, host_sclk, host_mosi;
  wire        host_miso;

  bench_host_spi u_host_spi (
      .clk  (clk),
      .rst_n(rst_n),
      .start(spi_start),
      .cmd  (spi_cmd),
      .wdata(spi_tx_data),
      .busy (spi_busy),
      .done (spi_done),
      .rdata(spi_rdata),
      .cs_n (host_cs),
      .sclk (host_sclk),
      .mosi (host_mosi),
      .miso (host_miso)
  );

  // ----------------------------------------------------------- DUT wiring
  wire [12:0] ext_low;
  wire [4:0]  vpin_in = ~ext_low[4:0];
  wire [7:0]  dut_uio_out, dut_uio_oe;
  wire [7:0]  uio_pad;
  wire [7:0]  uo_out;

  genvar gi;
  generate
    for (gi = 0; gi < 8; gi = gi + 1) begin : g_uio
      // Wired-AND with pull-up: DUT drives low or external pulls low.
      assign uio_pad[gi] = ~((dut_uio_oe[gi] & ~dut_uio_out[gi]) |
                             ext_low[5 + gi]);
    end
  endgenerate

  wire [7:0] dut_ui_in = {vpin_in[4:0], host_mosi, host_sclk, host_cs};
  wire [7:0] dut_uio_in = uio_pad;
  wire [18:0] pins_now = {uo_out[7:2], uio_pad[7:0], vpin_in[4:0]};
  wire        host_irq = uo_out[1];

  assign host_miso = uo_out[0];
  assign irq_o     = host_irq;
  assign pins_o    = pins_now;

  wire dut_rst_n = rst_n & ~dut_rst_hold;

  tt_um_protoemu u_dut (
      .ui_in  (dut_ui_in),
      .uo_out (uo_out),
      .uio_in (dut_uio_in),
      .uio_out(dut_uio_out),
      .uio_oe (dut_uio_oe),
      .ena    (1'b1),
      .clk    (clk),
      .rst_n  (dut_rst_n)
  );

  // --------------------------------------------------------- pattern gen
  wire        pat_busy, pat_done;
  wire        pat_mem_re;
  wire [11:0] pat_mem_raddr;
  wire [31:0] pat_mem_rdata;
  wire        pat_mem_rvalid;

  bench_pattern_gen u_pattern (
      .clk       (clk),
      .rst_n     (rst_n),
      .start     (pat_start),
      .abort     (pat_abort),
      .len       (pat_len),
      .manual    (pat_manual),
      .mem_re    (pat_mem_re),
      .mem_raddr (pat_mem_raddr),
      .mem_rdata (pat_mem_rdata),
      .mem_rvalid(pat_mem_rvalid),
      .busy      (pat_busy),
      .done      (pat_done),
      .ext_low   (ext_low)
  );

  bench_bram_1w1r #(.AW(12), .DW(32)) u_pat_mem (
      .clk   (clk),
      .we    (pat_we),
      .waddr (pat_waddr),
      .wdata (pat_wdata),
      .re    (pat_mem_re),
      .raddr (pat_mem_raddr),
      .rdata (pat_mem_rdata),
      .rvalid(pat_mem_rvalid)
  );

  // ------------------------------------------------------------ recorder
  wire        rec_active, rec_full;
  wire [12:0] rec_count;
  wire        rec_wr_en;
  wire [11:0] rec_wr_addr;
  wire [31:0] rec_wr_data;
  wire [31:0] rec_mem_rdata;
  wire        rec_mem_rvalid;

  bench_recorder #(.DEPTH(4096), .AW(12)) u_recorder (
      .clk    (clk),
      .rst_n  (rst_n),
      .start  (rec_start),
      .stop   (rec_stop),
      .clear  (rec_clear),
      .pins_in(pins_now),
      .wr_en  (rec_wr_en),
      .wr_addr(rec_wr_addr),
      .wr_data(rec_wr_data),
      .count  (rec_count),
      .active (rec_active),
      .full   (rec_full)
  );

  bench_bram_1w1r #(.AW(12), .DW(32)) u_rec_mem (
      .clk   (clk),
      .we    (rec_wr_en),
      .waddr (rec_wr_addr),
      .wdata (rec_wr_data),
      .re    (rec_mem_re),
      .raddr (rec_mem_raddr),
      .rdata (rec_mem_rdata),
      .rvalid(rec_mem_rvalid)
  );

  // ------------------------------------------------------ register read mux
  reg [31:0] reg_rdata;
  always @* begin
    reg_rdata = 32'h0;
    case (r_addr_q[7:0])
      8'h00: reg_rdata = BENCH_ID;
      8'h04: reg_rdata = {24'b0, dut_rst_hold, host_irq, rec_full, rec_active,
                          pat_done, pat_busy, spi_done, spi_busy};
      8'h18: reg_rdata = spi_rdata;
      8'h1C: reg_rdata = {30'b0, spi_done, spi_busy};
      8'h24: reg_rdata = {19'b0, pat_len};
      8'h28: reg_rdata = {19'b0, pat_manual};
      8'h2C: reg_rdata = {30'b0, pat_done, pat_busy};
      8'h34: reg_rdata = {19'b0, rec_count};
      8'h38: reg_rdata = {30'b0, rec_full, rec_active};
      8'h3C: reg_rdata = {13'b0, pins_now};
      8'h40: reg_rdata = {19'b0, ext_low};
      default: reg_rdata = 32'h0;
    endcase
  end

  wire rdq_is_rec = (r_addr_q[31:16] == 16'd0) &&
                    (r_addr_q >= 32'h0000_5000) &&
                    (r_addr_q <  32'h0000_9000);
  wire rdq_is_pat = (r_addr_q[31:16] == 16'd0) &&
                    (r_addr_q >= 32'h0000_1000) &&
                    (r_addr_q <  32'h0000_5000);

  // -------------------------------------------------------- sequential AXI
  always @(posedge clk) begin
    if (!rst_n) begin
      aw_full       <= 1'b0;
      w_full        <= 1'b0;
      awaddr_q      <= 32'd0;
      wdata_q       <= 32'd0;
      wstrb_q       <= 4'd0;
      bvalid_r      <= 1'b0;
      rd_state      <= RS_IDLE;
      r_addr_q      <= 32'd0;
      rdata_q       <= 32'd0;
      rec_mem_re    <= 1'b0;
      rec_mem_raddr <= 12'd0;
      spi_tx_data   <= 32'd0;
      spi_cmd       <= 8'd0;
      spi_start     <= 1'b0;
      pat_start     <= 1'b0;
      pat_abort     <= 1'b0;
      pat_len       <= 13'd0;
      pat_manual    <= 13'd0;
      rec_start     <= 1'b0;
      rec_stop      <= 1'b0;
      rec_clear     <= 1'b0;
      dut_rst_hold  <= 1'b0;
      pat_we        <= 1'b0;
      pat_waddr     <= 12'd0;
      pat_wdata     <= 32'd0;
    end else begin
      // one-cycle pulses
      spi_start <= 1'b0;
      pat_start <= 1'b0;
      pat_abort <= 1'b0;
      rec_start <= 1'b0;
      rec_stop  <= 1'b0;
      rec_clear <= 1'b0;
      pat_we    <= 1'b0;
      rec_mem_re <= 1'b0;

      // ---------------- write channel
      if (s_axi_awvalid && s_axi_awready) begin
        aw_full  <= 1'b1;
        awaddr_q <= s_axi_awaddr;
      end
      if (s_axi_wvalid && s_axi_wready) begin
        w_full  <= 1'b1;
        wdata_q <= s_axi_wdata;
        wstrb_q <= s_axi_wstrb;
      end
      if (!bvalid_r && aw_full && w_full) begin
        aw_full  <= 1'b0;
        w_full   <= 1'b0;
        bvalid_r <= 1'b1;

        if (wr_is_pat) begin
          pat_we    <= 1'b1;
          pat_waddr <= aw_off[13:2];
          pat_wdata <= wdata_q;
        end else if (awaddr_q[31:16] == 16'd0) begin
          case (awaddr_q[7:0])
            8'h08: dut_rst_hold <= wdata_q[1];
            8'h10: spi_tx_data  <= wdata_q;
            8'h14: begin
              spi_cmd   <= wdata_q[7:0];
              spi_start <= 1'b1;
            end
            8'h20: begin
              pat_start <= wdata_q[0];
              pat_abort <= wdata_q[1];
            end
            8'h24: pat_len    <= wdata_q[12:0];
            8'h28: pat_manual <= wdata_q[12:0];
            8'h30: begin
              rec_start <= wdata_q[0];
              rec_stop  <= wdata_q[1];
              rec_clear <= wdata_q[2];
            end
            default: ;
          endcase
        end
      end else if (bvalid_r && s_axi_bready) begin
        bvalid_r <= 1'b0;
      end

      // ---------------- read channel
      case (rd_state)
        RS_IDLE: begin
          if (s_axi_arvalid && s_axi_arready) begin
            r_addr_q <= s_axi_araddr;
            if (rd_is_rec) begin
              rec_mem_re    <= 1'b1;
              rec_mem_raddr <= ar_off[13:2];
            end
            rd_state <= RS_WAIT;
          end
        end
        RS_WAIT: begin
          rd_state <= RS_CAP;
        end
        RS_CAP: begin
          if (rdq_is_rec)
            rdata_q <= rec_mem_rdata;
          else if (rdq_is_pat)
            rdata_q <= 32'h0;
          else
            rdata_q <= reg_rdata;
          rd_state <= RS_RESP;
        end
        RS_RESP: begin
          if (s_axi_rready)
            rd_state <= RS_IDLE;
        end
        default: rd_state <= RS_IDLE;
      endcase
    end
  end

  // unused AXI sidebands
  wire _unused_ok = &{1'b0, s_axi_awprot, s_axi_arprot, wstrb_q,
                      pat_mem_rvalid, rec_mem_rvalid, rd_is_pat};

endmodule

`default_nettype wire
