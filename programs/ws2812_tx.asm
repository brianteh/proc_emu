; ws2812_tx.asm — WS2812B / NeoPixel-1.0 frame transmitter
; Engine 0, one push-pull DATA line (vpin 8 = uio[3]). Bit-banged: no codec,
; no auto-clock, no SHIFT_OUT — the WS2812 line code is not NRZ.
;
; WHAT THE WIRE CARRIES
;   A frame is N pixels of 24 bits each in GRB order, MSB first per colour
;   byte: G7..G0 R7..R0 B7..B0. The host supplies the pixel bytes in that
;   order (G, R, B per pixel) one byte per TX-FIFO push; POP_TX's empty case
;   ends the frame, so the host decides how many pixels go out. A frame ends
;   with a LOW reset of >= 50 us, which is what makes the strip latch and
;   re-arm for the next frame.
;
; THE LINE CODE, AND WHY ONE WS2812 BIT IS THREE ENGINE BITS
;   WS2812B bit period 1.25 us +-600 ns at 800 kHz; T0H 0.4 +-0.15 us,
;   T1H 0.8 +-0.15 us, T0L/T1L similar. This program sets
;
;       .bit_period 24     = 400 ns at the 60 MHz target   ("one unit")
;
;   and spends THREE engine bit periods on one WS2812 bit (1.2 us, i.e. 4 %
;   fast of the 1.25 us nominal and inside the +-600 ns window):
;
;       '0' = 1 unit HIGH then 2 units LOW   (0.40 us / 0.80 us)
;       '1' = 2 units HIGH then 1 unit  LOW  (0.80 us / 0.40 us)
;
;   So every measured HIGH is 24 or 48 cycles and every measured LOW 48 or
;   24. The 0/1 HIGH pair is the datasheet's nominal T0H/T1H exactly (0.40 and
;   0.80 us); the LOW halves are 0.80 us against a nominal T0L of 0.85 us and
;   0.40 us against a nominal T1L of 0.45 us, i.e. 50 ns short on each and both
;   well inside the +-150 ns windows (0.70..1.00 and 0.30..0.60 us). The cell
;   is 1.2 us, 50 ns short of the 1.25 us nominal period - 1.2 us is the number
;   this design emits, and the only number quoted for it.
;   24 bits per pixel = 72 engine bits = 72 x 24 = 1728 cycles = 28.8 us.
;
; HOW THE THREE UNITS ARE TIMED (the file's only non-obvious arithmetic)
;   A NOP_DLY of IMM cycles is ISSUE-TO-ISSUE IMM+1 cycles (S_WAIT_DLY counts
;   dly_val-2 and the successor then spends its own S_FETCH / S_FETCH2, see
;   src/pe_engine.v). A non-delaying instruction (BR_BIT, POP_TX) is 3 cycles
;   issue to issue. So, with the falling edge owned by the LOW instruction
;   that ends each symbol:
;
;     rising edge   = HIGH NOP_DLY issue             (side-set applies there)
;     falling edge  = rise + (IMM_high + 1)          -> IMM_high = T_high - 1
;     next rising   = fall + (IMM_low + 1) + 3       (the next bit's BR_BIT
;                     is issued inside the LOW phase)
;
;   For a 72-cycle cell: IMM_high + IMM_low = 67. Measured, not assumed:
;
;       symbol  IMM_high  IMM_low   HIGH (cyc)  LOW (cyc)
;       0       23        44        24          48   (44 + 1 + 3)
;       1       47        20        48          24   (20 + 1 + 3)
;
;   The LAST bit of each byte targets BYTE (POP_TX) instead of the next bit's
;   BR_BIT, so it spends THREE more cycles inside its LOW phase (POP_TX is a
;   non-delaying instruction: 3 cycles issue to issue, where the interior
;   LOW already pays for the one BR_BIT that follows it). Its constants are
;   therefore IMM_high + IMM_low = 64 (41 / 17), which keeps every cell 72
;   cycles *including* the byte boundary. Without that 3-cycle correction the
;   two cells that straddle a byte boundary measure 75 rise-to-rise while the
;   interior ones measure 72 (measured on this program before the fix), which
;   is exactly what verif/top/test_ws2812.py fails on (it asserts the
;   rise-to-rise distance of every bit cell in the frame is exactly 72).
;
;   WHY NOT PACKET CHAINING (CODEC_CFG[9], `.chain 1`)
;   Chaining removes the dispatch between two consecutive shift-like
;   instructions, and the WS2812 cell is not made of shift-like instructions.
;   On the auto-clock path a chained SHIFT_OUT *is* re-armed from the TX FIFO
;   at the hand-over tick (ac_chain_handover, src/pe_engine.v:487-497), so a
;   POP_TX dispatch can be absorbed there; on the W1 path the hand-over drives
;   osr[31] (src/pe_engine.v:1344-1360) with the OSR already consumed. Either
;   way it still cannot build a cell: a hand-over drives ONE level for a whole
;   BIT_PERIOD and applies no side-set, and only shift-like instructions are
;   chain-admissible (chain_ok / chain_ok_ac, src/pe_engine.v:292-316), while
;   BR_BIT and POP_TX are not. A WS2812 cell needs a data-dependent 1-or-2-unit
;   HIGH with the falling edge *inside* the cell, so no chained formulation can
;   produce one. So `.chain` would be a directive with no effect here, and the
;   byte boundary is corrected with the constants instead. docs/WS2812.md
;   carries the same arithmetic, in cycles and in ns at 60 MHz.
;
;   Every wait here is a plain IMM-cycle NOP_DLY (COND=NEVER or ALWAYS), not
;   TIMER_EXPIRED: the half-bit unit (IMM*BIT_PERIOD/2 = IMM*12 cycles) cannot
;   express 21..47 cycles in steps of one, and one sub-bit is 24 cycles. The
;   costs are stated in cycles above, so what NOP_DLY's own dispatch adds is
;   accounted for rather than hidden in a tolerance.
;
; RESET
;   Two TIMER_EXPIRED delays of IMM=255, then the POP_TX that waits for the
;   next byte. The traced path from the last data bit's falling edge is
;
;       41 (17 when the last bit is a 1) + POP_TX 3 + SET_PINS 3
;       + 3061 + 3061 (the two waits, issue to issue)
;       + POP_TX 3 + BR_BIT 3 + 1 register cycle = 6176 cycles = 102.9 us
;
;   (6152 = 102.5 us when the last bit is a 1). That is twice the 50 us
;   WS2812B minimum and above the 80 us SK6812 one. The reset starts at the
;   last bit's falling edge and holds while the engine waits in POP_TX for
;   the next byte, so an idle frame is a permanent reset (the strip is latched
;   and waiting); the next frame starts on the next host push. This is the
;   measured number too: verif/top/test_ws2812.py reads 6176 cycles between
;   two frames, and docs/WS2812.md quotes it.
;
; PUSH-PULL BY DESIGN
;   A WS2812B DIN is a plain CMOS input with a high impedance, so the line is
;   push-pull: there is no .pin_class directive and no pull-up. Driving HIGH
;   is a drive, not a release.
;
; NOT IMPLEMENTED: 4-channel RGBW (32 bits/pixel), brightness scaling, colour
;   correction, per-strip timing jitter budgets, WS2812 (original) and WS2811
;   (different T0H/T1H), and any receive path (WS2812 has none).
;   docs/WS2812.md has the measured numbers and the limit list.
;
; Word count: 45 of 64.

.eng 0
.bit_period 24          ; one unit = 400 ns at 60 MHz; 3 units = 1.2 us
.codec 0x10             ; [4]=MSB-first: POP_TX puts the byte at OSR[31:24]
.map DATA 8             ; WS2812B DIN (vpin 8 = uio[3], push-pull)
.map CLK  31
.map AUX  31
.map DIN  31
.map CIN  31
.map AIN  31

        ; SET_PINS IMM = {AUX lvl, AUX oe, CLK lvl, CLK oe, DATA lvl, DATA oe}
        ; (docs/ISA.md), not the side-set action code.
START:  SET_PINS  BYTE, 0x02            ; DATA driven LOW: the line's idle
BYTE:   POP_TX    RESET, 1, NEVER       ; byte -> OSR[31:24]; FIFO empty -> RESET
        ; ---- wire bit 7: OSR[31]
B7:     BR_BIT    O7, 0x5F            ; OSR[31] == 1 -> the long HIGH
        NOP_DLY   ., 23, NEVER,  [DATA=HIGH]  ; 0: HIGH 24 cyc (1 unit)
        NOP_DLY   B6, 44, ALWAYS, [DATA=LOW]   ; LOW 48 cyc (2 units)
O7:     NOP_DLY   ., 47, NEVER,  [DATA=HIGH]  ; 1: HIGH 48 cyc (2 units)
        NOP_DLY   B6, 20, ALWAYS, [DATA=LOW]   ; LOW 24 cyc (1 unit)
        ; ---- wire bit 6: OSR[30]
B6:     BR_BIT    O6, 0x5E            ; OSR[30] == 1 -> the long HIGH
        NOP_DLY   ., 23, NEVER,  [DATA=HIGH]  ; 0: HIGH 24 cyc (1 unit)
        NOP_DLY   B5, 44, ALWAYS, [DATA=LOW]   ; LOW 48 cyc (2 units)
O6:     NOP_DLY   ., 47, NEVER,  [DATA=HIGH]  ; 1: HIGH 48 cyc (2 units)
        NOP_DLY   B5, 20, ALWAYS, [DATA=LOW]   ; LOW 24 cyc (1 unit)
        ; ---- wire bit 5: OSR[29]
B5:     BR_BIT    O5, 0x5D            ; OSR[29] == 1 -> the long HIGH
        NOP_DLY   ., 23, NEVER,  [DATA=HIGH]  ; 0: HIGH 24 cyc (1 unit)
        NOP_DLY   B4, 44, ALWAYS, [DATA=LOW]   ; LOW 48 cyc (2 units)
O5:     NOP_DLY   ., 47, NEVER,  [DATA=HIGH]  ; 1: HIGH 48 cyc (2 units)
        NOP_DLY   B4, 20, ALWAYS, [DATA=LOW]   ; LOW 24 cyc (1 unit)
        ; ---- wire bit 4: OSR[28]
B4:     BR_BIT    O4, 0x5C            ; OSR[28] == 1 -> the long HIGH
        NOP_DLY   ., 23, NEVER,  [DATA=HIGH]  ; 0: HIGH 24 cyc (1 unit)
        NOP_DLY   B3, 44, ALWAYS, [DATA=LOW]   ; LOW 48 cyc (2 units)
O4:     NOP_DLY   ., 47, NEVER,  [DATA=HIGH]  ; 1: HIGH 48 cyc (2 units)
        NOP_DLY   B3, 20, ALWAYS, [DATA=LOW]   ; LOW 24 cyc (1 unit)
        ; ---- wire bit 3: OSR[27]
B3:     BR_BIT    O3, 0x5B            ; OSR[27] == 1 -> the long HIGH
        NOP_DLY   ., 23, NEVER,  [DATA=HIGH]  ; 0: HIGH 24 cyc (1 unit)
        NOP_DLY   B2, 44, ALWAYS, [DATA=LOW]   ; LOW 48 cyc (2 units)
O3:     NOP_DLY   ., 47, NEVER,  [DATA=HIGH]  ; 1: HIGH 48 cyc (2 units)
        NOP_DLY   B2, 20, ALWAYS, [DATA=LOW]   ; LOW 24 cyc (1 unit)
        ; ---- wire bit 2: OSR[26]
B2:     BR_BIT    O2, 0x5A            ; OSR[26] == 1 -> the long HIGH
        NOP_DLY   ., 23, NEVER,  [DATA=HIGH]  ; 0: HIGH 24 cyc (1 unit)
        NOP_DLY   B1, 44, ALWAYS, [DATA=LOW]   ; LOW 48 cyc (2 units)
O2:     NOP_DLY   ., 47, NEVER,  [DATA=HIGH]  ; 1: HIGH 48 cyc (2 units)
        NOP_DLY   B1, 20, ALWAYS, [DATA=LOW]   ; LOW 24 cyc (1 unit)
        ; ---- wire bit 1: OSR[25]
B1:     BR_BIT    O1, 0x59            ; OSR[25] == 1 -> the long HIGH
        NOP_DLY   ., 23, NEVER,  [DATA=HIGH]  ; 0: HIGH 24 cyc (1 unit)
        NOP_DLY   B0, 44, ALWAYS, [DATA=LOW]   ; LOW 48 cyc (2 units)
O1:     NOP_DLY   ., 47, NEVER,  [DATA=HIGH]  ; 1: HIGH 48 cyc (2 units)
        NOP_DLY   B0, 20, ALWAYS, [DATA=LOW]   ; LOW 24 cyc (1 unit)
        ; ---- wire bit 0: OSR[24]. This cell straddles the byte boundary (its
        ; LOW phase ends at BYTE = POP_TX), so both constants are 3 shorter
        ; (23+41 = 47+17 = 64, not 67): the POP_TX dispatch is inside the cell.
B0:     BR_BIT    O0, 0x58            ; OSR[24] == 1 -> the long HIGH
        NOP_DLY   ., 23, NEVER,  [DATA=HIGH]  ; 0: HIGH 24 cyc (1 unit)
        NOP_DLY   BYTE, 41, ALWAYS, [DATA=LOW]   ; LOW 48 cyc (2 units, -3 for POP_TX)
O0:     NOP_DLY   ., 47, NEVER,  [DATA=HIGH]  ; 1: HIGH 48 cyc (2 units)
        NOP_DLY   BYTE, 17, ALWAYS, [DATA=LOW]   ; LOW 24 cyc (1 unit,  -3 for POP_TX)
        ; ---- frame reset: latch + re-arm, then wait for the next frame
RESET:  SET_PINS  ., 0x02               ; hold the line LOW (it already is)
        NOP_DLY   ., 255, TIMER_EXPIRED   ; 3061 issue to issue = 51.0 us: half
        NOP_DLY   BYTE, 255, TIMER_EXPIRED ; the reset; the pair + dispatches
                                          ; = 6176 cyc = 102.9 us (needs 50)
