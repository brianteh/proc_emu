/*
 * Protocol Emulator - smoke test design
 *
 * First milestone of the Jane Street protocol emulator ASIC entry:
 * "get a UART transmitter out of a pin, then make it programmable."
 *
 * Continuously transmits an incrementing byte counter (8N1) on uo_out[0]
 * at 115200 baud from a 50 MHz clock.  This is a fixed-function placeholder
 * that proves the Tiny Tapeout IHP CMOS5L flow end to end (RTL -> GDS ->
 * precheck) before the programmable engine replaces it.
 *
 * SPDX-License-Identifier: Apache-2.0
 */

`default_nettype none

module tt_um_protoemu_smoke (
    input  wire [7:0] ui_in,    // Dedicated inputs
    output wire [7:0] uo_out,   // Dedicated outputs
    input  wire [7:0] uio_in,   // IOs: Input path
    output wire [7:0] uio_out,  // IOs: Output path
    output wire [7:0] uio_oe,   // IOs: Enable path (active high: 0=input, 1=output)
    input  wire       ena,      // always 1 when the design is powered, so you can ignore it
    input  wire       clk,      // clock
    input  wire       rst_n     // reset_n - low to reset
);

  // 50 MHz / 115200 baud = 434.03 -> 434 cycles per bit (0.03% rate error)
  localparam [8:0] CYCLES_PER_BIT = 9'd434;

  // UART TX: bit_idx 0 = start, 1..8 = data (LSB first), 9 = stop
  reg [8:0] baud_cnt;
  reg [3:0] bit_idx;
  reg [7:0] shift;
  reg [7:0] send_cnt;
  reg       tx;

  assign uo_out  = {7'b0000000, tx};
  assign uio_out = 8'h00;
  assign uio_oe  = 8'h00;

  always @(posedge clk) begin
    if (!rst_n) begin
      baud_cnt <= 9'd0;
      bit_idx  <= 4'd0;
      shift    <= 8'h00;   // first byte transmitted is 0x00
      send_cnt <= 8'd0;
      tx       <= 1'b1;    // idle high
    end else begin
      if (baud_cnt == CYCLES_PER_BIT - 9'd1) begin
        baud_cnt <= 9'd0;
        if (bit_idx == 4'd0) begin
          // start bit
          tx      <= 1'b0;
          bit_idx <= 4'd1;
        end else if (bit_idx <= 4'd8) begin
          // data bits, LSB first
          tx      <= shift[0];
          shift   <= {1'b0, shift[7:1]};
          bit_idx <= bit_idx + 4'd1;
        end else begin
          // stop bit; queue the next byte
          tx       <= 1'b1;
          bit_idx  <= 4'd0;
          shift    <= send_cnt + 8'd1;
          send_cnt <= send_cnt + 8'd1;
        end
      end else begin
        baud_cnt <= baud_cnt + 9'd1;
      end
    end
  end

  // List all unused inputs to prevent warnings
  wire _unused = &{ui_in, uio_in, ena, 1'b0};

endmodule
