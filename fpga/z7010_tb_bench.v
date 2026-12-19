/*
 * z7010_tb_bench.v — Icarus simulation bench for bench_core (no Vivado IP).
 *
 * Exercises the JTAG/AXI-Lite bench controller against the real chip RTL:
 *   - AXI-Lite register read/write
 *   - host-SPI ID read, register write/readback
 *   - load uart_rx into engine 1, drive an 8N1 0xA5 waveform from the pattern
 *     player and read the decoded byte from the RX FIFO
 *   - recorder edge/delta log over the same frame
 *   - engine-2 edge capture with CAP_STATUS/CAP_DATA and delta checks
 *
 * Run from the repository root:
 *   iverilog -g2012 -DPE_SRAM_BEHAV -o /tmp/bench.vvp \
 *     src/project.v src/pe_top.v src/pe_engine.v src/pe_sram_256x32.v \
 *     src/pe_sync.v src/spi_slave.v fpga/bench_bram_1w1r.v \
 *     fpga/bench_host_spi.v fpga/bench_pattern_gen.v \
 *     fpga/bench_recorder.v fpga/bench_core.v fpga/z7010_tb_bench.v
 *   vvp /tmp/bench.vvp
 *
 * SPDX-License-Identifier: Apache-2.0
 */

`default_nettype none
`timescale 1ns / 1ps

