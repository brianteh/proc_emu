; ps2_device_tx.asm — PS/2 *device* transmit direction (the keyboard side).
;
; Engine 0.  BIT_PERIOD = 600: a bit cell's two halves are IMM=1 timed
; delays, so one PS/2 clock period is one BIT_PERIOD = 600 cycles
; (10 us / 100 kHz at 60 MHz, 6 us in the 100 MHz sim bench).  The PS/2
; spec itself runs the device clock at 10-16 kHz; this is a sim-speed
; choice on the same knob — see docs/PS2.md, "the clock is a knob".
;
; WIRE CONTRACT (docs/PS2.md holds the full statement)
;   * The DEVICE owns CLK here and generates it: it pulls CLK low for half a
;     cell and releases it for the other half, so the duty cycle is 50 % and
;     the clock is 1/BIT_PERIOD.
;   * Data is valid on the FALLING edge and sampled by the host on the RISING
;     edge.  This program changes DATA in the *same instruction* that pulls
;     CLK low, so a bit is constant from its falling edge to the next falling
;     edge: maximum margin either side of the host's rising-edge sample, and
;     "no transition between a falling edge and the following rising edge"
;     holds by construction.
;   * Frame: start 0, 8 data bits LSB-first, odd parity, stop 1 — 11 cells.
;   * Both lines are open-drain (relaxed = HIGH), so "drive high" is a
;     release.  The pin class is HOST configuration: tools/asm.py has no
;     directive for it, so the bench writes PIN_CLASS = 0x60 (vpins 5 and 6)
;     through register 0x0C before starting the engine — exactly as
;     verif/top/test_i2c_target.py does for the I2C roles.  Without it the
;     pin is push-pull and a release fights the peer's pull-down.
;
; CLOCK INHIBIT.  Before the frame the device holds CLK low with the start bit
; already asserted (`SET_PINS 0x0A`) for 20 half-bit units = 10 bit periods
; (100 us at 60 MHz).  That is the device's "request to send", and the BFM in
; verif/top/test_ps2.py recognises it as a CLK low phase longer than a cell.
;
; THE PARITY BIT, AND WHY A 1-BIT CRC IS HERE
; The ISA has no XOR and no way to append a bit to the OSR, so the odd parity
; bit cannot be computed by folding.  It comes out of the CRC datapath used as
; a 1-bit LFSR: with width 1 and poly 1, crc_step is `crc ^ bit`, so feeding
; the eight SHIFT_OUT data bits leaves the residue == XOR of the byte.  A
; CRC_OP verify (resid 0, set in .crc_resid) therefore leaves CRC_OK = "the
; byte has an even number of ones", which is exactly "the odd parity bit must
; be 1".  Reading it is COND=CRC_OK on the branch below.  A failing verify
; also raises sticky_crcerr, which pe_top.v does not fold into any host
; register (src/pe_top.v:146-148), so the branch has no side effect here.
; Measured on the wire, not argued here: the bench's byte list 0x00/0x01/
; 0x55/0xAA/0x1C/0xE3 covers both Hamming-weight classes (three even, three
; odd), and it asserts the parity bit against a hand-written popcount oracle,
; not against this comment.  The construction is exact for all 256 values
; (the residue is the XOR of the bits), but only those six are run.
;
; BUDGET: 24 words of 64.  One byte per frame, then POP_TX waits for the next
; byte with the pins released (idle high), so a multi-byte queue is sent as
; back-to-back frames separated by one bit period of idle.
;
; NOT IMPLEMENTED: extended (E0-prefixed) scan codes, keyboard-byte-set
; framing, host-to-device commands, the inhibit/reset handshake a host may
; start, and the two-device bus (a second device polling).  See docs/PS2.md.
;
; Wiring (vpins): DATA on 5 (uio[0], DATA out + DIN in), CLK on 6
; (uio[1], CLK out + CIN in); both open-drain, PIN_CLASS = 0x60.

.eng 0
.bit_period 600          ; 1 PS/2 clock period (two half-bit delays)
.codec 0x000             ; NRZ, LSB-first, no auto-clock (we bit-bang CLK)
.crc_poly 1              ; 1-bit LFSR: crc_step == crc ^ bit
.crc_ctrl 0x081          ; [5:0]=1 width, [7]=1 feed on drive (no init-ones)
.crc_resid 0             ; residue of an EVEN number of ones -> CRC_OK
.pin_class 0x060         ; vpins 5 and 6 open-drain (a batch loader applies
                         ;   this; the bench writes 0x0C itself, see above)
