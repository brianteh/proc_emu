; ir_nec_tx.asm — NEC infrared frame transmitter, envelope only (no carrier)
; Engine 0. docs/IR_NEC.md has the cycle arithmetic; this header is the map.
;
; ENVELOPE MODEL: the 38 kHz carrier belongs to the transceiver (an IR LED
; driver or a demodulator module), not to this chip — it has no analog pads.
; This program drives the *demodulated envelope*: idle HIGH, mark (carrier
; burst) LOW, which is the output polarity of a TSOP-style demodulator.
; See docs/IR_NEC.md §1.
;
; Frame (one per four bytes queued in the TX FIFO):
;   leader   9 ms mark + 4.5 ms space
;   32 slots mark 562 us + space 562 us (bit 0) or 1687 us (bit 1)
;   tail     final 562 us mark, then envelope idle
; Byte order address, ~address, command, ~command, each LSB first, so OSR[0]
; is the first slot of a byte. The payload comes from the host; nothing in
; this file is a NEC constant except the protocol's own durations.
;
; TIMING MODEL (docs/IR_NEC.md §2). Three engine facts decide the encoding:
;
;   1. A timed NOP_DLY of IMM is D = (IMM*BIT_PERIOD)>>1 cycles issue to
;      issue, and that product is 16 bits: IMM*BIT_PERIOD <= 65535. So one
;      timed delay tops out at 32767 cycles = 546.1 us, which is LESS than
;      NEC's 562 us mark. A mark cannot be one NOP_DLY at any BIT_PERIOD.
;   2. SHIFT_IN holds its level for CNT*BIT_PERIOD + 3 cycles and CNT is a
;      bit count, not a delay: no 16-bit product, so BIT_PERIOD can be used
;      at full width. A shift also does not drive DATA, so a side-set level
;      persists for its whole duration. That is the long-delay primitive.
;   3. Every taken branch and every non-delaying instruction costs 3 cycles
;      issue to issue (S_FETCH, S_FETCH2, S_EXEC).
;
; So BIT_PERIOD is HALF the NEC cell (16860 cycles = 281 us at 60 MHz) and
; one cell is CNT=2. That keeps every segment a small bit count:
;
;   segment          construction                         cycles     vs NEC
;   leader mark      SHIFT_IN 32 (16 cells) + 256 + 221    540000      0
;   leader space     SHIFT_IN 16 ( 8 cells) + 237          270000      0
;   slot mark        SHIFT_IN  2 ( 1 cell) + BR_BIT         33726   +0.02%
;   slot space 0     SHIFT_IN  2 ( 1 cell)                   33723   +0.01%
;   slot space 1     SHIFT_IN  6 ( 3 cells)                 101163   -0.06%
;   closing mark     SHIFT_IN  2 ( 1 cell)                   33723   +0.01%
; The 3 cycles every mark spends on its BR_BIT are real: that instruction is
; issued inside the mark and dispatches the long space. A byte end adds the
; DEC_JNZ (+3) and, while bytes remain, the POP_TX and the jump into BYTE
; (+6) to the last space of that byte.
;
; Word count: 46 of 64.

.eng 0
.bit_period 16860       ; half a NEC cell (281 us at 60 MHz): 16860 cycles
.map DATA 8             ; envelope out on vpin 8 (uio[3], push-pull)
.map CLK  31
.map AUX  31
.map DIN  31
.map CIN  31
.map AIN  31

START:  SET_PINS  ., 0x03                       ; DATA high + driven: idle
FRAME:  POP_TX    ., 0                          ; stalls until the host queues
        LOAD_CNT  ., 4                          ; four bytes this frame
        SHIFT_IN  ., 32, ALWAYS, [DATA=LOW]     ; leader mark: 16 cells
        NOP_DLY   ., 255, ALWAYS                ; +256 cycles …
        NOP_DLY   ., 220, ALWAYS                ; … +221 = 540 000 = 9 ms
        SHIFT_IN  ., 16, ALWAYS, [DATA=HIGH]    ; leader space: 8 cells
        NOP_DLY   ., 236, ALWAYS                ; +237 = 270 000 = 4.5 ms
BYTE:   SHIFT_IN  ., 2, ALWAYS, [DATA=LOW]      ; slot k mark: 1 cell
        BR_BIT    LONG0, 0x40                   ; OSR[0] == 1 -> long space
        SHIFT_IN  BIT1, 2, ALWAYS, [DATA=HIGH]  ; slot k space: 1 cell
LONG0:  SHIFT_IN  BIT1, 6, ALWAYS, [DATA=HIGH]  ; slot k space: 3 cells
BIT1:   SHIFT_IN  ., 2, ALWAYS, [DATA=LOW]
        BR_BIT    LONG1, 0x41
        SHIFT_IN  BIT2, 2, ALWAYS, [DATA=HIGH]
LONG1:  SHIFT_IN  BIT2, 6, ALWAYS, [DATA=HIGH]
BIT2:   SHIFT_IN  ., 2, ALWAYS, [DATA=LOW]
        BR_BIT    LONG2, 0x42
        SHIFT_IN  BIT3, 2, ALWAYS, [DATA=HIGH]
LONG2:  SHIFT_IN  BIT3, 6, ALWAYS, [DATA=HIGH]
BIT3:   SHIFT_IN  ., 2, ALWAYS, [DATA=LOW]
        BR_BIT    LONG3, 0x43
        SHIFT_IN  BIT4, 2, ALWAYS, [DATA=HIGH]
LONG3:  SHIFT_IN  BIT4, 6, ALWAYS, [DATA=HIGH]
BIT4:   SHIFT_IN  ., 2, ALWAYS, [DATA=LOW]
        BR_BIT    LONG4, 0x44
        SHIFT_IN  BIT5, 2, ALWAYS, [DATA=HIGH]
LONG4:  SHIFT_IN  BIT5, 6, ALWAYS, [DATA=HIGH]
BIT5:   SHIFT_IN  ., 2, ALWAYS, [DATA=LOW]
        BR_BIT    LONG5, 0x45
        SHIFT_IN  BIT6, 2, ALWAYS, [DATA=HIGH]
LONG5:  SHIFT_IN  BIT6, 6, ALWAYS, [DATA=HIGH]
BIT6:   SHIFT_IN  ., 2, ALWAYS, [DATA=LOW]
        BR_BIT    LONG6, 0x46
        SHIFT_IN  BIT7, 2, ALWAYS, [DATA=HIGH]
LONG6:  SHIFT_IN  BIT7, 6, ALWAYS, [DATA=HIGH]
BIT7:   SHIFT_IN  ., 2, ALWAYS, [DATA=LOW]
        BR_BIT    LONG7, 0x47
        SHIFT_IN  NXT, 2, ALWAYS, [DATA=HIGH]
LONG7:  SHIFT_IN  NXT, 6, ALWAYS, [DATA=HIGH]
NXT:    DEC_JNZ   POPN, 0, ALWAYS               ; four bytes sent?
        SHIFT_IN  ., 2, ALWAYS, [DATA=LOW]      ; closing mark: 1 cell
        SET_PINS  ., 0x03                       ; envelope back to idle
        NOP_DLY   FRAME, 0, ALWAYS              ; next frame, or stall
POPN:   POP_TX    ., 0                          ; next byte -> OSR
        NOP_DLY   BYTE, 0, ALWAYS