module z7010_tb_bench;

  reg clk = 1'b0;
  always #10 clk = ~clk;               // 50 MHz

  reg rst_n = 1'b0;

  reg  [31:0] awaddr = 32'd0;
  reg  [2:0]  awprot = 3'd0;
  reg         awvalid = 1'b0;
  wire        awready;
  reg  [31:0] wdata = 32'd0;
  reg  [3:0]  wstrb = 4'hF;
  reg         wvalid = 1'b0;
  wire        wready;
  wire [1:0]  bresp;
  wire        bvalid;
  reg         bready = 1'b0;
  reg  [31:0] araddr = 32'd0;
  reg  [2:0]  arprot = 3'd0;
  reg         arvalid = 1'b0;
  wire        arready;
  wire [31:0] rdata;
  wire [1:0]  rresp;
  wire        rvalid;
  reg         rready = 1'b0;
  wire        irq_o;
  wire [18:0] pins_o;

  bench_core u_core (
      .clk          (clk),
      .rst_n        (rst_n),
      .s_axi_awaddr (awaddr),
      .s_axi_awprot (awprot),
      .s_axi_awvalid(awvalid),
      .s_axi_awready(awready),
      .s_axi_wdata  (wdata),
      .s_axi_wstrb  (wstrb),
      .s_axi_wvalid (wvalid),
      .s_axi_wready (wready),
      .s_axi_bresp  (bresp),
      .s_axi_bvalid (bvalid),
      .s_axi_bready (bready),
      .s_axi_araddr (araddr),
      .s_axi_arprot (arprot),
      .s_axi_arvalid(arvalid),
      .s_axi_arready(arready),
      .s_axi_rdata  (rdata),
      .s_axi_rresp  (rresp),
      .s_axi_rvalid (rvalid),
      .s_axi_rready (rready),
      .irq_o        (irq_o),
      .pins_o       (pins_o)
  );

  localparam [31:0] BENCH_ID     = 32'h5A37_4231;
  localparam [31:0] A_ID         = 32'h0000_0000;
  localparam [31:0] A_STATUS     = 32'h0000_0004;
  localparam [31:0] A_CTRL       = 32'h0000_0008;
  localparam [31:0] A_SPI_TX     = 32'h0000_0010;
  localparam [31:0] A_SPI_CMD    = 32'h0000_0014;
  localparam [31:0] A_SPI_RX     = 32'h0000_0018;
  localparam [31:0] A_SPI_STAT   = 32'h0000_001C;
  localparam [31:0] A_PAT_CTRL   = 32'h0000_0020;
  localparam [31:0] A_PAT_LEN    = 32'h0000_0024;
  localparam [31:0] A_PAT_MAN    = 32'h0000_0028;
  localparam [31:0] A_PAT_STAT   = 32'h0000_002C;
  localparam [31:0] A_REC_CTRL   = 32'h0000_0030;
  localparam [31:0] A_REC_COUNT  = 32'h0000_0034;
  localparam [31:0] A_REC_STAT   = 32'h0000_0038;
  localparam [31:0] A_PINS       = 32'h0000_003C;
  localparam [31:0] A_PAT_MEM    = 32'h0000_1000;
  localparam [31:0] A_REC_MEM    = 32'h0000_5000;

  integer errors = 0;
  reg [31:0] uart_rx_prog [0:15];

  task check32(input [31:0] got, input [31:0] exp, input [255:0] what);
    begin
      if (got !== exp) begin
        $display("FAIL %0s: got 0x%08x expected 0x%08x", what, got, exp);
        errors = errors + 1;
      end else begin
        $display("ok   %0s = 0x%08x", what, got);
      end
    end
  endtask

  task axil_write(input [31:0] addr, input [31:0] data);
    reg aw_done, w_done;
    integer guard;
    begin
      @(negedge clk);
      awaddr  = addr;
      awvalid = 1'b1;
      wdata   = data;
      wstrb   = 4'hF;
      wvalid  = 1'b1;
      bready  = 1'b0;
      aw_done = 1'b0;
      w_done  = 1'b0;
      guard   = 0;
      while (!(aw_done && w_done) && (guard < 100)) begin
        @(posedge clk);
        guard = guard + 1;
        if (awvalid && awready) aw_done = 1'b1;
        if (wvalid && wready)   w_done  = 1'b1;
        #1;
        if (aw_done) awvalid = 1'b0;
        if (w_done)  wvalid  = 1'b0;
      end
      if (guard >= 100) begin
        $display("FAIL axil_write timeout (aw_done=%0d w_done=%0d)", aw_done, w_done);
        errors = errors + 1;
      end
      guard = 0;
      while (!bvalid && (guard < 100)) begin
        @(negedge clk);
        guard = guard + 1;
      end
      if (guard >= 100) begin
        $display("FAIL axil_write bvalid timeout");
        errors = errors + 1;
      end
      bready = 1'b1;
      @(posedge clk);
      @(negedge clk);
      bready = 1'b0;
    end
  endtask

  task axil_read(input [31:0] addr, output [31:0] data);
    integer guard;
    begin
      @(negedge clk);
      araddr  = addr;
      arvalid = 1'b1;
      rready  = 1'b0;
      guard   = 0;
      @(posedge clk);
      while (!(arvalid && arready) && (guard < 100)) begin
        @(posedge clk);
        guard = guard + 1;
      end
      #1;
      arvalid = 1'b0;
      guard = 0;
      @(negedge clk);
      while (!rvalid && (guard < 100)) begin
        @(negedge clk);
        guard = guard + 1;
      end
      if (guard >= 100) begin
        $display("FAIL axil_read timeout addr=0x%08x", addr);
        errors = errors + 1;
        data = 32'hDEAD_BEEF;
      end else begin
        data = rdata;
      end
      rready = 1'b1;
      @(posedge clk);
      @(negedge clk);
      rready = 1'b0;
    end
  endtask

  task bench_status(output [31:0] st);
    begin
      axil_read(A_STATUS, st);
    end
  endtask

  task wait_status_bit(input integer bitno, input [31:0] limit);
    reg [31:0] st;
    reg [31:0] n;
    begin
      n = 0;
      st = 0;
      while (((st >> bitno) & 1) == 1'b0 && (n < limit)) begin
        axil_read(A_STATUS, st);
        n = n + 1;
      end
      if (n >= limit) begin
        $display("FAIL wait_status_bit(%0d) timeout, status=0x%08x", bitno, st);
        errors = errors + 1;
      end
    end
  endtask

  task spi_xfer(input [7:0] cmd, input [31:0] txdata, output [31:0] rxdata);
    reg [31:0] st;
    integer guard;
    begin
      axil_write(A_SPI_TX, txdata);
      axil_write(A_SPI_CMD, {24'd0, cmd});
      guard = 0;
      st = 0;
      while ((((st >> 1) & 1) == 1'b0) && (guard < 2000)) begin
        axil_read(A_SPI_STAT, st);
        guard = guard + 1;
      end
      if (guard >= 2000) begin
        $display("FAIL spi_xfer cmd=0x%02x timeout st=0x%08x", cmd, st);
        errors = errors + 1;
      end
      axil_read(A_SPI_RX, rxdata);
    end
  endtask

  task spi_write(input [6:0] addr, input [31:0] data);
    reg [31:0] tmp;
    begin
      spi_xfer({1'b0, addr}, data, tmp);
    end
  endtask

  task spi_read(input [6:0] addr, output [31:0] data);
    begin
      spi_xfer({1'b1, addr}, 32'd0, data);
    end
  endtask

  task dut_reset;
    begin
      axil_write(A_CTRL, 32'h0000_0002);
      repeat (4) @(posedge clk);
      axil_write(A_CTRL, 32'h0000_0000);
      repeat (8) @(posedge clk);
    end
  endtask

  task load_uart_rx_engine1(input integer bp);
    integer i;
    reg [31:0] tmp;
    begin
      spi_write(7'h2D, 32'h0);            // engine 1 PROG_ADDR
      for (i = 0; i < 10; i = i + 1)
        spi_write(7'h2E, uart_rx_prog[i]);
      // engine base 0x20:
      // +0x1 IN_MAP, +0x3 BIT_PERIOD, +0x4 CODEC, +0x5 CRC_POLY,
      // +0x6 CRC_CTRL, +0x8 CRC_RESID, +0x0 CRC_HI, +0xF OUT_MAP
      spi_write(7'h21, 32'h0000_7FE3);    // AIN=31 CIN=31 DIN=3
      spi_write(7'h23, bp);
      spi_write(7'h24, 32'h0);
      spi_write(7'h25, 32'h0);
      spi_write(7'h26, 32'h0);
      spi_write(7'h28, 32'h0);
      spi_write(7'h20, 32'h0);
      spi_write(7'h2F, 32'h0000_7FFF);    // DATA/CLK/AUX = 31 (none)
      spi_read(7'h21, tmp);
      check32(tmp, 32'h0000_7FE3, "engine1 IN_MAP readback");
      spi_read(7'h23, tmp);
      check32(tmp, bp, "engine1 BIT_PERIOD readback");
    end
  endtask

  reg [31:0] tmp, tmp2, capst, word;
  reg [15:0] last_cycle = 16'd0;
  reg [12:0] lvl;
  integer i, n, cnt, exp_count;
  reg [7:0]  bitv [0:9];
  reg [18:0] last_pins;
  reg [12:0] delta;
  integer    rec_count;
  reg [31:0] rec_word;
  reg [12:0] rec_delta;
  reg        rec_vp3, last_vp3;
  integer    edge_no;
  reg [12:0] edge_deltas [0:7];
  integer    delta_i;

  initial begin
    $readmemh("build/uart_rx.hex", uart_rx_prog);
    for (i = 0; i < 4; i = i + 1) @(posedge clk);
    rst_n = 1'b1;
    repeat (8) @(posedge clk);

    // ---------------------------------------------------------- bench ID
    axil_read(A_ID, tmp);
    check32(tmp, BENCH_ID, "BENCH_ID");

    // --------------------------------------------------------- DUT reset
    dut_reset;
    spi_read(7'h00, tmp);
    check32(tmp, 32'h5045_0001, "host SPI ID");

    // Host SPI register write/readback on engine 0
    spi_write(7'h11, 32'h0000_2CA5);
    spi_read(7'h11, tmp);
    check32(tmp, 32'h0000_2CA5, "engine0 IN_MAP readback");
    spi_write(7'h13, 32'd16);
    spi_read(7'h13, tmp);
    check32(tmp, 32'd16, "engine0 BIT_PERIOD readback");
    spi_read(7'h13, tmp);
    spi_read(7'h03, tmp);   // host status read just to exercise read path

    // ----------------------------------------- UART RX decode + recorder
    // Soft-reset the DUT, load uart_rx on engine 1 with BP=16, start it.
    dut_reset;
    load_uart_rx_engine1(64);
    spi_write(7'h27, 32'h0000_0001);  // engine 1 ENG_CTRL start
    repeat (4 * 64) @(posedge clk);   // let the engine reach WAIT_COND

    // Build an 8N1 0xA5 frame on vpin 3 = ui_in[6] via ext_low bit 3.
    bitv[0] = 1'b0;                   // start
    bitv[1] = 1'b1; bitv[2] = 1'b0;   // data bit 0/1 = 1/0
    bitv[3] = 1'b1; bitv[4] = 1'b0;   // bit 2/3 = 1/0
    bitv[5] = 1'b0; bitv[6] = 1'b1;   // bit 4/5 = 0/1
    bitv[7] = 1'b0; bitv[8] = 1'b1;   // bit 6/7 = 0/1
    bitv[9] = 1'b1;                   // stop

    // Start recorder: clears + arms an initial idle sample.
    axil_write(A_REC_CTRL, 32'h1);
    // Program pattern entries (hold=64 cycles each = hold_minus1 63).
    axil_write(A_PAT_MAN, 32'h0);     // idle high (ext_low bit3 = 0)
    for (i = 0; i < 10; i = i + 1) begin
      // external low when line bit is 0 => ext_low bit 3 = ~bitv[i]
      axil_write(A_PAT_MEM + 4 * i,
                 {3'b000, (bitv[i] ? 13'd0 : 13'h0008), 16'd63});
    end
    axil_write(A_PAT_LEN, 32'd10);
    axil_write(A_PAT_CTRL, 32'h1);
    wait_status_bit(3, 2000);         // pat_done
    repeat (3 * 64) @(posedge clk);   // let uart_rx finish/push

    // Stop recorder and check entries.
    axil_write(A_REC_CTRL, 32'h2);
    axil_read(A_REC_COUNT, tmp);
    rec_count = tmp[12:0];
    $display("recorder entries = %0d", rec_count);
    if (rec_count < 2) begin
      $display("FAIL recorder captured too few entries");
      errors = errors + 1;
    end
    // Expected vpin3 transitions after the initial idle sample:
    // start falls (delta = startup), then 64,64,64,64,128,64,64.
    last_vp3 = 1'b1;
    delta_i = 0;
    for (i = 0; i < rec_count; i = i + 1) begin
      axil_read(A_REC_MEM + 4 * i, rec_word);
      rec_delta = rec_word[31:19];
      rec_vp3   = rec_word[3];
      $display("  rec[%0d] delta=%0d pins=0x%05x vp3=%0d",
               i, rec_delta, rec_word[18:0], rec_vp3);
      if (i > 0 && rec_vp3 != last_vp3) begin
        if (delta_i == 0) begin
          // first edge latency just needs to be >0 and <64
          if (rec_delta == 0 || rec_delta > 128) begin
            $display("FAIL first edge delta %0d unexpected", rec_delta);
            errors = errors + 1;
          end
        end else begin
          if (delta_i == 1 && rec_delta != 64) begin
            $display("FAIL edge delta[1]=%0d != 64", rec_delta);
            errors = errors + 1;
          end
          if (delta_i == 2 && rec_delta != 64) begin
            $display("FAIL edge delta[2]=%0d != 64", rec_delta);
            errors = errors + 1;
          end
          if (delta_i == 3 && rec_delta != 64) begin
            $display("FAIL edge delta[3]=%0d != 64", rec_delta);
            errors = errors + 1;
          end
          if (delta_i == 4 && rec_delta != 64) begin
            $display("FAIL edge delta[4]=%0d != 64", rec_delta);
            errors = errors + 1;
          end
          if (delta_i == 5 && rec_delta != 128) begin
            $display("FAIL edge delta[5]=%0d != 128", rec_delta);
            errors = errors + 1;
          end
          if (delta_i == 6 && rec_delta != 64) begin
            $display("FAIL edge delta[6]=%0d != 64", rec_delta);
            errors = errors + 1;
          end
          if (delta_i == 7 && rec_delta != 64) begin
            $display("FAIL edge delta[7]=%0d != 64", rec_delta);
            errors = errors + 1;
          end
        end
        delta_i = delta_i + 1;
      end
      last_vp3 = rec_vp3;
    end
    if (delta_i != 8) begin
      $display("FAIL expected 8 vp3 edges, saw %0d", delta_i);
      errors = errors + 1;
    end

    // Check engine-1 RX FIFO has the decoded byte 0xA5.
    spi_read(7'h2C, tmp);             // engine1 RX_STATUS
    cnt = (tmp >> 1) & 5'h1F;
    $display("engine1 RX_STATUS = 0x%08x count=%0d", tmp, cnt);
    if (cnt < 1) begin
      $display("FAIL uart_rx produced no byte");
      errors = errors + 1;
    end
    spi_read(7'h2A, tmp);             // engine1 RX_DATA
    check32(tmp & 32'h0000_00FF, 32'h0000_00A5, "uart_rx decoded byte 0xA5");

    // ------------------------------------------------------ edge capture
    dut_reset;
    // Clear then arm capture.
    spi_write(7'h0F, 32'h0000_0002);
    spi_write(7'h0F, 32'h0000_0001);
    // 8 alternating edges on vpin 3, each held 4 cycles (hold_minus1=3).
    for (i = 0; i < 8; i = i + 1) begin
      // i even => line low (ext_low bit3=1); i odd => high
      axil_write(A_PAT_MEM + 4 * i,
                 {3'b000, ((i % 2 == 0) ? 13'h0008 : 13'd0), 16'd3});
    end
    axil_write(A_PAT_MAN, 32'h0);
    axil_write(A_PAT_LEN, 32'd8);
    axil_write(A_PAT_CTRL, 32'h1);
    wait_status_bit(3, 2000);
    repeat (16) @(posedge clk);
    spi_write(7'h0F, 32'h0000_0004);  // stop
    spi_read(7'h0F, capst);
    $display("CAP_STATUS = 0x%08x", capst);
    check32(capst & 32'h0000_007F, 32'd8, "capture count=8");
    check32((capst >> 7) & 1, 32'd0, "capture full=0");
    check32((capst >> 8) & 1, 32'd0, "capture overrun=0");
    check32((capst >> 9) & 1, 32'd0, "capture armed=0");
    last_vp3 = 1'b1;
    exp_count = 8;
    for (i = 0; i < exp_count; i = i + 1) begin
      spi_read(7'h3E, word);          // engine 2 +0x0E = CAP_DATA
      // record = {cycle[15:0], vpin_sync[15:0]}; vpin3 is bit 3
      if (((word >> 3) & 1) != ((i % 2) == 0 ? 1'b0 : 1'b1)) begin
        $display("FAIL capture[%0d] level=%0d word=0x%08x",
                 i, (word >> 3) & 1, word);
        errors = errors + 1;
      end
      if (i > 0) begin
        delta = ((word >> 16) - last_cycle) & 16'hFFFF;
        if (delta != 4) begin
          $display("FAIL capture[%0d] delta=%0d != 4", i, delta);
          errors = errors + 1;
        end
      end
      last_cycle = word[31:16];
    end
    if (errors == 0)
      $display("BENCH_SIM_PASS");
    else
      $display("BENCH_SIM_FAIL errors=%0d", errors);
    $finish;
  end

endmodule

`default_nettype wire
