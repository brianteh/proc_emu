/*
 * pe_engine.v — protocol engine (docs/ISA.md), week-2 increment 2b
 *
 * Adds over 2a:
 *   - CODEC_CFG line codes: NRZ (0), NRZI (1), Manchester TX (2, RX in 2c)
 *   - CODEC_CFG[14] PAIR_EN: CLK slot drives the complement of DATA (USB LS
 *     D+/D- pair); auto-clock ignores it and SET_PINS owns the static pair
 *   - bit stuffer / destuffer: USB (insert 0 after six 1s) and CAN
 *     (insert complement after five equal bits), TX and RX, run-length
 *     persists across instructions of the same stream (data into CRC)
 *   - DPLL: optional re-anchor of the receive bit timer on input edges
 *     (CODEC_CFG[5]) — the sample point becomes edge + half bit
 *   - multi-poly serial CRC (cfg 0x5 poly / 0x6 ctrl / 0x8 residue):
 *     MSB-first non-reflected LFSR, fed on every TX/RX data bit when
 *     CRC_CTRL[7]; CRC_OP reset / append (through codec+stuffer) /
 *     verify (== residue) / feed toggle
 *   - COND CRC_OK / STUFF_ERR live; stickies sticky_stuff / sticky_crcerr
 *
 * Conventions fixed in 2a (see docs/W2_PROGRESS.md F9-F13): state updates
 * at ONE site per state; PUSH_RX always reads isr[7:0]; no-target
 * instructions encode TARGET=PC+1; with all 2b features off, behavior is
 * cycle-identical to week 1 (UART/SPI/I2C suites are the regression gate).
 *
 * SPDX-License-Identifier: Apache-2.0
 */

`default_nettype none
`timescale 1ns / 1ps

