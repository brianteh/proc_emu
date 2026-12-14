; i2s_tx.asm — I2S (inter-IC sound) stereo transmitter, 16-bit data, 32-bit
; slots, MSB first. Engine 0. BIT_PERIOD = 32 cycles, so BCLK = f_clk / 32
; (1.875 MHz at the 60 MHz target, 3.125 MHz on the 100 MHz sim bench).
;
; THREE wires from ONE slice, and the frame never stops:
;   DATA (vpin 8)  SD   — MSB first, changes on the BCLK falling edge
;   CLK  (vpin 9)  BCLK — the auto-clock bit cells, one BIT_PERIOD each
;   AUX  (vpin 10) WS   — WS low = left channel, WS high = right channel
;
; A channel window is the I2S standard's 32-slot slot set with the standard's
; ONE-BIT DELAY: WS moves, one whole BIT_PERIOD passes with the data line
; unchanged, and only then is the MSB launched. The engine cannot express
; that delay as a clocked cell of the shift (DATA's launch phase is pinned to
; the shift's issue tick), so the delay cell is the *pause* of a timed
; NOP_DLY: its side-set moves WS at the issue tick and the shift issues
; exactly one BIT_PERIOD later (NOP_DLY IMM=31 occupies IMM+1 = 32 cycles
; issue-to-issue, src/pe_engine.v S_WAIT_DLY). The MSB is therefore driven
; 32 cycles after the WS transition (measured) and sampled by the peer 16
; cycles after that — the standard's 1.5 BIT_PERIOD, i.e. one full BCLK
; period of delay plus HALF, with a rising edge sampled in the middle.
;
; MEASURED channel window, at BIT_PERIOD = 32 (docs/I2S.md has the arithmetic):
;   1065 cycles = 32 cells x 32 cycles (32 BCLK rising edges, no gap inside a
;   window) + 41 cycles that carry no BCLK: the 32-cycle WS delay cell plus 9
;   cycles of issue/fetch pipeline around the POP_TX and the loop-back
;   NOP_DLY. WS low and WS high are BOTH 1065 cycles, so the LRCLK duty is
;   exactly 50 %, and the gap between the last BCLK rising edge of one channel
;   and the first of the next is 73 cycles (one BIT_PERIOD + those 41 cycles).
;   BCLK is a uniform 32-cycle clock *inside* a channel and paused at every
;   WS edge; the FRAME STREAM is continuous (WS toggles forever), BCLK is not.
;   fs = f_clk / 2130 = 28.17 kHz at 60 MHz (see docs/I2S.md).
;   The 41 is in CYCLES, not bit periods: the delay cell is `NOP_DLY IMM=31`,
;   which waits IMM+1 cycles, so it equals one bit period only while
;   BIT_PERIOD is 32. Retuning BIT_PERIOD means retuning IMM to
;   BIT_PERIOD-1 as well (measured: with BP=16 and IMM still 31 the delay is
;   two bit periods and a real I2S peer reads every word one bit late).
;   Side-set is applied at S_EXEC only (src/pe_engine.v apply_sideset) and
;   ac_chain_handover never calls it, so WS cannot move at a chained
;   hand-over, and a non-chained instruction costs 3 fetch cycles — that is
;   where the 41 non-BCLK cycles come from, and no instruction layout removes
;   them on this engine.
;
; Frame structure (two channels, 4 TX FIFO bytes per frame — 2 per sample,
; left high/low then right high/low, MSB first):
;   WS low  -> POP_TX L-hi, NOP_DLY 31 [AUX=LOW], SHIFT_OUT 8, SHIFT_OUT 8
;              (chained; the successor takes its byte from the FIFO at the
;              hand-over tick), SHIFT_IN 16 (pad)
;   WS high -> POP_TX R-hi, NOP_DLY 31 [AUX=HIGH], SHIFT_OUT 8, SHIFT_OUT 8,
;              SHIFT_IN 16 (pad)
; Cells 0..15 of each window carry the 16 data bits; cells 16..31 are padding.
; SHIFT_IN drives nothing, so the pad cells repeat the last driven level
; (the LSB of the word) — inside the I2S slot's "don't care" region, which a
; 16-bit peer ignores. Driving zeros there would cost two more instruction
; words per channel (`SHIFT_IMM 0` does not chain at 16 bits) and buys nothing.
;
; TX STARVATION IS NOT A STALL. `POP_TX T, 1, NEVER` reads both fields: with a
; byte available COND=NEVER keeps the PC sequential (byte -> OSR); when the
; FIFO is empty IMM!=0 jumps to the channel's SILENCE block, which is the
; same delay cell plus `SHIFT_IMM 0` x2 plus the same SHIFT_IN pad. The
; silence block is instruction-for-instruction the same length as the data
; block, so a starved channel is exactly 1065 cycles too and WS keeps its
; 50 % duty while 16 zero bits go out — a real I2S transmitter must never
; stop the clock, and this one does not. (The alternative, `POP_TX ..., 0`,
; parks in S_POP_WAIT: measured, WS then froze mid-frame and the clock died.)
; A host feeds 4 bytes per 2130-cycle frame; the FIFO is 8 deep at the chip
; top (src/pe_top.v:62), so two frames of lead is the maximum — read
; BASE+0xB and push only what fits, because a push into a full FIFO is
; DROPPED SILENTLY.
;
; .chain 1 (CODEC_CFG[9]) is what keeps the two data bytes of one channel on
; one clock grid: the successor SHIFT_OUT takes its byte from the TX FIFO at
; the hand-over tick, with no dead cycles between the bytes.
; Push-pull pins: no .pin_class.

.eng 0
.bit_period 32
.codec 0x50              ; [4]=MSB-first, [7:6]=01 auto-clock; CPOL=0 CPHA=0,
                         ; so data changes on the falling edge and the peer
                         ; samples the rising one (the I2S edge relation)
.chain 1                 ; CODEC_CFG[9]: one clock grid per channel

.map DATA 8              ; SD
.map CLK  9              ; BCLK
.map AUX  10             ; WS (LRCLK)
.map DIN  31
.map CIN  31
.map AIN  31

FRAME:  POP_TX    SIL_L, 1, NEVER                 ; left channel, high byte
        NOP_DLY   ., 31, ALWAYS, [AUX=LOW]        ; WS falls; 32-cycle delay cell
        SHIFT_OUT ., 8                            ; cells 0..7:  MSB..bit 8
        SHIFT_OUT ., 8                            ; cells 8..15: bit 7..LSB (FIFO pop)
        SHIFT_IN  ., 16                           ; cells 16..31: pad, drives nothing
        NOP_DLY   ., 0, ALWAYS                    ; matches the loop-back's cost,
                                                  ; so both halves are 1065 cycles
R_POP:  POP_TX    SIL_R, 1, NEVER                 ; right channel, high byte. The
                                                  ; silence path re-enters here, so
                                                  ; a frame whose left channel was
                                                  ; silent still checks the FIFO
                                                  ; for the right one.
        NOP_DLY   ., 31, ALWAYS, [AUX=HIGH]       ; WS rises; 32-cycle delay cell
        SHIFT_OUT ., 8                            ; cells 0..7
        SHIFT_OUT ., 8                            ; cells 8..15
        SHIFT_IN  ., 16                           ; cells 16..31
        NOP_DLY   FRAME, 0, ALWAYS                ; next frame

; SIL_L / SIL_R — the same window with 16 zero bits instead of a FIFO sample.
; Entered from the POP_TX that found the FIFO empty. The two `SHIFT_IMM 0`
; chain exactly like the two `SHIFT_OUT`s they replace (same 8-bit cell set,
; same hand-over tick), so the window keeps its length and its clock.
SIL_L:  NOP_DLY   ., 31, ALWAYS, [AUX=LOW]
        SHIFT_IMM 0x00
        SHIFT_IMM 0x00
        SHIFT_IN  ., 16
        NOP_DLY   R_POP, 0, ALWAYS                ; re-check the FIFO for the right channel
SIL_R:  NOP_DLY   ., 31, ALWAYS, [AUX=HIGH]
        SHIFT_IMM 0x00
        SHIFT_IMM 0x00
        SHIFT_IN  ., 16
        NOP_DLY   FRAME, 0, ALWAYS
