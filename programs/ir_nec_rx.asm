; ir_nec_rx.asm — NEC infrared envelope receiver / frame decoder
; Engine 1. docs/IR_NEC.md §3-§7 derives every window below from the ISA.
;
; ENVELOPE MODEL: idle HIGH, mark LOW (the output polarity of a TSOP-style
; demodulator). The 38 kHz carrier is the transceiver's job; this program only
; reads the DIN pin. Every output slot stays released.
;
; WHAT IT MEASURES, not what it assumes. Each bit is timed edge to edge with
; the engine's own timer, and every window is a BOUNDED WAIT_COND: a window
; that runs out is a branch, never a hang. The classifier is the SPACE
; (a space is what an IR receiver's AGC preserves), and both the mark and the
; space are measured:
;
;   window, in units of D = (IMM*BIT_PERIOD)>>1 = one 140.5 us half-cell
;   (BIT_PERIOD = 16860 cycles = 2 units, so ONE WAIT_COND with IMM=3 is
;   3 units = 25290 cycles = 421.5 us; every bound below is a multiple of it):
;
;   segment         accepted window                 NEC nominal
;   leader mark     18..25 units = 7.59..10.54 ms    9.0 ms
;   leader space     8..13 units = 3.37.. 5.48 ms    4.5 ms
;   data mark       1..2 units    = 421.5..843 us    562 us
;   space "0"       1..2 units                       562 us
;   space "1"       2..5 units    = 843..2107.5 us   1687 us
;
; A "1" is decided where a real receiver decides it, at the space length: the
; space outlasts the 843 us threshold that a "0" space never reaches. The bit
; value is then recorded by sampling the LINE LEVEL at the moment the decision
; is made — SHIFT_IN 1 samples at its issue tick and, for CNT=1, completes
; without entering the shift state, so it costs 3 cycles and feeds the
; engine's CRC a decoded bit (`crc_ctrl[7]`, the feed enable — not a
; `CODEC_CFG` bit; the built image loads `crc_ctrl = 144 = 0x90`, so bit 7 is
; set and the feed is on).
;
; EDGES vs LEVELS: the space/mark boundaries are detected at the LEVEL
; (DATA_IN_0 / DATA_IN_1), not at the one-cycle edge strobe, so a boundary
; that falls inside a window's 3-cycle re-arm gap cannot be lost: the next
; window's level test is already true and fires on its first cycle, which
; costs at most a few cycles of measurement error. The idle wait for a frame
; is the only edge (DATA_FALL) wait, and it is bounded too.
;
; COMPLEMENTS: this ISA has no ALU, so ~address and ~command are not compared
; against the address and command bytes. Instead the whole 32-bit frame is fed
; through the engine's CRC as it is sampled, and the frame is accepted only
; when the residue is 0xEB3F — the residue of address 0x34 / command 0x1D in
; wire (LSB-first) order. A corrupted complement fails it. The verdict is
; taken after every byte push, so the frame's end needs no byte counter: the
; LFSR only matches at the 32nd bit. docs/IR_NEC.md §6 states the cost of
; that: the accepted payload is this program's residue, not any payload.
;
; Word count: 48 of 64.

.eng 1
.bit_period 16860       ; 2 units: one timed-wait unit is 8430 cycles = 140.5 us
.crc_poly  0x1021       ; CRC-16-CCITT, x^16 implied
.crc_ctrl  0x0090       ; [7]=feed every SHIFT_IN sample, [5:0]=16 wide, init 0
.crc_resid 0xEB3F       ; residue of 0x34, 0xCB, 0x1D, 0xE2 in wire order
.map DATA 31            ; never driven: the envelope is an input to this engine
.map CLK  31
.map AUX  31
.map DIN  3             ; envelope in on vpin 3 (ui_in[6])
.map CIN  31
.map AIN  31

START:  SET_PINS ., 0x00                        ; release every slot: pure input
; --------------------------------------------- find a mark (bounded idle wait)
SYNC:   WAIT_COND REARM, 3, DATA_FALL           ; an edge, so the leader is
        NOP_DLY   LMARK, 0, ALWAYS              ;   measured from its first cycle
