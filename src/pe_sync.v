/*
 * pe_sync.v — 2-flop synchronizer with free rise/fall edge detection.
 * One instance at the chip top covers all 19 virtual pins.
 *
 * Cycle contract: `sync` during cycle c is `raw` as it was during cycle
 * c-1 (one register of visible latency after the edge that captured it);
 * `rise`/`fall` are 1-cycle strobes derived from consecutive sync values.
 * tools/golden.py's test driver replicates this exactly in Python, so the
 * co-simulation covers the synchronizer too.
 *
 * SPDX-License-Identifier: Apache-2.0
 */

`default_nettype none
`timescale 1ns / 1ps

module pe_sync #(
    parameter W = 19
) (
    input  wire         clk,
    input  wire         rst_n,
    input  wire [W-1:0] raw,
    output wire [W-1:0] sync,
    output wire [W-1:0] rise,
    output wire [W-1:0] fall
);

  reg [W-1:0] q0, q1, q2;

  always @(posedge clk) begin
    if (!rst_n) begin
      q0 <= {W{1'b0}};
      q1 <= {W{1'b0}};
      q2 <= {W{1'b0}};
    end else begin
      q0 <= raw;
      q1 <= q0;
      q2 <= q1;
    end
  end

  assign sync = q1;
  assign rise = q1 & ~q2;
  assign fall = ~q1 & q2;

endmodule

`default_nettype wire
