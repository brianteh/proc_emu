/*
 * spi_slave.v — Mode-0 SPI slave for the host register bus.
 *
 * Wire protocol (5 bytes per transaction, MSB-first on the wire):
 *   byte 0: {R/W, A[6:0]}      R/W=1 read, 0 write
 *   bytes 1..4: 32-bit data, big-endian (write) or read data (read)
 *
 * CS_N/SCLK/MOSI are asynchronous to clk; a 3-flop synchronizer and edge
 * detect recover them. The host must keep SCLK below clk/4 (the tests use
 * 8 clk cycles per bit). Read data is captured one clk after the command
 * byte, so the register file can present a FIFO head before the pop.
 *
 * SPDX-License-Identifier: Apache-2.0
 */

`default_nettype none
`timescale 1ns / 1ps

module spi_slave (
    input  wire        clk,
    input  wire        rst_n,

    input  wire        cs_n,
    input  wire        sclk,
    input  wire        mosi,
    output wire        miso,

    output reg  [6:0]  addr,
    output reg  [31:0] wdata,
    output reg         wr,        // 1-cycle write strobe
    output reg         rd,        // 1-cycle read strobe (side effects)
    input  wire [31:0] rdata
);

  localparam [2:0] S_IDLE    = 3'd0;
  localparam [2:0] S_CMD     = 3'd1;
  localparam [2:0] S_WR      = 3'd2;
  localparam [2:0] S_RD_LOAD = 3'd3;
  localparam [2:0] S_RD      = 3'd4;
  localparam [2:0] S_DONE    = 3'd5;

  // ------------------------------------------------------- input synchronizer
  reg [2:0] sclk_s, cs_s;
  always @(posedge clk) begin
    if (!rst_n) begin
      sclk_s <= 3'd0;
      cs_s   <= 3'd0;      // CS_N idles high; the host raises it before use
    end else begin
      sclk_s <= {sclk_s[1:0], sclk};
      cs_s   <= {cs_s[1:0], cs_n};
    end
  end

  wire sclk_rise = sclk_s[1] & ~sclk_s[2];
  wire sclk_fall = ~sclk_s[1] & sclk_s[2];
  wire cs_fall   = ~cs_s[1] & cs_s[2];
  wire cs_rise   = cs_s[1] & ~cs_s[2];

  // ------------------------------------------------------------- state
  reg [2:0]  state;
  reg [2:0]  bit_cnt;
  reg [2:0]  byte_cnt;
  reg [7:0]  sh;
  reg [31:0] wr_sh;
  reg [31:0] rd_sh;
  reg        miso_q;

  assign miso = miso_q;

  wire [7:0] rx_byte = {sh[6:0], mosi};

  always @(posedge clk) begin
    if (!rst_n) begin
      state    <= S_IDLE;
      bit_cnt  <= 3'd0;
      byte_cnt <= 3'd0;
      sh       <= 8'd0;
      wr_sh    <= 32'd0;
      rd_sh    <= 32'd0;
      miso_q   <= 1'b0;
      addr     <= 7'd0;
      wdata    <= 32'd0;
      wr       <= 1'b0;
      rd       <= 1'b0;
    end else begin
      wr <= 1'b0;
      rd <= 1'b0;

      if (cs_rise) begin
        state    <= S_IDLE;
        bit_cnt  <= 3'd0;
        byte_cnt <= 3'd0;
        sh       <= 8'd0;
        miso_q   <= 1'b0;
      end

      if (cs_fall) begin
        state    <= S_CMD;
        bit_cnt  <= 3'd0;
        byte_cnt <= 3'd0;
        sh       <= 8'd0;
        miso_q   <= 1'b0;
      end

      if (sclk_rise) begin
        sh       <= rx_byte;
        bit_cnt  <= bit_cnt + 3'd1;
        if (bit_cnt == 3'd7) begin
          bit_cnt <= 3'd0;
          case (state)
            S_CMD: begin
              addr <= rx_byte[6:0];
              if (rx_byte[7]) begin
                byte_cnt <= 3'd0;
                state    <= S_RD_LOAD;
              end else begin
                byte_cnt <= 3'd0;
                wr_sh    <= 32'd0;
                state    <= S_WR;
              end
            end
            S_WR: begin
              byte_cnt <= byte_cnt + 3'd1;
              if (byte_cnt == 3'd3) begin
                wdata <= {wr_sh[23:0], rx_byte};
                wr    <= 1'b1;
                state <= S_DONE;
              end else begin
                wr_sh <= {wr_sh[23:0], rx_byte};
              end
            end
            S_RD: begin
              byte_cnt <= byte_cnt + 3'd1;
              if (byte_cnt == 3'd3)
                state <= S_DONE;
            end
            default: ;
          endcase
        end
      end

      if (sclk_fall) begin
        if (state == S_RD) begin
          miso_q <= rd_sh[31];
          rd_sh  <= {rd_sh[30:0], 1'b0};
        end else begin
          miso_q <= 1'b0;
        end
      end

      // One clk after the command byte: addr is stable, capture read data
      // and pulse rd so the register file can pop a FIFO after the capture.
      if (state == S_RD_LOAD) begin
        rd_sh    <= rdata;
        rd       <= 1'b1;
        byte_cnt <= 3'd0;
        state    <= S_RD;
      end
    end
  end

endmodule

`default_nettype wire
