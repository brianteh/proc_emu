/*
 * bench_host_spi.v — host-side SPI mode-0 master for the hardware bench.
 *
 * Runs one 5-byte transaction per `start`:
 *   byte 0: {R/W, A[6:0]}
 *   bytes 1..4: 32-bit big-endian write data (or read clocks)
 * and captures the 4 MISO bytes driven by the chip during bytes 1..4.
 *
 * SCLK is half = 8 clk cycles low then 8 high (3.125 MHz at 50 MHz), well
 * inside the chip's 3-flop synchronizer and the documented <=6 MHz ceiling.
 * CS_N is framed around the 5 bytes with setup/hold margins.
 *
 * SPDX-License-Identifier: Apache-2.0
 */

`default_nettype none

module bench_host_spi (
    input  wire        clk,
    input  wire        rst_n,
    input  wire        start,
    input  wire [7:0]  cmd,
    input  wire [31:0] wdata,
    output reg         busy,
    output reg         done,
    output reg  [31:0] rdata,
    output reg         cs_n,
    output reg         sclk,
    output reg         mosi,
    input  wire        miso
);

  localparam integer HALF = 8;          // clk cycles per SCLK half period
  localparam [2:0] S_IDLE     = 3'd0;
  localparam [2:0] S_CS_SETUP = 3'd1;
  localparam [2:0] S_LOW      = 3'd2;
  localparam [2:0] S_HIGH     = 3'd3;
  localparam [2:0] S_CS_HOLD  = 3'd4;
  localparam [2:0] S_GAP      = 3'd5;

  reg [2:0]  state;
  reg [5:0]  bit_i;
  reg [3:0]  cnt;
  reg [39:0] sh;

  always @(posedge clk) begin
    if (!rst_n) begin
      state <= S_IDLE;
      bit_i <= 6'd0;
      cnt   <= 4'd0;
      sh    <= 40'd0;
      rdata <= 32'd0;
      busy  <= 1'b0;
      done  <= 1'b0;
      cs_n  <= 1'b1;
      sclk  <= 1'b0;
      mosi  <= 1'b0;
    end else begin
      case (state)
        S_IDLE: begin
          cs_n <= 1'b1;
          sclk <= 1'b0;
          mosi <= 1'b0;
          if (start && !busy) begin
            busy  <= 1'b1;
            done  <= 1'b0;
            sh    <= {cmd, wdata};
            rdata <= 32'd0;
            bit_i <= 6'd0;
            cnt   <= 4'd0;
            cs_n  <= 1'b0;
            state <= S_CS_SETUP;
          end
        end

        S_CS_SETUP: begin
          if (cnt == HALF - 1) begin
            cnt   <= 4'd0;
            mosi  <= sh[39];
            sclk  <= 1'b0;
            state <= S_LOW;
          end else begin
            cnt <= cnt + 4'd1;
          end
        end

        S_LOW: begin
          if (cnt == HALF - 1) begin
            cnt   <= 4'd0;
            sclk  <= 1'b1;
            state <= S_HIGH;
          end else begin
            cnt <= cnt + 4'd1;
          end
        end

        S_HIGH: begin
          if (cnt == HALF - 1) begin
            cnt    <= 4'd0;
            sclk   <= 1'b0;
            if (bit_i >= 6'd8)
              rdata <= {rdata[30:0], miso};
            if (bit_i == 6'd39) begin
              state <= S_CS_HOLD;
            end else begin
              bit_i <= bit_i + 6'd1;
              sh    <= {sh[38:0], 1'b0};
              mosi  <= sh[38];
              state <= S_LOW;
            end
          end else begin
            cnt <= cnt + 4'd1;
          end
        end

        S_CS_HOLD: begin
          if (cnt == HALF - 1) begin
            cnt   <= 4'd0;
            cs_n  <= 1'b1;
            state <= S_GAP;
          end else begin
            cnt <= cnt + 4'd1;
          end
        end

        S_GAP: begin
          if (cnt == HALF - 1) begin
            cnt   <= 4'd0;
            busy  <= 1'b0;
            done  <= 1'b1;
            state <= S_IDLE;
          end else begin
            cnt <= cnt + 4'd1;
          end
        end

        default: state <= S_IDLE;
      endcase
    end
  end

endmodule

`default_nettype wire