.map DATA 5              ; PS/2 DATA (open-drain)
.map CLK  6              ; PS/2 CLK  (open-drain)
.map AUX  31
.map DIN  5              ; DATA reads back on its own line
.map CIN  6              ; CLK reads back
.map AIN  31

; SET_PINS IMM: [0]=DATA lvl, [1]=DATA oe, [2]=CLK lvl, [3]=CLK oe.  On an
; open-drain pin only "lvl=0, oe=1" reaches the wire (a pull-down); lvl=1 is a
; release, so 0x0F is the released/idle bus.  The bit VALUE is the line level
; (NRZ): the line high is a 1, the line pulled low is a 0.  A bit cell is
; therefore CLK lvl=0 (0x08) with the DATA level of the bit:
;   bit 0 -> DATA pulled low  = (0x02 | 0x08) = 0x0A
;   bit 1 -> DATA released    = (0x03 | 0x08) = 0x0B
; The first revision had this inverted in both parity branches: it wrote 0x0E
; (DATA lvl=0 + CLK lvl=1) for the parity-0 cell, so that cell had no falling
; edge at all (10 cells instead of 11) and DATA moved inside the previous
; cell's high phase; and it drove a parity 1 as DATA low, i.e. a wire 0.  Both
; are fixed here, and 0x0E appears in this program nowhere now, on purpose.
BOOT:   SET_PINS  ., 0x0F               ; 00 idle: CLK and DATA released high
FRAME:  POP_TX    ., 0                  ; 01 next byte -> OSR (LSB first); empty: stall
        CRC_OP    ., 0                  ; 02 parity LFSR := 0
        SET_PINS  ., 0x0A               ; 03 start bit 0 + CLK low: the inhibit
        NOP_DLY   ., 20, TIMER_EXPIRED  ; 04 hold CLK low 10 bit periods (100 us)
        NOP_DLY   ., 1, TIMER_EXPIRED, [CLK=HIGH]  ; 05 release CLK: rise, the
                                       ;    host samples the start bit here
        LOAD_CNT  ., 8                  ; 06
BIT:    SHIFT_OUT ., 1, ALWAYS, [CLK=LOW]  ; 07 bit k changes AT the falling
                                       ;    edge (this is the "data valid on
                                       ;    the falling edge" instruction)
        NOP_DLY   ., 1, TIMER_EXPIRED   ; 08 CLK stays low for half a cell
        NOP_DLY   ., 1, TIMER_EXPIRED, [CLK=HIGH]  ; 09 rise: the host samples
        DEC_JNZ   BIT, 0, ALWAYS        ; 0A
        CRC_OP    ., 2                  ; 0B verify: residue == 0 (even ones)
        NOP_DLY   PONE, 0, CRC_OK       ; 0C even ones -> the parity bit is 1
        SET_PINS  ., 0x0A               ; 0D odd ones -> parity 0: DATA pulled
                                       ;    low + CLK low -- the falling edge
                                       ;    of the parity cell.  (Bit 0 on the
                                       ;    wire, not a release.)
        NOP_DLY   PSTOP, 0, ALWAYS      ; 0E
PONE:   SET_PINS  ., 0x0B               ; 0F even ones -> parity 1: DATA
                                       ;    released high + CLK low (the same
                                       ;    constant as the stop bit)
PSTOP:  NOP_DLY   ., 1, TIMER_EXPIRED   ; 10 parity low half
        NOP_DLY   ., 1, TIMER_EXPIRED, [CLK=HIGH]  ; 11 parity high half
        SET_PINS  ., 0x0B               ; 12 stop bit 1: DATA released (high),
                                       ;    CLK low
        NOP_DLY   ., 1, TIMER_EXPIRED   ; 13 stop low half
        NOP_DLY   ., 1, TIMER_EXPIRED, [CLK=HIGH]  ; 14 rise: the stop bit
        SET_PINS  ., 0x0F               ; 15 idle: both lines released high
                                       ;    (CLK stays high until the next
                                       ;    frame's start bit)
        NOP_DLY   ., 2, TIMER_EXPIRED   ; 16 one bit period between frames
        NOP_DLY   FRAME, 0, ALWAYS      ; 17
