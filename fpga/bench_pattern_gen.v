/*
 * bench_pattern_gen.v — cycle-accurate external-pin pattern player.
 *
 * Pattern RAM entries (32 bits):
 *   [28:16] ext_low[12:0]  (1 = external side pulls the vpin low)
 *   [15:0]  hold_minus1    (hold this value for hold+1 clock cycles)
 *
 * vpins 0..4  are input-only (ui_in[7:3]); vpins 5..12 are the bidirectional
 * uio bank. Output-only vpins 13..18 are never driven from outside. Pin
 * levels are resolved in bench_core as wired-AND with pull-ups, matching
 * open-drain buses and normal push-pull/deferred inputs.
 *
 * The pattern is prefetched through an 8-entry FIFO so consecutive entries
 * (even hold=1) play back without bubbles. A fixed startup flush/latency
 * only shifts the first edge; durations between edges are exact.
 *
 * SPDX-License-Identifier: Apache-2.0
 */

`default_nettype none

module bench_pattern_gen (
    input  wire        clk,
    input  wire        rst_n,
    input  wire        start,
    input  wire        abort,
    input  wire [12:0] len,
    input  wire [12:0] manual,
    output reg         mem_re,
    output reg  [11:0] mem_raddr,
    input  wire [31:0] mem_rdata,
    input  wire        mem_rvalid,
    output reg         busy,
    output reg         done,
    output wire [12:0] ext_low
);

  localparam S_IDLE = 1'b0;
  localparam S_RUN  = 1'b1;

  reg        state;
  reg [1:0]  flush;
  reg [28:0] pf [0:7];
  reg [2:0]  pf_wptr, pf_rptr;
  reg [3:0]  pf_count;
  reg [12:0] issued, popped, len_q;
  reg        holding;
  reg [15:0] rem;
  reg [12:0] ext_low_r;

  wire [28:0] pf_head    = pf[pf_rptr];
  wire [15:0] head_hold  = pf_head[15:0];
  wire [12:0] head_lvl   = pf_head[28:16];
  wire [12:0] outstanding = issued - popped;

  // Pop an entry when idle, or at the exact cycle the current hold expires.
  wire can_pop = (state == S_RUN) && (flush == 2'd0) && (pf_count != 4'd0) &&
                 (!holding || ((rem == 16'd0) && (popped != len_q)));
  wire issue_ok = (state == S_RUN) && (flush == 2'd0) &&
                  (issued < len_q) && (outstanding < 13'd8);

  // Before the first start (or after abort) the pins sit at `manual`.
  // After a pattern completes, `done` holds the final entry's level until
  // the next start/abort so a pattern ending on a non-idle level does not
  // create a spurious trailing edge.
  assign ext_low = ((state == S_RUN) || done) ? ext_low_r : manual;

  always @(posedge clk) begin
    if (!rst_n) begin
      state      <= S_IDLE;
      flush      <= 2'd0;
      mem_re     <= 1'b0;
      mem_raddr  <= 12'd0;
      busy       <= 1'b0;
      done       <= 1'b0;
      ext_low_r  <= 13'd0;
      pf_wptr    <= 3'd0;
      pf_rptr    <= 3'd0;
      pf_count   <= 4'd0;
      issued     <= 13'd0;
      popped     <= 13'd0;
      len_q      <= 13'd0;
      holding    <= 1'b0;
      rem        <= 16'd0;
    end else begin
      mem_re <= 1'b0;

      if (flush != 2'd0)
        flush <= flush - 2'd1;

      // Prefetch FIFO (push from BRAM read port, pop from playback FSM).
      if ((state == S_RUN) && (flush == 2'd0) && mem_rvalid) begin
        pf[pf_wptr] <= mem_rdata[28:0];
        pf_wptr     <= pf_wptr + 3'd1;
      end
      if (can_pop)
        pf_rptr <= pf_rptr + 3'd1;
      case ({(state == S_RUN) && (flush == 2'd0) && mem_rvalid, can_pop})
        2'b10: pf_count <= pf_count + 4'd1;
        2'b01: pf_count <= pf_count - 4'd1;
        default: ;
      endcase

      if (start && (state == S_IDLE)) begin
        pf_wptr  <= 3'd0;
        pf_rptr  <= 3'd0;
        pf_count <= 4'd0;
        issued   <= 13'd0;
        popped   <= 13'd0;
        holding  <= 1'b0;
        rem      <= 16'd0;
        ext_low_r <= manual;
        len_q    <= len;
        if (len == 13'd0) begin
          done <= 1'b1;
          busy <= 1'b0;
        end else begin
          done   <= 1'b0;
          busy   <= 1'b1;
          state  <= S_RUN;
          flush  <= 2'd2;
        end
      end else if (abort) begin
        state   <= S_IDLE;
        busy    <= 1'b0;
        done    <= 1'b0;
        holding <= 1'b0;
        pf_count <= 4'd0;
        pf_wptr  <= 3'd0;
        pf_rptr  <= 3'd0;
        flush    <= 2'd2;
      end else if (state == S_RUN) begin
        if (issue_ok) begin
          mem_re    <= 1'b1;
          mem_raddr <= issued[11:0];
          issued    <= issued + 13'd1;
        end

        if (can_pop) begin
          ext_low_r <= head_lvl;
          rem       <= head_hold;
          popped    <= popped + 13'd1;
          holding   <= 1'b1;
        end else if (holding) begin
          if (rem != 16'd0) begin
            rem <= rem - 16'd1;
          end else if (popped == len_q) begin
            state   <= S_IDLE;
            busy    <= 1'b0;
            done    <= 1'b1;
            holding <= 1'b0;
          end
        end
      end
    end
  end

endmodule

`default_nettype wire