REARM:  NOP_DLY   SYNC, 0, ALWAYS               ; 421.5 us of idle: re-arm
; ----------------------------------------------- leader mark: 7.59..10.54 ms
LMARK:  LOAD_CNT  ., 18                         ; 18 x 421.5 us = 7.588 ms
LMA:    WAIT_COND LMA2, 3, DATA_IN_1            ; line HIGH inside this window
        NOP_DLY   SYNC, 0, ALWAYS               ;   -> mark shorter than a leader
LMA2:   DEC_JNZ   LMA, 0, ALWAYS
        LOAD_CNT  ., 7                          ; + 7 x 421.5 = 10.54 ms
LMB:    WAIT_COND LMB2, 3, DATA_IN_1
        NOP_DLY   LSP, 0, ALWAYS                ; mark ended inside the window
LMB2:   DEC_JNZ   LMB, 0, ALWAYS
        NOP_DLY   SYNC, 0, ALWAYS               ; still LOW: longer than 10.54 ms
; ------------------------------------------------ leader space: 3.37..5.48 ms
LSP:    LOAD_CNT  ., 8                          ; 8 x 421.5 us = 3.373 ms
LSC:    WAIT_COND LSC2, 3, DATA_IN_0
        NOP_DLY   SYNC, 0, ALWAYS               ; space shorter than a leader's
LSC2:   DEC_JNZ   LSC, 0, ALWAYS
        LOAD_CNT  ., 5                          ; + 5 x 421.5 = 5.48 ms
LSD:    WAIT_COND LSD2, 3, DATA_IN_0
        NOP_DLY   FIRST, 0, ALWAYS              ; the first slot's mark starts here
LSD2:   DEC_JNZ   LSD, 0, ALWAYS
        NOP_DLY   SYNC, 0, ALWAYS               ; space longer than 5.48 ms
; --------------------------------------------------- 32 slots, eight per byte
FIRST:  CRC_OP    ., 0                          ; the LFSR covers the 32 data bits only
        NOP_DLY   BYTELP, 0, ALWAYS
BYTELP: LOAD_CNT  ., 8
        NOP_DLY   BITW, 0, ALWAYS
; slot k starts here, on the mark's falling edge: the line is LOW
BITW:   WAIT_COND MW2, 3, DATA_IN_1             ; still LOW: a mark is at least a mark
        NOP_DLY   BAD, 0, ALWAYS                ; HIGH inside 421.5 us: not a slot mark
MW2:    WAIT_COND BAD, 3, DATA_IN_1             ; LOW past 843 us: mark too long
        WAIT_COND SW2, 3, DATA_IN_0             ; the space starts; bound window 1
        NOP_DLY   BAD, 0, ALWAYS                ; LOW inside 421.5 us: space too short
SW2:    WAIT_COND ONE, 3, DATA_IN_0             ; HIGH at 843 us: the space is a "1"
        SHIFT_IN  ., 1                          ; "0": the next mark began, line LOW
        NOP_DLY   DONE, 0, ALWAYS
ONE:    SHIFT_IN  ., 1                          ; "1": still in the space, line HIGH
        WAIT_COND A2, 3, DATA_IN_0              ; consume the rest of the long space
        NOP_DLY   DONE, 0, ALWAYS
A2:     WAIT_COND A3, 3, DATA_IN_0
        NOP_DLY   DONE, 0, ALWAYS
A3:     WAIT_COND END, 3, DATA_IN_0             ; HIGH past 2107.5 us (5 units): the line is idle, not a space
        NOP_DLY   DONE, 0, ALWAYS
; ------------------------------------------------------------- one byte done
DONE:   DEC_JNZ   BITW, 0, ALWAYS               ; eight slots per byte
        PUSH_RX   ., 0                          ; isr[7:0] = address/~a/command/~c
        CRC_OP    ND, 2                         ; residue of the 32 bits so far
        NOP_DLY   SYNC, 0, ALWAYS               ; 0xEB3F: a complete, valid frame
ND:     NOP_DLY   BYTELP, 0, ALWAYS             ; not yet: expect another byte
BAD:    NOP_DLY   SYNC, 0, ALWAYS               ; malformed mark/space: no frame
END:    HALT_IRQ  SYNC, 0                       ; the line went idle without a residue
