/*
 * z7010_bench_top.v — MicroPhase Z7-Lite hardware test-bench top.
 *
 * Pure PL design with an in-fabric test controller reachable over the
 * existing USB-JTAG cable through the Xilinx JTAG-to-AXI Master IP
 * (AXI4-Lite). No JP1 wiring or Pico is required: bench_core drives the
 * chip's host SPI and 19 vpins internally and records pin activity.
 *
 * Pins: clk50 = N18, rst_btn_n = P16, LED1 = P15, LED2 = U12 (active low).
 *
 * SPDX-License-Identifier: Apache-2.0
 */

`default_nettype none

module z7010_bench_top #(
    parameter integer CLK_HZ = 50_000_000
) (
    input  wire clk50,
    input  wire rst_btn_n,
    output wire led_heartbeat,
    output wire led_status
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

  // ------------------------------------------------------ JTAG-to-AXI Lite
  wire [31:0] axi_awaddr;
  wire [2:0]  axi_awprot;
  wire        axi_awvalid, axi_awready;
  wire [31:0] axi_wdata;
  wire [3:0]  axi_wstrb;
  wire        axi_wvalid, axi_wready;
  wire [1:0]  axi_bresp;
  wire        axi_bvalid, axi_bready;
  wire [31:0] axi_araddr;
  wire [2:0]  axi_arprot;
  wire        axi_arvalid, axi_arready;
  wire [31:0] axi_rdata;
  wire [1:0]  axi_rresp;
  wire        axi_rvalid, axi_rready;

  jtag_axi_0 u_jtag_axi (
      .aclk          (clk50),
      .aresetn       (rst_n),
      .m_axi_awaddr  (axi_awaddr),
      .m_axi_awprot  (axi_awprot),
      .m_axi_awvalid (axi_awvalid),
      .m_axi_awready (axi_awready),
      .m_axi_wdata   (axi_wdata),
      .m_axi_wstrb   (axi_wstrb),
      .m_axi_wvalid  (axi_wvalid),
      .m_axi_wready  (axi_wready),
      .m_axi_bresp   (axi_bresp),
      .m_axi_bvalid  (axi_bvalid),
      .m_axi_bready  (axi_bready),
      .m_axi_araddr  (axi_araddr),
      .m_axi_arprot  (axi_arprot),
      .m_axi_arvalid (axi_arvalid),
      .m_axi_arready (axi_arready),
      .m_axi_rdata   (axi_rdata),
      .m_axi_rresp   (axi_rresp),
      .m_axi_rvalid  (axi_rvalid),
      .m_axi_rready  (axi_rready)
  );

  wire        host_irq;
  wire [18:0] pins_live;

  bench_core u_core (
      .clk          (clk50),
      .rst_n        (rst_n),
      .s_axi_awaddr (axi_awaddr),
      .s_axi_awprot (axi_awprot),
      .s_axi_awvalid(axi_awvalid),
      .s_axi_awready(axi_awready),
      .s_axi_wdata  (axi_wdata),
      .s_axi_wstrb  (axi_wstrb),
      .s_axi_wvalid (axi_wvalid),
      .s_axi_wready (axi_wready),
      .s_axi_bresp  (axi_bresp),
      .s_axi_bvalid (axi_bvalid),
      .s_axi_bready (axi_bready),
      .s_axi_araddr (axi_araddr),
      .s_axi_arprot (axi_arprot),
      .s_axi_arvalid(axi_arvalid),
      .s_axi_arready(axi_arready),
      .s_axi_rdata  (axi_rdata),
      .s_axi_rresp  (axi_rresp),
      .s_axi_rvalid (axi_rvalid),
      .s_axi_rready (axi_rready),
      .irq_o        (host_irq),
      .pins_o       (pins_live)
  );

  // ------------------------------------------------------------ heartbeat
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

  // Active-low LEDs: LED1 = 1 Hz heartbeat, LED2 = steady when bench ready.
  assign led_heartbeat = ~hb;
  assign led_status    = ~rst_n;

  wire _unused_ok = &{1'b0, host_irq, pins_live};

endmodule

`default_nettype wire
