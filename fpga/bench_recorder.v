/*
 * bench_recorder.v — 19-vpin edge-change recorder with cycle timestamps.
 *
 * Records whenever pins_in[18:0] changes. Each 32-bit entry is
 *   [31:19] delta_cycles since the previous entry (entry 0 has delta 0)
 *   [18:0]  pins after the change
 * where pins = {vpins 18..13, vpins 12..5, vpins 4..0}.
 *
 * If no change occurs for 8191 cycles, a resync entry with the same pins
 * and delta=8191 is written so long idle gaps keep their timing. Recording
 * stops at DEPTH entries (full=1) with no wraparound.
 *
 * SPDX-License-Identifier: Apache-2.0
 */

`default_nettype none

module bench_recorder #(
    parameter integer DEPTH = 4096,
    parameter integer AW    = 12
) (
    input  wire          clk,
    input  wire          rst_n,
    input  wire          start,
    input  wire          stop,
    input  wire          clear,
    input  wire [18:0]   pins_in,
    output reg           wr_en,
    output reg  [AW-1:0] wr_addr,
    output reg  [31:0]   wr_data,
    output reg  [12:0]   count,
    output reg           active,
    output reg           full
);

  localparam [12:0] DEPTH_C = DEPTH[12:0];

  reg [18:0] last_pins;
  reg [12:0] age;

  wire [12:0] delta_next = (age == 13'd8191) ? 13'd8191 : (age + 13'd1);

  always @(posedge clk) begin
    if (!rst_n) begin
      wr_en     <= 1'b0;
      wr_addr   <= {AW{1'b0}};
      wr_data   <= 32'd0;
      count     <= 13'd0;
      active    <= 1'b0;
      full      <= 1'b0;
      last_pins <= 19'd0;
      age       <= 13'd0;
    end else begin
      wr_en <= 1'b0;

      if (clear) begin
        count     <= 13'd0;
        full      <= 1'b0;
        active    <= 1'b0;
        age       <= 13'd0;
        last_pins <= pins_in;
      end else if (stop) begin
        active <= 1'b0;
      end else if (start) begin
        active    <= 1'b1;
        full      <= 1'b0;
        count     <= 13'd1;
        last_pins <= pins_in;
        age       <= 13'd0;
        wr_en     <= 1'b1;
        wr_addr   <= {AW{1'b0}};
        wr_data   <= {13'd0, pins_in};
      end else if (active) begin
        if (pins_in != last_pins) begin
          wr_en     <= 1'b1;
          wr_addr   <= count[AW-1:0];
          wr_data   <= {delta_next, pins_in};
          last_pins <= pins_in;
          age       <= 13'd0;
          if (count == DEPTH_C - 13'd1) begin
            count  <= DEPTH_C;
            full   <= 1'b1;
            active <= 1'b0;
          end else begin
            count <= count + 13'd1;
          end
        end else if (age == 13'd8191) begin
          wr_en   <= 1'b1;
          wr_addr <= count[AW-1:0];
          wr_data <= {13'd8191, pins_in};
          age     <= 13'd0;
          if (count == DEPTH_C - 13'd1) begin
            count  <= DEPTH_C;
            full   <= 1'b1;
            active <= 1'b0;
          end else begin
            count <= count + 13'd1;
          end
        end else begin
          age <= age + 13'd1;
        end
      end
    end
  end

endmodule

`default_nettype wire
