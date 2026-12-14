; mdio_master.asm — IEEE 802.3 clause 22 MDIO *master* (the STA side).
; Engine 0. BIT_PERIOD = 24 @ 60 MHz -> 2.5 MHz MDC (the clause 22 maximum).
;
; Two wires: MDC (push-pull, master-owned) and MDIO (bidirectional,
; open-drain style, pulled up by the board). The host must mark the MDIO pin
; open-drain in PIN_CLASS (0x0C): the class bit is what turns "drive high"
; into "release", and the read turnaround has to be a real release -- on a
; push-pull pin the master would drive the pull-up and the PHY's low would be
; contention instead of the PHY driving the bus. The class is host
; configuration, not firmware: verif/top/test_mdio.py writes it after load
; and checks the readback.
;
; Frame (clause 22 read), MSB first, one MDC rising edge per bit:
;   32 x MDIO high      preamble (conventional, and emitted here)
;   {1,1}               start of frame
;   {0,1}               opcode 01 = read
;   {PHY4..PHY0}        PHY address
;   {REG4..REG0}        register address
;   {Z,0}               turnaround: the STA releases, the PHY takes over
;   {D15..D0}           register contents, driven by the PHY
;
; Clocking is the auto-clock path (CODEC_CFG[7:6]=01) with CPOL=0, CPHA=0,
; i.e. the SPI-mode-0 phasing:
;   * the first bit of a shift leaves the OSR on the issue tick (MDC low),
;   * MDC rises half a bit period later -- the sample instant, and the only
;     instant clause 22 constrains,
;   * MDC falls at the end of the bit cell and the next bit is launched.
; So the master launches MDIO half a bit period *before* the rising edge the
; PHY samples it, and samples the PHY's data at the rising edge. One shift is
; a run of bits on a uniform MDC grid; between two shifts the low phase
; stretches by the dispatch gap (~5 cycles, see docs/MDIO.md for the measured
; number). MDC has no minimum period, only a maximum (2.5 MHz) and minimum
; 160 ns high / 160 ns low phases, which 12 cycles = 200 ns at 60 MHz clears.
;
; Why the auto-clock and not SET_PINS toggling: MDC has to be a clean clock
; for 64 consecutive bits. SET_PINS costs an instruction per edge with the
; fetch pipeline inside the bit cell, so a bit-banged frame either pads every
; edge (two instructions x 64 bits does not fit in 64 words) or leaves the bit
; period to the pipeline. The auto-clock gives an exact BP/2 phase from one
; instruction per run of bits.
;
; Host interface (one frame per loop):
;   TX FIFO byte 1 = frame bits 1..8  = {START1,START0,OP1,OP0,PHY4..PHY1}
;                    -> 0b1101_xxxx (0xD0 | PHY>>1) for a clause 22 READ
;   TX FIFO byte 2 = frame bits 9..14 in its top 6 bits
;                    -> ((PHY&1) << 7) | (REG << 2); bits 1..0 are not sent
;   RX FIFO      = 2 bytes, register contents, MSB first (D15..D8, D7..D0)
; The header is the host's because the engine has no ALU: a byte can only
; reach the OSR through the FIFO, so the 14 frame bits arrive as two bytes
; (8 + 6) and are serialised here. Nothing in this file restates the frame
; format as a constant, so the bench's frame builder is the only copy of it.
;
; Failure detect: TA1 is the PHY's handshake for a read. If nothing drives the
; bus it floats high, so isr[16] (TA1) == 1 means "nobody answered": the
; program pushes no data, asserts the host IRQ and halts. TA0 cannot be
; checked from this side -- on a released open-drain line "Z" reads as the
; pull-up -- so the release itself is what the bench asserts (PIN_CLASS is
; read back, and the master's pull-down must stay off through TA and data).
;
; Not implemented: clause 45 (indirect addressing, wider frames), write
; frames (opcode 10 needs the STA to own TA and the 16 data bits), preamble
; suppression, post-increment reads and multi-PHY scan. docs/MDIO.md.

.eng 0
.bit_period 24          ; 24 cycles: 2.5 MHz MDC at 60 MHz, 200 ns phases
.codec 0x50             ; [4]=MSB-first, [7:6]=01 auto-clock, CPOL=0 CPHA=0
.pin_class 0x40         ; vpin 6 (MDIO) open-drain; the host writes 0x0C
.map DATA 6             ; MDIO, bidirectional (open-drain)
.map CLK  5             ; MDC, push-pull, master-only
.map DIN  6             ; MDIO read back through the sync
.map AUX  31
.map CIN  31
.map AIN  31

; One frame per pass. Blocks in POP_TX until the host queues a header, so the
; loop is paced by the host and the RX FIFO cannot run ahead of it.
START:  POP_TX    ., 0                  ; block for header byte 1
        ; --- 32 preamble bits, MDIO released high. SHIFT_IN is the clock
        ; generator here: it pulses MDC once per bit, does not touch the OSR
        ; and does not drive DATA (sh_tx is false), so byte 1 survives in the
        ; OSR and MDIO stays in the pull-up. The obvious alternative, four
        ; SHIFT_IMM 0xFF, looks equivalent and is not: on the auto-clock path
        ; SHIFT_IMM loads the literal into the OSR, so the preamble would eat
        ; the header byte (measured -- the first frame byte came out 0x00).
        SET_PINS  ., 0x0B               ; imm per slot = {oe,level}: DATA high (release), CLK low
        SHIFT_IN  ., 32                 ; 32 preamble clocks; samples unused
        ; --- frame bits 1..8: start, opcode, PHY[4:1]
        SHIFT_OUT ., 8
        POP_TX    ., 0                  ; block for header byte 2
        ; --- frame bits 9..14: PHY[0], REG[4:0]
        SHIFT_OUT ., 6
        ; --- turnaround: release MDIO (drive high == release on open-drain)
        ; with MDC low, so the PHY's take-over lands inside the bit cell.
        SET_PINS  ., 0x0B               ; imm per slot = {oe,level}: DATA high (release), CLK low
        ; --- TA0, TA1 and the 16 data bits, all sampled at MDC rising edges
        SHIFT_IN  ., 18
        ; isr[17]=TA0 (Z, reads as the pull-up), isr[16]=TA1,
        ; isr[15:0]=D15..D0. TA1 high == nobody drove the bus.
        BR_BIT    NOPHY, 0x70           ; imm[5]=ISR, bit 16, abort on level 1
        PUSH_RX   ., 1                  ; D15..D8
        PUSH_RX   ., 0                  ; D7..D0
        NOP_DLY   START, 0, ALWAYS

NOPHY:  HALT_IRQ  DONE, 0               ; IRQ, no data pushed, then halt
DONE:   HALT_IRQ  ., 1
