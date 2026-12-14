; jtag_tap.asm — a JTAG test-access-port TARGET (IEEE 1149.1), engine 0.
;
; This program *is* the TAP: the 16-state machine is the dispatch graph of the
; microcode, one state per label, and every transition is the documented TMS
; branch taken on a TCK rising edge.  There is no state variable: the state IS
; the program counter, which is why the graph reads like the standard's figure
; and why nothing can desynchronise from a register written in the wrong cycle.
;
; PHASING (the whole design rests on it)
;   * TCK  = CIN (vpin 0, ui_in[3]): the engine waits for CLK_RISE/CLK_FALL
;     edges.  TMS is sampled a few cycles AFTER the rise (the host holds the
;     level across the whole high phase, so "read at the rise" and "read at
;     rise+8" are the same value); TDI is sampled the same way.
;   * TDO  = DATA (vpin 5, uio[0]): changed just AFTER the falling edge, so it
;     is valid throughout the following high phase.  TDO is released (oe -> 0,
;     a real high-Z pad) on the way out of every shift state.
;   * TMS  = AIN (vpin 1), TDI = DIN (vpin 2): input-only vpins (ui_in[4],
;     ui_in[5]); the engine never drives them, so there is no pin conflict.
;   * ORDER OF THE EXIT BRANCH.  The standard shifts the register on the very
;     rising edge that leaves the shift state (TMS=1 on the last bit), so the
;     TMS exit branch is always evaluated AFTER the sample it belongs to:
;     `SHIFT_IN` (or the DR bit) first, THEN `NOP_DLY ... , AUX_IN_1`.  The
;     other order looks equivalent and is not: the branch is taken on that
;     edge, so the sample is skipped and the last shifted bit is never
;     captured (a 4-bit IR shifted as 3 x TMS=0 + 1 x TMS=1 then decodes as
;     BYPASS).  test_jtag.py shifts every instruction that way on purpose.
;
; TWO ISA LIMITS SHAPE THE CODE (both reported, neither worked around):
;   1. WAIT_COND CANNOT BRANCH.  On success it always does pc+1; only the
;      watchdog timeout uses TARGET (src/pe_engine.v:1167-1184).  So "wait for
;      an edge, then go to the state that edge selects" is two instructions
;      (WAIT_COND, then a NOP_DLY branch), and a drive that must land just
;      after a falling edge is its own instruction between the two.
;   2. NO 32-BIT CONSTANT LOAD.  SHIFT_IMM is 8 bits and drives the pin;
;      POP_TX is the only non-driving OSR load (src/pe_engine.v:953-954).  So
;      IDCODE comes out of the TX FIFO, which the host writes before releasing
;      the TAP (docs/JTAG.md fixes the value and the byte order).
;
; WORD BUDGET: 60 of 64 words.  A state costs 2 words (wait for the rise,
; branch on TMS); the three datapath blocks are the rest.  Update-DR and
; Update-IR share ONE body: in this TAP neither latches anything a host can
; observe (the IR *is* the ISR and there is no user DR output), so the two
; states are indistinguishable on the wire and merging them costs nothing but
; documentation.  The state graph is the standard's figure; the register
; *contents* are not, in one place: Exit2-DR/Exit2-IR re-enter through the
; dispatch (DISP / SIR_E) instead of resuming the register, so a resumed shift
; restarts at the captured bit.  A compliant resume needs a second isr decode
; at Exit2 (4 BR_BITs + an entry state) and the 4 spare words do not hold it,
; so it is documented as a deviation in docs/JTAG.md rather than fixed.  What
; else is cut (SAMPLE/PRELOAD, EXTEST, TRST, multi-device chains, BSDL, a true
; cyclic IR past 4 bits) is enumerated in the same table.
;
; INSTRUCTION REGISTER: four bits, shifted LSB-first into ISR[7:4] (LSB mode:
; rx_funnel puts the newest bit at isr[7] and shifts the rest down, so isr[4+i]
; is IR bit i and isr[7:4] is always "the last four bits shifted in" — a 4-bit
; IR for any number of clocks, as the standard asks).
;
; DECODE IS AN EXACT MATCH ON 0b0001, NOT A BIT TEST.  Four BR_BITs at
; Capture-DR send every instruction whose last four bits are not exactly
; 0b0001 to BYPASS; only IR=0x1 reaches the IDCODE register.  A one-bit
; decode (IR0=1 -> IDCODE) would have answered 0x3/0x5/0x7 with IDCODE as
; well, and all three are *undefined* opcodes in 1149.1 — the standard
; requires undefined instructions to behave as BYPASS, so that decode would
; have been non-compliant.  SAMPLE/PRELOAD (0x2) is unimplemented and falls
; into BYPASS too — SAMPLE/PRELOAD is only required of a device that has a
; boundary-scan register, and this one has none; BYPASS is the only
; universally mandatory 1149.1 instruction (IDCODE is optional), which is why
; the pair BYPASS+IDCODE is a legitimate instruction set and not a stub.  This
; TAP therefore implements exactly two instructions: BYPASS (0xF, the all-ones
; code, by the fallback) and IDCODE (0x1); everything else is BYPASS.
;
;   BYPASS DR = 1 bit, held in the control flow: the bit sampled at a rise is
;   driven at the *next* fall (SHBY0/SHBY1 are the two states of that 1-bit
;   register), so a host sees its own TDI pattern one clock later, behind the
;   captured 0.  DISP enters this block at SHBY0 (not SHBY_H) so the captured
;   0 really is on TDO during the first Shift-DR clock, exactly as the 0xF
;   branch does; the TDI=0 path from SHBY_H falls through to the same place
;   for the same reason.
;
;   IDCODE DR = 32 bits, LSB-first, shifted out of the OSR one bit per TCK fall
;   by SHIFT_OUT ., 1 (LSB codec: osr[0] leaves first), eight bits per FIFO
;   byte.  Empty FIFO -> the stream degrades to zeros; it never stalls.
;
;   A Shift-DR pass pops one byte per eight bits shifted, plus ONE look-ahead
;   byte when the host leaves exactly on a byte boundary (8/16/24/32 bits):
;   the reload has to be armed before the next fall, and the TMS sample that
;   says "the host is leaving" only arrives at the rise after that fall, so
;   a FIFO-fed DR cannot avoid it.  It is harmless when the FIFO is empty
;   (POP_TX IMM=1 continues instead of stalling); it costs a byte only if the
;   host pushed more copies than passes.  The chip-top TX FIFO is 8 deep
;   (src/pe_top.v:62) and a push into a full FIFO is dropped, so a host pushes
;   one copy of the four IDCODE bytes per 32-bit pass it intends.
;
; TIMING ENVELOPE: BIT_PERIOD=8 is only the completion spacing of
; SHIFT_OUT ., 1 (8 cycles), not a clock the engine generates — TCK is the
; host's.  A half TCK period must cover fall-detect (~6) + SHIFT_OUT (8) +
; DEC_JNZ/fetch (~6) + the TMS branch (~6) = ~26 cycles; test_jtag.py runs TCK
; at 80 bench clocks (400 ns high, 400 ns low, 1.25 MHz at the bench's 100 MHz).
; A slower TCK is always safe; a faster one loses the rise strobe in the shift
; loops.  No WAIT_COND here carries a watchdog (IMM=0 = wait forever,
; src/pe_engine.v:851): an idle TCK must hold the state, which is what JTAG
; requires — the cost is that a host which stops clocking mid-shift parks this
; lane until it clocks again.

.eng 0
.bit_period 8            ; SHIFT_OUT ., 1 completion spacing (8 cycles)
.codec 0x00              ; LSB-first, NRZ, no stuffer, no auto-clock
.map DATA 5              ; TDO  (uio[0], output, released between shifts)
.map CLK  31             ; no pin
.map AUX  31             ; no pin
.map DIN  2              ; TDI  (ui_in[5])
.map CIN  0              ; TCK  (ui_in[3])
.map AIN  1              ; TMS  (ui_in[4])
.pin_class 0             ; TDO is push-pull: release = drop oe = high-Z

; =====================================================================
; Reset, Run-Test/Idle, Select-DR, Capture-DR and the DR dispatch
; =====================================================================
START:  SET_PINS  TLR, 0x00              ; TDO released; TAP starts in TLR
TLR:    WAIT_COND ., 0, CLK_RISE         ; Test-Logic-Reset: TMS=1 self-loops
        NOP_DLY   TLR, 0, AUX_IN_1       ;   (5 clocks from anywhere lands here)
RTI:    WAIT_COND ., 0, CLK_RISE         ; TMS=0 -> RTI below
        NOP_DLY   RTI, 0, AUX_IN_0       ; TMS=0 stays; TMS=1 -> SELDR
SELDR:  WAIT_COND ., 0, CLK_RISE
        NOP_DLY   SELIR, 0, AUX_IN_1     ; TMS=1 -> IR chain; (TMS=0 -> CAPDR)
CAPDR:  WAIT_COND ., 0, CLK_RISE
        NOP_DLY   EX1DR, 0, AUX_IN_1     ; TMS=1 -> Exit1-DR; TMS=0 -> dispatch
DISP:   BR_BIT    SHBY0, 0x67            ; isr[7] = IR3 = 1 -> BYPASS
        BR_BIT    SHBY0, 0x66            ; isr[6] = IR2 = 1 -> BYPASS
        BR_BIT    SHBY0, 0x65            ; isr[5] = IR1 = 1 -> BYPASS
        BR_BIT    SHBY0, 0x24            ; isr[4] = IR0 = 0 -> BYPASS
                                         ; (fall through: IR == 0b0001)
; =====================================================================
; Shift-DR, IDCODE selected — the only code that is not BYPASS: 32 bits
; LSB-first out of the OSR, one per TCK fall; eight bits per FIFO byte, then
; the next byte (empty -> zeros).
; =====================================================================
SHD0:   POP_TX    SHD_B, 1, NEVER        ; IDCODE byte 0 (empty -> zero stream)
        LOAD_CNT  ., 8                   ;   (falls into SHD_B)
SHD_B:  WAIT_COND ., 0, CLK_FALL
        SHIFT_OUT ., 1                   ; drive osr[0], shift right (8 cycles)
        WAIT_COND ., 0, CLK_RISE
SHD_N:  NOP_DLY   EX1DR, 0, AUX_IN_1     ; TMS=1 -> Exit1-DR (no pop)
        DEC_JNZ   SHD_B, 0, ALWAYS       ; 8 bits per byte
; The exit branch legitimately comes first here: the IDCODE register only
; drives, so its shift-in is dead, and the bit belonging to the exit clock
; went out at the previous fall.  Nothing to sample, nothing to lose.
; The OSR is empty by the last bit of a byte, so the reload runs here, in the
; high phase of that clock: everything between this rise and the next fall is
; available, and the next fall is where the new byte's bit 0 must be ready.
; The cost is the documented look-ahead byte: this pop cannot know that the
; TMS sample at the *following* rise will say "leave".
SHD_R:  POP_TX    SHD_B, 1, NEVER        ; next byte (empty -> keep shifting 0)
        LOAD_CNT  ., 8
        NOP_DLY   SHD_B, 0, ALWAYS
; =====================================================================
; Shift-DR, BYPASS selected: a 1-bit register held in the control flow.
; SHBY0 = "the bit to drive is 0", SHBY1 = "the bit to drive is 1"; each
; drives just after the fall, waits for the rise (where the standard samples
; TDI) and then decides what the following fall will present.  DISP enters
; this block at SHBY0, so the captured 0 is on TDO for the first Shift-DR
; clock and the rest is TDI delayed by one — one state, both entry paths.
; =====================================================================
SHBY_H: WAIT_COND ., 0, CLK_RISE         ; the standard samples TMS/TDI here
        NOP_DLY   EX1DR, 0, AUX_IN_1     ; TMS=1 -> Exit1-DR
        NOP_DLY   SHBY1, 0, DATA_IN_1    ; TDI=1 -> drive 1 at the next fall
                                         ; (the exit clock's TDI is not latched:
                                         ; harmless, the DR re-captures on
                                         ; re-entry — the documented deviation)
SHBY0:  WAIT_COND ., 0, CLK_FALL         ; the capture bit (BYPASS captures 0)
        NOP_DLY   SHBY_H, 0, ALWAYS, [DATA=LOW]    ; ... and the TDI=0 path
SHBY1:  WAIT_COND ., 0, CLK_FALL
        NOP_DLY   SHBY_H, 0, ALWAYS, [DATA=HIGH]   ; 1 bit late: the 1-bit DR
; =====================================================================
; Exit1-DR .. Update-DR.  Exit1 is also where TDO is released: it is the only
; way out of a shift state, so dropping oe there is the whole "high-Z unless
; shifting" rule.  Pause/Exit2 follow the standard figure.
; =====================================================================
EX1DR:  SET_PINS  ., 0x00                ; TDO -> high-Z on leaving Shift-DR
        WAIT_COND ., 0, CLK_RISE
        NOP_DLY   UPD, 0, AUX_IN_1       ; TMS=1 -> Update-DR; (0 -> Pause-DR)
PADR:   WAIT_COND ., 0, CLK_RISE         ; Pause-DR: TMS=0 self-loops
        NOP_DLY   PADR, 0, AUX_IN_0
EX2DR:  WAIT_COND ., 0, CLK_RISE         ; Exit2-DR: 0 -> Shift-DR, 1 -> Update
        NOP_DLY   UPD, 0, AUX_IN_1
        NOP_DLY   DISP, 0, ALWAYS        ; DEVIATION: re-dispatches (capture +
                                         ; pop) instead of resuming the DR —
                                         ; docs/JTAG.md, "not implemented"
; =====================================================================
; Update-DR / Update-IR (shared, see the header).  Both only wait one clock and
; then pick the standard's successor: TMS=1 -> Select-DR, TMS=0 -> Run-Test.
; =====================================================================
UPD:    WAIT_COND ., 0, CLK_RISE
        NOP_DLY   SELDR, 0, AUX_IN_1
        NOP_DLY   RTI, 0, ALWAYS
; =====================================================================
; The -IR chain.  Capture-IR's value is 0b0001 (the standard's "01" status
; bits), driven by control flow at the first fall and then 0 for every later
; clock; TDI is sampled into ISR at every rise, so ISR[7:4] is the 4-bit IR.
; A device that shifts its IR past bit 4 therefore emits 0 where a cyclic IR
; would repeat TDI(bit-4) — the one deviation in the shift path.
; =====================================================================
SELIR:  WAIT_COND ., 0, CLK_RISE
        NOP_DLY   TLR, 0, AUX_IN_1       ; TMS=1 -> Test-Logic-Reset
CAPIR:  WAIT_COND ., 0, CLK_RISE         ; (TMS=0 -> Shift-IR)
        NOP_DLY   EX1IR, 0, AUX_IN_1     ; TMS=1 -> Exit1-IR
SIR_E:  WAIT_COND ., 0, CLK_FALL         ; capture bit 0 (= 1) at the first fall
        NOP_DLY   ., 0, ALWAYS, [DATA=HIGH]  ; then the head below waits R1
SIR_H:  WAIT_COND ., 0, CLK_RISE
        SHIFT_IN  ., 1                   ; sample TDI: isr[7:4] = last 4 bits
        NOP_DLY   EX1IR, 0, AUX_IN_1     ; ... and only THEN TMS=1 -> Exit1-IR
        WAIT_COND ., 0, CLK_FALL
        NOP_DLY   SIR_H, 0, ALWAYS, [DATA=LOW]      ; capture bits 1..n = 0
EX1IR:  SET_PINS  ., 0x00                ; TDO -> high-Z on leaving Shift-IR
        WAIT_COND ., 0, CLK_RISE
        NOP_DLY   UPD, 0, AUX_IN_1       ; TMS=1 -> Update-IR; (0 -> Pause-IR)
PAIR:   WAIT_COND ., 0, CLK_RISE         ; Pause-IR: TMS=0 self-loops
        NOP_DLY   PAIR, 0, AUX_IN_0
EX2IR:  WAIT_COND ., 0, CLK_RISE         ; Exit2-IR: 0 -> Shift-IR, 1 -> Update
        NOP_DLY   UPD, 0, AUX_IN_1
        NOP_DLY   SIR_E, 0, ALWAYS