module pe_engine #(
    parameter PROG_DEPTH = 256,
    parameter FIFO_DEPTH = 16,
    parameter AW         = 8,
    parameter CAPTURE    = 0     // 1 = edge-capture mode using the store
) (
    input  wire           clk,
    input  wire           rst_n,

    input  wire           prog_wr,
    input  wire [AW-1:0]  prog_waddr,
    input  wire [31:0]    prog_wdata,

    input  wire           cfg_wr,
    input  wire [3:0]     cfg_waddr,
    input  wire [31:0]    cfg_wdata,

    input  wire [18:0]    vpin_in,
    input  wire [18:0]    vpin_rise,
    input  wire [18:0]    vpin_fall,

    // edge capture (only wired on a CAPTURE=1 instance)
    input  wire           cap_arm,
    input  wire           cap_clear,
    input  wire           cap_stop,
    input  wire [15:0]    cap_levels,
    input  wire           cap_edge,
    input  wire           cap_rd,
    output wire [31:0]    cap_rdata,
    output wire [8:0]     cap_count,
    output reg            cap_full,
    output reg            cap_overrun,
    output reg            cap_armed,

    input  wire           tx_push,
    input  wire [7:0]     tx_byte,
    output wire [4:0]     tx_count,
    output wire           tx_full,

    input  wire           rx_pop,
    output wire [4:0]     rx_count,
    output wire           rx_full,
    output wire [7:0]     rx_head,

    output reg            drv_data_lvl,
    output reg            drv_data_oe,
    output reg            drv_clk_lvl,
    output reg            drv_clk_oe,
    output reg            drv_aux_lvl,
    output reg            drv_aux_oe,

    output reg            running,
    output reg            sticky_timeout,
    output reg            sticky_rxovr,
    output reg            sticky_config,
    output reg            sticky_stuff,     // 2b
    output reg            sticky_crcerr,   // 2b
    output reg            irq
`ifdef FORMAL
    ,
    // Formal-only observation outputs (absent from synthesis/simulation).
    // They expose internal invariants to the SymbiYosys harness without
    // changing any behaviour or the normal module interface.
    output wire [4:0]     dbg_tx_diff,
    output wire [4:0]     dbg_rx_diff,
    output wire [8:0]     dbg_crc_ctrl,
    output wire [5:0]     dbg_crc_w,
    output wire [31:0]    dbg_crc_poly,
    output wire [31:0]    dbg_crc_mask,
    output wire [31:0]    dbg_crc_poly_m,
    output wire [31:0]    dbg_crc_base_m,
    output wire [31:0]    dbg_crc_fb0,
    output wire [31:0]    dbg_crc_fb1,
    output wire [3:0]     dbg_stuff_thr
`endif
);

  // ---------------------------------------------------------------- states
  localparam [3:0] S_FETCH     = 4'd0;
  localparam [3:0] S_EXEC      = 4'd1;
  localparam [3:0] S_WAIT_DLY  = 4'd2;
  localparam [3:0] S_WAIT_COND = 4'd3;
  localparam [3:0] S_SHIFT     = 4'd4;
  localparam [3:0] S_POP_WAIT  = 4'd5;
  localparam [3:0] S_HALTED    = 4'd6;
  localparam [3:0] S_WAIT_FLAG = 4'd7;
  localparam [3:0] S_STRETCH   = 4'd8;
  localparam [3:0] S_FETCH2    = 4'd9;   // SRAM fetch pipeline stage

  // opcodes
  localparam OP_NOP_DLY   = 4'h0;
  localparam OP_WAIT_COND = 4'h1;
  localparam OP_SET_PINS  = 4'h2;
  localparam OP_SHIFT_OUT = 4'h3;
  localparam OP_SHIFT_IN  = 4'h4;
  localparam OP_SHIFT_IO  = 4'h5;
  localparam OP_SHIFT_IMM = 4'h6;
  localparam OP_POP_TX    = 4'h7;
  localparam OP_PUSH_RX   = 4'h8;
  localparam OP_CRC_OP    = 4'h9;
  localparam OP_MATCH      = 4'hA;   // masked 8-bit compare (replaces LINE_SPEC)
  localparam OP_LOAD_CNT  = 4'hB;
  localparam OP_DEC_JNZ   = 4'hC;
  localparam OP_BR_BIT    = 4'hD;
  localparam OP_FLAG_SYNC = 4'hE;
  localparam OP_HALT_IRQ  = 4'hF;

  // conditions
  localparam C_ALWAYS       = 5'h00;
  localparam C_NEVER        = 5'h01;
  localparam C_DATA_IN_1    = 5'h02;
  localparam C_DATA_IN_0    = 5'h03;
  localparam C_DATA_RISE    = 5'h04;
  localparam C_DATA_FALL    = 5'h05;
  localparam C_CLK_IN_1     = 5'h06;
  localparam C_CLK_IN_0     = 5'h07;
  localparam C_CLK_RISE     = 5'h08;
  localparam C_CLK_FALL     = 5'h09;
  localparam C_AUX_IN_1     = 5'h0A;
  localparam C_AUX_IN_0     = 5'h0B;
  localparam C_AUX_RISE     = 5'h0C;
  localparam C_AUX_FALL     = 5'h0D;
  localparam C_USB_SE0      = 5'h0E;
  localparam C_TX_EMPTY     = 5'h0F;
  localparam C_TX_NOT_EMPTY = 5'h10;
  localparam C_RX_FULL      = 5'h11;
  localparam C_RX_NOT_FULL  = 5'h12;
  localparam C_CRC_OK       = 5'h13;
  localparam C_STUFF_ERR    = 5'h14;
  localparam C_TIMER_EXPIRED= 5'h15;

  // config register map
  localparam CFG_IN_MAP     = 4'h1;   // [4:0] DIN, [9:5] CIN, [14:10] AIN
  localparam CFG_BIT_PERIOD = 4'h3;
  localparam CFG_CODEC      = 4'h4;   // [1:0] codec, [3:2] stuff, [4] msb,
                                      // [5] dpll, [7:6] autock, [8] stretch
  localparam CFG_CRC_POLY   = 4'h5;   // poly[15:0]
  localparam CFG_CRC_CTRL   = 4'h6;   // [5:0] width, [6] init ones, [7] feed,
                                      // [8] reflected (right-shifting) mode
  localparam CFG_ENG_CTRL   = 4'h7;   // [0] start, [1] stop, [2] clear FIFOs
  localparam CFG_CRC_RESID  = 4'h8;   // resid[15:0]
  localparam CFG_CRC_HI     = 4'h0;   // [15:0] poly[31:16], [31:16] resid[31:16]
  localparam CFG_MATCH      = 4'h2;   // [15:8] mask, [7:0] pattern
  localparam CFG_STICKY_CLR = 4'h9;   // write-only: clear sticky flags


  reg [31:0] instr;
  reg [7:0]  pc;
  reg [3:0]  state;
  reg        running_q;

  // ---------------------------------------------------------------- storage
  // SRAM program store (variant): 256 x 32 two-port macro. Port A fetches,
  // port B loads and prefetches the chain successor. A synchronous store
  // costs one fetch pipeline stage (S_FETCH -> S_FETCH2).
  wire        a_en;
  wire [7:0]  a_addr;
  wire [31:0] a_dout;
  reg         b_en, b_wen;
  reg  [7:0]  b_addr;
  reg  [31:0] b_din;
  wire [31:0] b_dout;

  // edge-capture state (CAPTURE=1 only; constant-pruned when CAPTURE=0).
  // The store is the engine's 256x32 program SRAM: port B writes the ring
  // while the engine is halted, port A serves the host dump. The ring is
  // stop-on-full at 256 records (9-bit count including the full value 256).
  reg  [8:0]  cap_wptr;
  reg  [8:0]  cap_rptr;
  reg  [15:0] cap_now;
  reg  [31:0] cap_shadow;
  wire        cap_read_mode = CAPTURE && !running;

  assign cap_count = cap_wptr;
  assign cap_rdata = (CAPTURE && (cap_rptr < cap_wptr)) ? cap_shadow
                                                        : 32'd0;

  assign a_en   = cap_read_mode ? 1'b1 : (state == S_FETCH);
  assign a_addr = cap_read_mode ? cap_rptr[7:0] : pc[7:0];

  pe_sram_256x32 u_store (
      .clk(clk),
      .a_en(a_en), .a_wen(1'b0), .a_addr(a_addr), .a_din(32'd0),
      .a_dout(a_dout),
      .b_en(b_en), .b_wen(b_wen), .b_addr(b_addr), .b_din(b_din),
      .b_dout(b_dout));

  wire        cd_chain;      // codec_cfg[9], declared early for port-B mux

  // port-B mux: capture write (while armed) > host load > chain
  // successor read > chain lookahead read. A program load is refused while
  // capture is armed, so the host cannot race the ring.
  reg        pf_issue;        // drive the lookahead read this cycle
  reg [7:0]  pf_addr;
  reg        pf_latch;        // capture the lookahead data this cycle
  reg [31:0] pf_next;         // prog[pc+2], ready for the next handover

  always @* begin
    b_en   = 1'b0;
    b_wen  = 1'b0;
    b_addr = 8'd0;
    b_din  = 32'd0;
    if (CAPTURE && cap_armed) begin
      if (cap_edge && (cap_wptr < 9'd256)) begin
        b_en   = 1'b1;
        b_wen  = 1'b1;
        b_addr = cap_wptr[7:0];
        b_din  = {cap_now, cap_levels};
      end
    end else if (prog_wr) begin
      b_en   = 1'b1;
      b_wen  = 1'b1;
      b_addr = prog_waddr[7:0];
      b_din  = prog_wdata;
    end else if (cd_chain && state == S_FETCH2) begin
      b_en   = 1'b1;                  // chain successor = prog[pc+1]
      b_addr = pc + 8'd1;
    end else if (cd_chain && state == S_EXEC) begin
      b_en   = 1'b1;                  // lookahead successor = prog[pc+2]
      b_addr = pc + 8'd2;
    end else if (cd_chain && pf_issue) begin
      b_en   = 1'b1;
      b_addr = pf_addr;
    end
  end

  reg [15:0] dly_cnt;
  reg [15:0] wd_cnt;
  reg        wd_active;

  // shift machinery
  reg [15:0] bit_dly;
  reg [5:0]  bit_cnt;
  reg [5:0]  tx_cnt;
  reg        second_half;
  reg [15:0] mid_dly;
  reg        mid_active;    // 2b: also set for Manchester TX
  reg [31:0] osr;
  reg [31:0] isr;
  reg [7:0]  imm_sh;         // SHIFT_IMM source; the OSR is preserved
  reg        imm_active;     // current shift sources imm_sh
  reg [31:0] chain_instr;    // prefetched chain successor
  reg        chain_valid;    // successor is shift-like and chaining is on
  reg [7:0]  loop_cnt;
  reg [7:0]  flags;

  // codec / stuffer / dpll / crc state (2b)
  reg [3:0]  tx_rle;         // TX run length (logical stream, up to 15)
  reg [3:0]  rx_rle;         // RX run length (decoded stream, up to 15)
  reg        tx_last;        // last logical TX bit (CAN rule)
  reg        edge_seen;      // a D+ transition was observed since the
                             // last NRZI sample (gap-proof decode)
  reg        rx_prev_dec;   // last decoded bit (CAN run bookkeeping)
  reg        tx_stuff_pend;  // stuff bit owed by the TX stream
  reg        man_bit;        // Manchester: current bit (second half)
  reg [31:0] crc;            // LFSR state (width from CRC_CTRL[5:0], up to 32)
  reg        crc_app;        // CRC append in progress
  reg        crc_ok_q;       // last CRC_OP verify result

  // config
  reg [4:0]  din_map, cin_map, ain_map;
  reg [15:0] bit_period;
  reg [14:0] codec_cfg;      // [14] PAIR_EN (D+ DATA, D- ~DATA)
  reg [31:0] crc_poly, crc_resid;
  reg [8:0]  crc_ctrl;
  reg [7:0]  match_pat, match_mask;   // MATCH: masked 8-bit compare

  // decoded instruction fields
  wire [3:0]  f_op     = instr[31:28];
  wire [4:0]  f_cond   = instr[27:23];
  wire [7:0]  f_target = instr[22:15];
  wire [7:0]  f_imm    = instr[14:7];
  wire [6:0]  f_ss     = instr[6:0];
  // MATCH byte selection: IMM[0] chooses ISR(0)/OSR(1), IMM[2:1] chooses
  // one of the four 8-bit lanes. IMM=0/1 keep the original lane-0 behavior.
  wire [31:0] match_word = f_imm[0] ? osr : isr;
  wire [7:0]  match_byte = (f_imm[2:1] == 2'd0) ? match_word[7:0]   :
                           (f_imm[2:1] == 2'd1) ? match_word[15:8]  :
                           (f_imm[2:1] == 2'd2) ? match_word[23:16] :
                                                  match_word[31:24];

  wire [15:0] dly_timed = (f_imm * bit_period) >> 1;
  wire [15:0] dly_val  = (f_cond == C_TIMER_EXPIRED) ? dly_timed
                                                     : {8'b0, f_imm};
  wire [15:0] half_per = (bit_period + 16'd1) >> 1;

  // codec config decode
  wire [1:0]  cd_codec   = codec_cfg[1:0];
  wire [1:0]  cd_stuff   = codec_cfg[3:2];
  wire        cd_msb     = codec_cfg[4];
  wire        cd_dpll    = codec_cfg[5];
  wire        cd_autock  = |codec_cfg[7:6];
  wire        cd_stretch = codec_cfg[8];
  assign      cd_chain   = codec_cfg[9];
  wire [3:0]  cd_stuff_thr = codec_cfg[13:10];  // 0 = mode default
  wire        cd_pair    = codec_cfg[14];       // D- = complement(D+)

  // crc config decode. CRC_CTRL[8] selects the reflected (right-shifting)
  // LFSR used by CRC-32/ISO-HDLC; the program supplies the reflected
  // polynomial and shifts data LSB-first.
  wire [5:0]  crc_w      = crc_ctrl[5:0];
  wire        crc_en     = crc_ctrl[7];
  wire        crc_reflect = crc_ctrl[8];
  // per-bit width mask (comparator form; avoids a 32-bit barrel shifter)
  wire [31:0] crc_mask;
  genvar g_crc_i;
  generate
    for (g_crc_i = 0; g_crc_i < 32; g_crc_i = g_crc_i + 1) begin : g_crc_mask
      localparam [5:0] CRC_BIT = g_crc_i[5:0];
      assign crc_mask[g_crc_i] = (crc_w > CRC_BIT);
    end
  endgenerate
  // 1..32 -> 0..31; 5-bit wrap maps width 32 (crc_w[4:0] == 0) to 31
  wire [4:0]  crc_idx    = crc_w[4:0] - 5'd1;
  wire        crc_top    = crc_reflect ? crc[0] : crc[crc_idx];
  wire [31:0] crc_shift  = crc_reflect ? {1'b0, crc[31:1]}
                                       : {crc[30:0], 1'b0};
  // serial CRC next-state terms shared by the TX and RX feed paths:
  //   fb0 = next state for input bit 0; fb1 = fb0 ^ poly for input bit 1
  // (linearity: base ^ (top^b)*poly == (base ^ top*poly) ^ b*poly)
  wire [31:0] crc_base_m = crc_shift & crc_mask;
  wire [31:0] crc_poly_m = crc_poly & crc_mask;
  wire [31:0] crc_fb0    = crc_base_m ^ (crc_top ? crc_poly_m : 32'd0);
  wire [31:0] crc_fb1    = crc_fb0 ^ crc_poly_m;

  // stuffer thresholds: CODEC_CFG[13:10] overrides (1..15) when nonzero;
  // 0 keeps the legacy mode defaults (USB after six 1s, CAN after five equal)
  wire [3:0]  stuff_thr = (cd_stuff_thr != 4'd0) ? cd_stuff_thr
                          : (cd_stuff == 2'd1) ? 4'd6   // USB: after six 1s
                          : (cd_stuff == 2'd2) ? 4'd5   // CAN: after five equal
                          : 4'd15;                      // never

  // shift kinds (append counts as TX)
  wire sh_tx = (f_op == OP_SHIFT_OUT) || (f_op == OP_SHIFT_IO) ||
               (f_op == OP_SHIFT_IMM) || crc_app;
  wire sh_rx = (f_op == OP_SHIFT_IN) || (f_op == OP_SHIFT_IO);

  // chaining (W3): a shift-like instruction may hand over to the next
  // instruction at its completion tick, with no FETCH/EXEC gap. The next
  // instruction is prefetched from the SRAM store.
  wire [31:0] next_instr  = b_dout;      // prog[pc+1], read in S_FETCH2
  wire [31:0] next2_instr = pf_next;     // prog[pc+2], prefetched

  function chain_ok;
    input [31:0] w;
    begin
      case (w[31:28])
        OP_SHIFT_OUT, OP_SHIFT_IN, OP_SHIFT_IO, OP_SHIFT_IMM:
          chain_ok = 1'b1;
        OP_CRC_OP:
          chain_ok = ((w[14:7] & 8'h03) == 8'h01);
        default:
          chain_ok = 1'b0;
      endcase
    end
  endfunction

  // ---------------------------------------------------------------- FIFOs
  localparam PTRW = $clog2(FIFO_DEPTH);
  // ENG_CTRL clear is a synchronous FIFO reset.  It must override every
  // same-cycle push/pop (host, bridge, or engine core), not just the pointer
  // assignments in the config case: otherwise the pointer and count could
  // see different winners and disagree.  Formal harness: verif/formal.
  wire fifo_clear = cfg_wr && (cfg_waddr == CFG_ENG_CTRL) && cfg_wdata[2];

  reg [7:0] tx_mem [0:FIFO_DEPTH-1];
  reg [PTRW-1:0] tx_wr_ptr, tx_rd_ptr;
  reg [4:0]      tx_count_q;

  reg [7:0] rx_mem [0:FIFO_DEPTH-1];
  reg [PTRW-1:0] rx_wr_ptr, rx_rd_ptr;
  reg [4:0]      rx_count_q;

  assign tx_count = tx_count_q;
  assign tx_full  = (tx_count_q == FIFO_DEPTH[4:0]);
  assign rx_count = rx_count_q;
  assign rx_full  = (rx_count_q == FIFO_DEPTH[4:0]);
  assign rx_head  = rx_mem[rx_rd_ptr];

  // ---------------------------------------------------------------- cond eval
  function pin_bit;
    input [18:0] vec;
    input [4:0]  idx;
    begin
      pin_bit = (idx < 5'd19) ? vec[idx] : 1'b0;
    end
  endfunction

  wire din_lvl  = pin_bit(vpin_in,   din_map);
  wire cin_lvl  = pin_bit(vpin_in,   cin_map);
  wire ain_lvl  = pin_bit(vpin_in,   ain_map);
  wire din_rise = pin_bit(vpin_rise, din_map);
  wire din_fall = pin_bit(vpin_fall, din_map);
  wire cin_rise = pin_bit(vpin_rise, cin_map);
  wire cin_fall = pin_bit(vpin_fall, cin_map);
  wire ain_rise = pin_bit(vpin_rise, ain_map);
  wire ain_fall = pin_bit(vpin_fall, ain_map);

  reg cond_true_r;
  always @* begin
    case (f_cond)
      C_ALWAYS:        cond_true_r = 1'b1;
      C_NEVER:         cond_true_r = 1'b0;
      C_DATA_IN_1:     cond_true_r = din_lvl;
      C_DATA_IN_0:     cond_true_r = ~din_lvl;
      C_DATA_RISE:     cond_true_r = din_rise;
      C_DATA_FALL:     cond_true_r = din_fall;
      C_CLK_IN_1:      cond_true_r = cin_lvl;
      C_CLK_IN_0:      cond_true_r = ~cin_lvl;
      C_CLK_RISE:      cond_true_r = cin_rise;
      C_CLK_FALL:      cond_true_r = cin_fall;
      C_AUX_IN_1:      cond_true_r = ain_lvl;
      C_AUX_IN_0:      cond_true_r = ~ain_lvl;
      C_AUX_RISE:      cond_true_r = ain_rise;
      C_AUX_FALL:      cond_true_r = ain_fall;
      C_USB_SE0:       cond_true_r = (din_lvl == 1'b0) && (cin_lvl == 1'b0);
      C_TX_EMPTY:      cond_true_r = (tx_count_q == 5'd0);
      C_TX_NOT_EMPTY:  cond_true_r = (tx_count_q != 5'd0);
      C_RX_FULL:       cond_true_r = (rx_count_q == FIFO_DEPTH[4:0]);
      C_RX_NOT_FULL:   cond_true_r = (rx_count_q != FIFO_DEPTH[4:0]);
      C_CRC_OK:        cond_true_r = crc_ok_q;          // 2b
      C_STUFF_ERR:     cond_true_r = sticky_stuff;     // 2b
      C_TIMER_EXPIRED: cond_true_r = (dly_cnt == 16'd0);
      default:         cond_true_r = 1'b0;
    endcase
  end

  // per-posedge action flags (blocking temps)
  reg pop_tx_now;
  reg push_rx_now;
  reg [7:0] push_rx_byte;
  reg irq_pulse_now;
  reg consumed_data;     // this tick consumed a DATA bit (vs a stuff bit)
  reg [5:0] bit_cnt_next;  // blocking temp: the post-tick bit count
  reg [5:0] cnt_now;       // blocking temp: the shift's CNT
  reg [3:0] ci_op;         // chain successor fields
  reg [7:0] ci_imm;
  reg [5:0] ci_cnt;

  // -------------------------------------------------------------- helpers
  task apply_sideset;
    input [6:0] ss;
    begin
      case (ss[1:0])
        2'b01: begin drv_data_lvl <= 1'b0; drv_data_oe <= 1'b1; end
        2'b10: begin drv_data_lvl <= 1'b1; drv_data_oe <= 1'b1; end
        2'b11: begin drv_data_lvl <= ~drv_data_lvl; drv_data_oe <= 1'b1; end
        default: ;
      endcase
      case (ss[3:2])
        2'b01: begin drv_clk_lvl <= 1'b0;  drv_clk_oe <= 1'b1; end
        2'b10: begin drv_clk_lvl <= 1'b1; drv_clk_oe <= 1'b1; end
        2'b11: begin drv_clk_lvl <= ~drv_clk_lvl; drv_clk_oe <= 1'b1; end
        default: ;
      endcase
      case (ss[5:4])
        2'b01: begin drv_aux_lvl <= 1'b0; drv_aux_oe <= 1'b1; end
        2'b10: begin drv_aux_lvl <= 1'b1; drv_aux_oe <= 1'b1; end
        2'b11: begin drv_aux_oe <= 1'b0; end
        default: ;
      endcase
    end
  endtask

  task release_pins;
    begin
      drv_data_oe <= 1'b0;
      drv_clk_oe  <= 1'b0;
      drv_aux_oe  <= 1'b0;
    end
  endtask

  // MSB/LSB-aware funnel for receive bits
  task rx_funnel;
    input bit_i;
    begin
      if (cd_msb)
        isr <= {isr[30:0], bit_i};
      else
        isr <= {isr[31:8], bit_i, isr[7:1]};
    end
  endtask

  // serial CRC update, 1..32 bits wide. Non-reflected is MSB-first with a
  // left shift; reflected is LSB-first with a right shift and the reflected
  // polynomial (CRC-32/ISO-HDLC). Masked to the configured width so the
  // register matches the golden model at every width. The shared crc_fb0/
  // crc_fb1 terms above select by the input bit.

  // ---------------------------------------------------------- TX bit path
  // Drive one logical bit through line codec + stuffer bookkeeping.
  // The CALLER sources the bit (OSR / literal / LFSR) and advances its
  // source only when this task reports consumed_data=1 (a pending stuff
  // bit consumes nothing). Nonblocking-read lesson from F9/F12: tasks
  // never read a value assigned in the same posedge.
  task tx_drive_bit;
    input logical;
    reg drive;
    reg lvl;
    reg drive_data;
    begin
      if (tx_stuff_pend) begin
        // owed stuff bit: USB inserts 0; CAN inserts complement
        drive = (cd_stuff == 2'd1) ? 1'b0 : ~tx_last;
        tx_stuff_pend <= 1'b0;
        if (cd_stuff == 2'd1)
          tx_rle <= 4'd0;             // inserted 0 resets the ones-run
        else begin
          tx_rle  <= 4'd1;            // CAN: new run of the inserted bit
          tx_last <= drive;
        end
        consumed_data = 1'b0;
      end else begin
        drive = logical;
        consumed_data = 1'b1;
        // feed the CRC with data bits (never with append bits); in full-
        // duplex SHIFT_IO the RX sample is the single feed (RX wins, made
        // explicit here instead of relying on assignment order)
        if (crc_en && !crc_app && !sh_rx)
          crc <= logical ? crc_fb1 : crc_fb0;
        // run-length bookkeeping
        if (cd_stuff == 2'd1) begin               // USB: count 1s
          if (logical) begin
            tx_rle <= tx_rle + 4'd1;
            if (tx_rle + 4'd1 >= stuff_thr)
              tx_stuff_pend <= 1'b1;
          end else
            tx_rle <= 4'd0;
          tx_last <= logical;
        end else if (cd_stuff == 2'd2) begin      // CAN: count equal bits
          if (logical == tx_last) begin
            tx_rle <= tx_rle + 4'd1;
            if (tx_rle + 4'd1 >= stuff_thr)
              tx_stuff_pend <= 1'b1;
          end else
            tx_rle <= 4'd1;
          tx_last <= logical;
        end
      end

      // line codec: compute the D+ level first so pair mode can drive its
      // complement on the CLK slot without reading a same-edge assignment
      lvl = drv_data_lvl;
      drive_data = 1'b0;
      case (cd_codec)
        2'd0: begin  // NRZ
          lvl = drive;
          drive_data = 1'b1;
        end
        2'd1: begin  // NRZI: 0 = transition, 1 = hold (line stays driven)
          lvl = drive ? drv_data_lvl : ~drv_data_lvl;
          drive_data = 1'b1;
          man_bit <= drive;
        end
        2'd2: begin  // Manchester (G.E.T): 0 = high->low, 1 = low->high
          lvl = ~drive;             // first half
          drive_data = 1'b1;
          man_bit      <= drive;    // second half at the mid tick
        end
        default: ;
      endcase
      if (drive_data) begin
        drv_data_lvl <= lvl;
        drv_data_oe  <= 1'b1;
      end
      if (cd_pair) begin
        drv_clk_lvl <= ~lvl;
        drv_clk_oe  <= 1'b1;
      end
    end
  endtask

  // ---------------------------------------------------------- RX bit path
  // Decode one sample through the line codec and destuffer. Sets
  // consumed_data = 0 when the sample is a discarded stuffed bit.
  // NRZI decode is TRANSITION-BASED: a bit is 0 iff a line transition
  // was observed since the previous sample (edge_seen is tracked
  // continuously, so transitions during inter-instruction gaps still
  // decode — a level-comparison decode would miss them).
  task rx_sample_bit;
    reg decoded;
    begin
      // line codec decode
      if (cd_codec == 2'd1) begin
        decoded = ~edge_seen;
        edge_seen <= 1'b0;
      end else begin
        decoded = din_lvl;
      end

      // destuffer
      if ((cd_stuff == 2'd1) && (rx_rle >= stuff_thr)) begin
        // USB: the bit after six 1s must be a stuffed 0
        if (decoded != 1'b0)
          sticky_stuff <= 1'b1;
        rx_rle        <= 4'd0;
        consumed_data = 1'b0;
      end else if ((cd_stuff == 2'd2) && (rx_rle >= stuff_thr)) begin
        // CAN: the bit after five equal must be the complement
        if (decoded == rx_prev_dec)
          sticky_stuff <= 1'b1;
        rx_rle        <= 4'd1;
        consumed_data = 1'b0;
      end else begin
        rx_funnel(decoded);
        if (crc_en)
          crc <= decoded ? crc_fb1 : crc_fb0;
        consumed_data = 1'b1;
        // run-length bookkeeping
        if (cd_stuff == 2'd1) begin               // USB: count 1s
          if (decoded)
            rx_rle <= rx_rle + 4'd1;
          else
            rx_rle <= 4'd0;
        end else if (cd_stuff == 2'd2) begin       // CAN: equal bits
          if (decoded == rx_prev_dec)
            rx_rle <= rx_rle + 4'd1;
          else
            rx_rle <= 4'd1;
        end
      end
      rx_prev_dec <= decoded;
    end
  endtask

  // -------------------------------------------------------------- main
  always @(posedge clk) begin
    pop_tx_now    = 1'b0;
    push_rx_now   = 1'b0;
    push_rx_byte  = 8'h00;
    irq_pulse_now = 1'b0;
    consumed_data = 1'b0;

    if (!rst_n) begin
      state          <= S_FETCH;
      pc             <= 8'd0;
      instr          <= 32'd0;
      running_q      <= 1'b0;
      running        <= 1'b0;
      dly_cnt        <= 16'd0;
      wd_cnt         <= 16'd0;
      wd_active      <= 1'b0;
      bit_dly        <= 16'd0;
      bit_cnt        <= 6'd0;
      tx_cnt         <= 6'd0;
      second_half    <= 1'b0;
      mid_dly        <= 16'd0;
      mid_active     <= 1'b0;
      osr            <= 32'd0;
      isr            <= 32'd0;
      imm_sh         <= 8'd0;
      imm_active     <= 1'b0;
      chain_instr    <= 32'd0;
      chain_valid    <= 1'b0;
      pf_issue       <= 1'b0;
      pf_latch       <= 1'b0;
      pf_addr        <= 8'd0;
      pf_next        <= 32'd0;
      loop_cnt       <= 8'd0;
      flags          <= 8'd0;
      tx_rle         <= 4'd0;
      rx_rle         <= 4'd0;
      tx_last        <= 1'b0;
      edge_seen      <= 1'b0;
      rx_prev_dec    <= 1'b0;
      tx_stuff_pend  <= 1'b0;
      man_bit        <= 1'b0;
      crc            <= 32'd0;
      crc_app        <= 1'b0;
      crc_ok_q       <= 1'b0;
      din_map        <= 5'd31;
      cin_map        <= 5'd31;
      ain_map        <= 5'd31;
      bit_period     <= 16'd0;
      codec_cfg      <= 15'd0;
      crc_poly       <= 32'd0;
      crc_ctrl       <= 9'd0;
      crc_resid      <= 32'd0;
      match_pat      <= 8'd0;
      match_mask     <= 8'hFF;   // definite compare until configured
      drv_data_lvl   <= 1'b0; drv_data_oe <= 1'b0;
      drv_clk_lvl    <= 1'b0;  drv_clk_oe  <= 1'b0;
      drv_aux_lvl    <= 1'b0;  drv_aux_oe  <= 1'b0;
      sticky_timeout <= 1'b0;
      sticky_rxovr   <= 1'b0;
      sticky_config  <= 1'b0;
      sticky_stuff   <= 1'b0;
      sticky_crcerr  <= 1'b0;
      irq            <= 1'b0;
      tx_wr_ptr <= {PTRW{1'b0}}; tx_rd_ptr <= {PTRW{1'b0}}; tx_count_q <= 5'd0;
      rx_wr_ptr <= {PTRW{1'b0}}; rx_rd_ptr <= {PTRW{1'b0}}; rx_count_q <= 5'd0;
      cap_wptr    <= 9'd0;
      cap_rptr    <= 9'd0;
      cap_now     <= 16'd0;
      cap_shadow  <= 32'd0;
      cap_full    <= 1'b0;
      cap_overrun <= 1'b0;
      cap_armed   <= 1'b0;
    end else begin
      // ---------------- host-side FIFO ports (live even when halted)
      if (tx_push && !tx_full && !fifo_clear) begin
        tx_mem[tx_wr_ptr] <= tx_byte;
        tx_wr_ptr <= tx_wr_ptr + 1'b1;
      end
      if (rx_pop && (rx_count_q != 5'd0) && !fifo_clear)
        rx_rd_ptr <= rx_rd_ptr + 1'b1;

      // ---------------- edge capture (CAPTURE=1 instance only)
      if (CAPTURE) begin
        cap_now <= cap_now + 16'd1;
        if (cap_read_mode)
          cap_shadow <= a_dout;
        if (cap_arm && !running) begin
          cap_armed   <= 1'b1;
          cap_wptr    <= 9'd0;
          cap_rptr    <= 9'd0;
          cap_full    <= 1'b0;
          cap_overrun <= 1'b0;
        end else if (cap_clear) begin
          cap_wptr    <= 9'd0;
          cap_rptr    <= 9'd0;
          cap_full    <= 1'b0;
          cap_overrun <= 1'b0;
        end else begin
          if (cap_stop)
            cap_armed <= 1'b0;
          if (cap_armed && !cap_stop && !running && cap_edge) begin
            if (cap_wptr < 9'd256) begin
              cap_wptr <= cap_wptr + 9'd1;
              if (cap_wptr == 9'd255)
                cap_full <= 1'b1;
            end else begin
              cap_overrun <= 1'b1;
            end
          end
          if (cap_rd && (cap_rptr < cap_wptr))
            cap_rptr <= cap_rptr + 9'd1;
        end
      end

      // ---------------- config
      if (cfg_wr) begin
        case (cfg_waddr)
          CFG_IN_MAP: begin
            din_map <= cfg_wdata[4:0];
            cin_map <= cfg_wdata[9:5];
            ain_map <= cfg_wdata[14:10];
          end
          CFG_BIT_PERIOD: bit_period <= cfg_wdata[15:0];
          CFG_CODEC:      codec_cfg  <= cfg_wdata[14:0];
          CFG_STICKY_CLR: begin
            // write-only clear for sticky_timeout/rxovr/config/stuff/crcerr
            sticky_timeout <= 1'b0;
            sticky_rxovr   <= 1'b0;
            sticky_config  <= 1'b0;
            sticky_stuff   <= 1'b0;
            sticky_crcerr  <= 1'b0;
          end
          CFG_MATCH: begin
            // {mask[15:8], pattern[7:0]}: an 8-bit masked compare.  A mask bit
            // of 1 means "this bit must match"; 0 means don't care.  Reset
            // value is mask=0xFF, pattern=0x00, so an unconfigured MATCH is a
            // definite compare against zero, never a wildcard.
            match_pat  <= cfg_wdata[7:0];
            match_mask <= cfg_wdata[15:8];
          end
          CFG_CRC_CTRL:    crc_ctrl <= (cfg_wdata[5:0] == 6'd0)
                                        ? {cfg_wdata[8:6], 6'd1}
                                        : ((cfg_wdata[5:0] > 6'd32)
                                           ? {cfg_wdata[8:6], 6'd32}
                                           : cfg_wdata[8:0]);
          CFG_CRC_POLY:    crc_poly[15:0]  <= cfg_wdata[15:0];
          CFG_CRC_RESID:   crc_resid[15:0] <= cfg_wdata[15:0];
          CFG_CRC_HI: begin
            crc_poly[31:16]  <= cfg_wdata[15:0];
            crc_resid[31:16] <= cfg_wdata[31:16];
          end
          CFG_ENG_CTRL: begin
            // An arm accepted in this same cycle also blocks start: the host
            // must not be able to arm capture and start the engine together
            // and leave both armed and running.
            if (cfg_wdata[0] && !cap_armed && !(cap_arm && !running)) begin
              running_q <= 1'b1;
              running   <= 1'b1;
              state     <= S_FETCH;
              pc        <= 8'd0;
              // stream state resets with the program (F13 lesson: no
              // stale stuff/CRC state across programs)
              tx_rle        <= 4'd0;
              rx_rle        <= 4'd0;
              tx_stuff_pend <= 1'b0;
              rx_prev_dec   <= 1'b0;
              crc_app       <= 1'b0;
              imm_active    <= 1'b0;
              chain_valid   <= 1'b0;
            end
            if (cfg_wdata[1]) begin
              running_q <= 1'b0;
              running   <= 1'b0;
              release_pins;
            end
            // cfg_wdata[2] (fifo_clear) is handled in the single FIFO update
            // site below so it atomically overrides same-cycle push/pop.
          end
          default: ;
        endcase
      end

      // ---------------- program store (SRAM: port B mux handles writes)
      if (pf_latch) begin
        pf_next  <= b_dout;
        pf_latch <= 1'b0;
      end
      if (pf_issue) begin
        pf_latch <= 1'b1;
        pf_issue <= 1'b0;
      end

      // ---------------- engine core
      if (running && running_q) begin
        // continuous transition tracking (NRZI gap-proof decode)
        if (din_rise || din_fall)
          edge_seen <= 1'b1;

        case (state)
          S_FETCH: begin
            state <= S_FETCH2;          // SRAM read issued this cycle
          end

          S_FETCH2: begin
            instr <= a_dout;            // prog[pc], one-cycle latency
            state <= S_EXEC;
          end

          S_EXEC: begin
            apply_sideset(f_ss);

            case (f_op)
              OP_NOP_DLY: begin
                if (dly_val <= 16'd2) begin
                  pc    <= cond_true_r ? f_target : (pc + 8'd1);
                  state <= S_FETCH;
                end else begin
                  dly_cnt <= dly_val - 16'd2;
                  state   <= S_WAIT_DLY;
                end
              end

              OP_WAIT_COND: begin
                if (f_cond == C_TIMER_EXPIRED) begin
                  dly_cnt <= dly_val;
                  state   <= S_WAIT_DLY;
                end else begin
                  wd_cnt    <= dly_timed;
                  wd_active <= (f_imm != 8'd0);
                  state     <= S_WAIT_COND;
                end
              end

              OP_SET_PINS: begin
                drv_data_lvl <= f_imm[0];
                drv_data_oe  <= f_imm[1];
                drv_clk_lvl  <= f_imm[2];
                drv_clk_oe   <= f_imm[3];
                drv_aux_lvl  <= f_imm[4];
                drv_aux_oe   <= f_imm[5];
                pc    <= cond_true_r ? f_target : (pc + 8'd1);
                state <= S_FETCH;
              end

              OP_SHIFT_OUT, OP_SHIFT_IN, OP_SHIFT_IO: begin
                if (cd_autock) begin
                  // auto-clock path: NRZ only (SPI / I2C); first
                  // bit-start tick AT the issue posedge
                  chain_valid <= 1'b0;
                  imm_active  <= 1'b0;
                  bit_cnt <= (f_imm == 8'd0) ? 6'd32 : f_imm[5:0];
                  tx_cnt  <= sh_tx ? (((f_imm == 8'd0) ? 6'd32 : f_imm[5:0]) - 6'd1)
                                   : 6'd0;
                  second_half <= 1'b1;
                  bit_dly     <= half_per;
                  if (sh_tx) begin
                    // NRZ drive of the first bit (no stuffer here)
                    if (cd_msb) begin
                      drv_data_lvl <= osr[31];
                      osr          <= {osr[30:0], 1'b0};
                    end else begin
                      drv_data_lvl <= osr[0];
                      osr          <= {1'b0, osr[31:1]};
                    end
                    drv_data_oe  <= 1'b1;
                  end
                  drv_clk_lvl <= 1'b0;
                  drv_clk_oe  <= 1'b1;
                  state       <= S_SHIFT;
                end else begin
                  // W1-style path: first bit AT issue, through the
                  // codec/stuffer (TX) and destuffer (RX)
                  imm_active <= 1'b0;
                  cnt_now = (f_imm == 8'd0) ? 6'd32 : f_imm[5:0];
                  if (sh_tx) begin
                    tx_drive_bit(cd_msb ? osr[31] : osr[0]);
                    if (consumed_data) begin
                      if (cd_msb) osr <= {osr[30:0], 1'b0};
                      else        osr <= {1'b0, osr[31:1]};
                    end
                  end
                  if (sh_rx)
                    rx_sample_bit();
                  // decrement only when a DATA bit was consumed: a
                  // discarded stuffed RX sample or an owed TX stuff bit
                  // extends the shift instead of counting
                  if (consumed_data)
                    bit_cnt_next = cnt_now - 6'd1;
                  else
                    bit_cnt_next = cnt_now;
                  bit_cnt <= bit_cnt_next;
                  if (cd_chain) begin
                    chain_instr <= next_instr;
                    chain_valid <= chain_ok(next_instr);
                    pf_latch    <= 1'b1;   // capture prog[pc+2] next cycle
                  end else begin
                    chain_valid <= 1'b0;
                  end
                  if (bit_cnt_next == 6'd0) begin
                    pc    <= cond_true_r ? f_target : (pc + 8'd1);
                    state <= S_FETCH;
                  end else begin
                    bit_dly    <= bit_period;
                    mid_active <= (cd_codec == 2'd2) && sh_tx;
                    mid_dly    <= half_per;
                    state      <= S_SHIFT;
                  end
                end
              end

              OP_SHIFT_IMM: begin
                // literal byte out; the immediate is shifted from its own
                // register so the OSR survives (needed for chained packets)
                if (cd_autock) begin
                  // auto-clock (NRZ): first bit at issue, clock pulses
                  chain_valid <= 1'b0;
                  imm_active  <= 1'b0;
                  if (cd_msb) begin
                    drv_data_lvl <= f_imm[7];
                    osr          <= {f_imm[6:0], 25'd0};
                  end else begin
                    drv_data_lvl <= f_imm[0];
                    osr          <= {25'd0, f_imm[7:1]};
                  end
                  drv_data_oe  <= 1'b1;
                  bit_cnt      <= 6'd8;
                  tx_cnt       <= 6'd7;
                  second_half  <= 1'b1;
                  bit_dly      <= half_per;
                  drv_clk_lvl  <= 1'b0;
                  drv_clk_oe   <= 1'b1;
                  state        <= S_SHIFT;
                end else begin
                  // W1 path: through the codec/stuffer; imm_sh sources all
                  // 8 bits, the OSR is untouched
                  imm_sh     <= f_imm;
                  imm_active <= 1'b1;
                  tx_drive_bit(cd_msb ? f_imm[7] : f_imm[0]);
                  if (consumed_data) begin
                    if (cd_msb) imm_sh <= {f_imm[6:0], 1'b0};
                    else        imm_sh <= {1'b0, f_imm[7:1]};
                    bit_cnt_next = 6'd7;
                  end else begin
                    bit_cnt_next = 6'd8;
                  end
                  bit_cnt <= bit_cnt_next;
                  if (cd_chain) begin
                    chain_instr <= next_instr;
                    chain_valid <= chain_ok(next_instr);
                    pf_latch    <= 1'b1;   // capture prog[pc+2] next cycle
                  end else begin
                    chain_valid <= 1'b0;
                  end
                  if (bit_cnt_next == 6'd0) begin
                    pc    <= cond_true_r ? f_target : (pc + 8'd1);
                    state <= S_FETCH;
                  end else begin
                    bit_dly    <= bit_period;
                    mid_active <= (cd_codec == 2'd2) && sh_tx;
                    mid_dly    <= half_per;
                    state      <= S_SHIFT;
                  end
                end
              end

              OP_CRC_OP: begin
                case (f_imm[1:0])
                  2'b00: begin
                    // reset the LFSR
                    crc <= crc_ctrl[6] ? crc_mask : 32'd0;
                    pc  <= cond_true_r ? f_target : (pc + 8'd1);
                    state <= S_FETCH;
                  end
                  2'b01: begin
                    // append: shift the LFSR out through the codec and
                    // stuffer over width bit periods (MSB-first, or LSB-first
                    // in reflected mode via crc_top/crc_shift)
                    crc_app <= 1'b1;
                    imm_active <= 1'b0;
                    if (cd_chain) begin
                      chain_instr <= next_instr;
                      chain_valid <= chain_ok(next_instr);
                      pf_latch    <= 1'b1;
                    end else begin
                      chain_valid <= 1'b0;
                    end
                    tx_drive_bit(crc_top);
                    if (consumed_data)
                      crc <= crc_base_m;
                    bit_cnt_next = consumed_data ? (crc_w - 6'd1)
                                                 : crc_w;
                    bit_cnt <= bit_cnt_next;
                    if (bit_cnt_next == 6'd0) begin
                      crc_app <= 1'b0;
                      pc    <= cond_true_r ? f_target : (pc + 8'd1);
                      state <= S_FETCH;
                    end else begin
                      bit_dly    <= bit_period;
                      mid_active <= (cd_codec == 2'd2);
                      mid_dly    <= half_per;
                      state      <= S_SHIFT;
                    end
                  end
                  2'b10: begin
                    // verify: compare the LFSR against the residue
                    if ((crc & crc_mask) == (crc_resid & crc_mask))
                      crc_ok_q <= 1'b1;
                    else begin
                      crc_ok_q      <= 1'b0;
                      sticky_crcerr <= 1'b1;
                    end
                    pc    <= cond_true_r ? f_target : (pc + 8'd1);
                    state <= S_FETCH;
                  end
                  default: begin
                    // pause/resume feed
                    crc_ctrl[7] <= ~crc_ctrl[7];
                    pc    <= cond_true_r ? f_target : (pc + 8'd1);
                    state <= S_FETCH;
                  end
                endcase
              end

              OP_POP_TX: begin
                if (tx_count_q != 5'd0) begin
                  if (cd_msb) osr <= {tx_mem[tx_rd_ptr], 24'd0};
                  else        osr <= {24'd0, tx_mem[tx_rd_ptr]};
                  pop_tx_now  = 1'b1;
                  pc          <= cond_true_r ? f_target : (pc + 8'd1);
                  state       <= S_FETCH;
                end else if (f_imm != 8'd0) begin
                  pc    <= f_target;
                  state <= S_FETCH;
                end else begin
                  state <= S_POP_WAIT;
                end
              end

              OP_PUSH_RX: begin
                // both funnel conventions assemble bytes inside isr;
                // IMM[1:0] selects the lane (default 0 — the 2a/2b
                // programs and the crossbar use lane 0). MSB-mode
                // multi-byte single-shift receives use lanes 3..1.
                push_rx_now = 1'b1;
                case (f_imm[1:0])
                  2'd0: push_rx_byte = isr[7:0];
                  2'd1: push_rx_byte = isr[15:8];
                  2'd2: push_rx_byte = isr[23:16];
                  2'd3: push_rx_byte = isr[31:24];
                endcase
                if (rx_count_q == FIFO_DEPTH[4:0])
                  sticky_rxovr <= 1'b1;
                pc    <= cond_true_r ? f_target : (pc + 8'd1);
                state <= S_FETCH;
              end

              OP_MATCH: begin
                // Masked 8-bit compare against the pattern in CFG_MATCH.
                // imm[0] selects the source: 0 = ISR (received), 1 = OSR
                // (transmitted); imm[2:1] selects byte lane 0..3.  A 1 in
                // match_mask means "this bit must agree"; 0 is a don't-care,
                // so one register covers whole-byte matches and field
                // matches (e.g. an address byte with a wildcard low nibble).
                //
                // The comparison IS the branch condition, as with BR_BIT:
                // match -> TARGET, no match -> PC+1.  "Branch when NOT equal"
                // is the same instruction with the two targets swapped.
                if ((match_byte & match_mask)
                    == (match_pat & match_mask))
                  pc <= f_target;
                else
                  pc <= pc + 8'd1;
                state <= S_FETCH;
              end

              OP_LOAD_CNT: begin
                loop_cnt <= f_imm;
                pc    <= cond_true_r ? f_target : (pc + 8'd1);
                state <= S_FETCH;
              end

              OP_DEC_JNZ: begin
                loop_cnt <= loop_cnt - 8'd1;
                pc       <= (loop_cnt != 8'd1) ? f_target : (pc + 8'd1);
                state    <= S_FETCH;
              end

              OP_BR_BIT: begin
                if (f_imm[5] ? (isr[f_imm[4:0]] == f_imm[6])
                            : (osr[f_imm[4:0]] == f_imm[6]))
                  pc <= f_target;
                else
                  pc <= pc + 8'd1;
                state <= S_FETCH;
              end

              OP_FLAG_SYNC: begin
                case (f_imm[4:3])
                  2'b00: begin flags[f_imm[2:0]] <= 1'b1;
                               pc <= cond_true_r ? f_target : (pc + 8'd1);
                               state <= S_FETCH; end
                  2'b01: begin flags[f_imm[2:0]] <= 1'b0;
                               pc <= cond_true_r ? f_target : (pc + 8'd1);
                               state <= S_FETCH; end
                  default: state <= S_WAIT_FLAG;
                endcase
              end

              OP_HALT_IRQ: begin
                if (f_imm == 8'd1) begin
                  running_q     <= 1'b0;
                  running       <= 1'b0;
                  state         <= S_HALTED;
                  release_pins;
                end else begin
                  irq_pulse_now = 1'b1;
                  pc    <= f_target;
                  state <= S_FETCH;
                end
              end

              default: begin
                sticky_config <= 1'b1;
                running_q     <= 1'b0;
                running       <= 1'b0;
                state         <= S_HALTED;
                release_pins;
              end
            endcase
          end

          S_WAIT_DLY: begin
            if (dly_cnt != 16'd0)
              dly_cnt <= dly_cnt - 16'd1;
            if (dly_cnt == 16'd1) begin
              pc    <= (f_cond == C_TIMER_EXPIRED) ? f_target
                      : (cond_true_r ? f_target : (pc + 8'd1));
              state <= S_FETCH;
            end
          end

          S_WAIT_COND: begin
            if (cond_true_r) begin
              pc    <= pc + 8'd1;
              state <= S_FETCH;
            end else if (wd_active) begin
              if (wd_cnt != 16'd0)
                wd_cnt <= wd_cnt - 16'd1;
              if (wd_cnt == 16'd1) begin
                if (f_target == pc) begin
                  sticky_timeout <= 1'b1;
                  running_q     <= 1'b0;
                  running       <= 1'b0;
                  state         <= S_HALTED;
                  release_pins;
                end else begin
                  pc    <= f_target;
                  state <= S_FETCH;
                end
              end
            end
          end

          S_WAIT_FLAG: begin
            if (flags[f_imm[2:0]] == (f_imm[4:3] == 2'b10)) begin
              pc    <= cond_true_r ? f_target : (pc + 8'd1);
              state <= S_FETCH;
            end
          end

          S_SHIFT: begin
            if (cd_autock) begin
              // -------- auto-clock mode (NRZ; SPI / I2C): 2a semantics
              if (bit_dly != 16'd0)
                bit_dly <= bit_dly - 16'd1;
              if (bit_dly == 16'd1) begin
                if (!second_half) begin
                  drv_clk_lvl <= 1'b0;
                  if (bit_cnt == 6'd0) begin
                    pc    <= cond_true_r ? f_target : (pc + 8'd1);
                    state <= S_FETCH;
                  end else begin
                    if (sh_tx && (tx_cnt != 6'd0)) begin
                      if (cd_msb) begin
                        drv_data_lvl <= osr[31];
                        osr          <= {osr[30:0], 1'b0};
                      end else begin
                        drv_data_lvl <= osr[0];
                        osr          <= {1'b0, osr[31:1]};
                      end
                      drv_data_oe <= 1'b1;
                      tx_cnt      <= tx_cnt - 6'd1;
                    end
                    second_half <= 1'b1;
                    bit_dly     <= half_per;
                  end
                end else begin
                  drv_clk_lvl <= 1'b1;
                  if (cd_stretch && sh_rx) begin
                    state <= S_STRETCH;
                  end else begin
                    if (sh_rx)
                      rx_funnel(din_lvl);
                    bit_cnt     <= bit_cnt - 6'd1;
                    second_half <= 1'b0;
                    bit_dly     <= half_per;
                  end
                end
              end
            end else begin
              // -------- W1-style path with codec / stuffer / DPLL
              if (cd_dpll && sh_rx && (din_rise || din_fall))
                bit_dly <= half_per;   // re-anchor: sample = edge + half

              if (mid_active) begin
                if (mid_dly != 16'd0)
                  mid_dly <= mid_dly - 16'd1;
                if (mid_dly == 16'd1) begin
                  // Manchester second half (no sample in Manchester TX)
                  drv_data_lvl <= man_bit;
                  drv_data_oe  <= 1'b1;
                  if (cd_pair) begin
                    drv_clk_lvl <= ~man_bit;
                    drv_clk_oe  <= 1'b1;
                  end
                  mid_dly      <= half_per;
                end
              end

              if (bit_dly != 16'd0)
                bit_dly <= bit_dly - 16'd1;
              if (bit_dly == 16'd1) begin
                if (bit_cnt != 6'd0) begin
                  // data tick (or an owed stuff bit): the caller sources
                  // and owns the advance; the task owns pend/codec/feed
                  if (sh_tx) begin
                    if (crc_app) begin
                      tx_drive_bit(crc_top);
                      if (consumed_data)
                        crc <= crc_base_m;
                    end else if (imm_active) begin
                      tx_drive_bit(cd_msb ? imm_sh[7] : imm_sh[0]);
                      if (consumed_data) begin
                        if (cd_msb) imm_sh <= {imm_sh[6:0], 1'b0};
                        else        imm_sh <= {1'b0, imm_sh[7:1]};
                      end
                    end else begin
                      tx_drive_bit(cd_msb ? osr[31] : osr[0]);
                      if (consumed_data) begin
                        if (cd_msb) osr <= {osr[30:0], 1'b0};
                        else        osr <= {1'b0, osr[31:1]};
                      end
                    end
                  end
                  if (sh_rx)
                    rx_sample_bit();
                  // single-site decrement: only consumed DATA bits count
                  if (consumed_data)
                    bit_cnt <= bit_cnt - 6'd1;
                  bit_dly <= bit_period;
                end else if (tx_stuff_pend && sh_tx) begin
                  // trailing stuff bit owed by the stream: drain it
                  // before completing
                  tx_drive_bit(1'b0);
                  bit_dly <= bit_period;
                end else if (cd_chain && chain_valid) begin
                  // -------- packet chain: the successor's first bit is
                  // driven/sampled AT this completion tick, so the bit
                  // grid never stretches across an instruction boundary
                  ci_op  = chain_instr[31:28];
                  ci_imm = chain_instr[14:7];
                  ci_cnt = (ci_imm == 8'd0) ? 6'd32 : ci_imm[5:0];

                  if (ci_op == OP_SHIFT_IMM) begin
                    imm_sh     <= ci_imm;
                    imm_active <= 1'b1;
                    crc_app    <= 1'b0;
                    tx_drive_bit(cd_msb ? ci_imm[7] : ci_imm[0]);
                    if (consumed_data) begin
                      if (cd_msb) imm_sh <= {ci_imm[6:0], 1'b0};
                      else        imm_sh <= {1'b0, ci_imm[7:1]};
                      bit_cnt <= 6'd7;
                    end else begin
                      bit_cnt <= 6'd8;
                    end
                  end else if (ci_op == OP_CRC_OP) begin
                    imm_active <= 1'b0;
                    crc_app    <= 1'b1;
                    tx_drive_bit(crc_top);
                    if (consumed_data) begin
                      crc <= crc_base_m;
                      bit_cnt <= crc_w - 6'd1;
                    end else begin
                      bit_cnt <= crc_w;
                    end
                  end else if (ci_op == OP_SHIFT_IN) begin
                    imm_active <= 1'b0;
                    crc_app    <= 1'b0;
                    rx_sample_bit();
                    bit_cnt <= consumed_data ? (ci_cnt - 6'd1) : ci_cnt;
                  end else begin
                    imm_active <= 1'b0;
                    crc_app    <= 1'b0;
                    tx_drive_bit(cd_msb ? osr[31] : osr[0]);
                    if (consumed_data) begin
                      if (cd_msb) osr <= {osr[30:0], 1'b0};
                      else        osr <= {1'b0, osr[31:1]};
                    end
                    if (ci_op == OP_SHIFT_IO)
                      rx_sample_bit();
                    bit_cnt <= consumed_data ? (ci_cnt - 6'd1) : ci_cnt;
                  end

                  mid_active <= (cd_codec == 2'd2) && (ci_op != OP_SHIFT_IN);
                  mid_dly    <= half_per;
                  bit_dly    <= bit_period;
                  state      <= S_SHIFT;
                  instr      <= chain_instr;
                  pc         <= pc + 8'd1;
                  chain_instr <= next2_instr;
                  chain_valid <= cd_chain && chain_ok(next2_instr);
                  pf_issue   <= 1'b1;               // refresh prog[pc+3]
                  pf_addr    <= pc + 8'd3;
                end else begin
                  crc_app    <= 1'b0;
                  imm_active <= 1'b0;
                  pc    <= cond_true_r ? f_target : (pc + 8'd1);
                  state <= S_FETCH;
                end
              end

              // DPLL re-anchor LAST so it wins over the reload: the next
              // sample lands half a bit after the observed edge
              if (cd_dpll && sh_rx && (din_rise || din_fall))
                bit_dly <= half_per;
            end
          end

          S_STRETCH: begin
            if (cin_lvl) begin
              if (sh_rx) rx_funnel(din_lvl);
              bit_cnt     <= bit_cnt - 6'd1;
              second_half <= 1'b0;
              bit_dly     <= half_per;
              state       <= S_SHIFT;
            end
          end

          S_POP_WAIT: begin
            if (tx_count_q != 5'd0) begin
              if (cd_msb) osr <= {tx_mem[tx_rd_ptr], 24'd0};
              else        osr <= {24'd0, tx_mem[tx_rd_ptr]};
              pop_tx_now = 1'b1;
              pc         <= pc + 8'd1;
              state      <= S_FETCH;
            end
          end

          default: ;   // S_HALTED
        endcase

        irq <= irq_pulse_now;
      end else begin
        irq <= 1'b0;
      end

      // ---------------- FIFO pointer/count updates (single site)
      if (fifo_clear) begin
        tx_rd_ptr <= {PTRW{1'b0}}; tx_wr_ptr <= {PTRW{1'b0}};
        tx_count_q <= 5'd0;
        rx_rd_ptr <= {PTRW{1'b0}}; rx_wr_ptr <= {PTRW{1'b0}};
        rx_count_q <= 5'd0;
      end else begin
        if (pop_tx_now) begin
          tx_rd_ptr <= tx_rd_ptr + 1'b1;
        end
        tx_count_q <= tx_count_q
                      + ((tx_push && !tx_full) ? 5'd1 : 5'd0)
                      - ((pop_tx_now)          ? 5'd1 : 5'd0);

        if (push_rx_now) begin
          if (rx_count_q != FIFO_DEPTH[4:0]) begin
            rx_mem[rx_wr_ptr] <= push_rx_byte;
            rx_wr_ptr         <= rx_wr_ptr + 1'b1;
          end
        end
        rx_count_q <= rx_count_q
                      + ((push_rx_now && rx_count_q != FIFO_DEPTH[4:0]) ? 5'd1 : 5'd0)
                      - ((rx_pop   && rx_count_q != 5'd0)               ? 5'd1 : 5'd0);
      end
    end
  end

`ifdef FORMAL
  wire [PTRW-1:0] dbg_tx_diff_w = tx_wr_ptr - tx_rd_ptr;
  wire [PTRW-1:0] dbg_rx_diff_w = rx_wr_ptr - rx_rd_ptr;
  assign dbg_tx_diff    = {{(5-PTRW){1'b0}}, dbg_tx_diff_w};
  assign dbg_rx_diff    = {{(5-PTRW){1'b0}}, dbg_rx_diff_w};
  assign dbg_crc_ctrl   = crc_ctrl;
  assign dbg_crc_w      = crc_w;
  assign dbg_crc_poly   = crc_poly;
  assign dbg_crc_mask   = crc_mask;
  assign dbg_crc_poly_m = crc_poly_m;
  assign dbg_crc_base_m = crc_base_m;
  assign dbg_crc_fb0    = crc_fb0;
  assign dbg_crc_fb1    = crc_fb1;
  assign dbg_stuff_thr  = stuff_thr;
`endif

endmodule

`default_nettype wire
