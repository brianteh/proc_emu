; ps2_device_rx.asm — PS/2 *device* receive direction (host -> device frames).
;
; Engine 0.  BIT_PERIOD = 600 = one nominal PS/2 clock period (the same knob
; as ps2_device_tx.asm; 10 us / 100 kHz at 60 MHz, 6 us in the 100 MHz bench).
; The HOST owns CLK in this direction, so every bit here is taken off the
; peer's own clock: WAIT_COND CLK_FALL / CLK_RISE, then SHIFT_IN ., 1.  That
; is the only way to receive on an external clock, and it is the same
; construction as spi_slave.asm and programs/i2c_target.asm.
;
; WIRE CONTRACT (docs/PS2.md holds the full statement)
;   * Frame host -> device: start 0, 8 data bits LSB-first, odd parity, stop
;     1 — 11 clock cells.  The device samples the 8 data bits on the RISING
;     edges (the spec's "data valid on the falling edge, read on the rising
;     edge"), so what it samples is what a host that changes DATA while CLK
;     is low put there.
;   * ACK: only for a frame whose parity is odd.  The device pulls DATA low,
;     then CLK low, holds a bit period, releases CLK (the host reads DATA = 0
;     on that rising edge: the acknowledge) and then releases DATA.  The pull
;     starts one half period after the stop bit's rising edge, so the stop
;     bit keeps its full high phase.  A frame with a start bit of 1, even
;     parity, or a stopped-low stop bit is NOT acknowledged and pushes
;     nothing — those are the negative cases the bench pins.
;   * Both lines are open-drain (released = HIGH), so "drive high" is a
;     release.  PIN_CLASS is HOST configuration (tools/asm.py has no directive
;     for it): the bench writes 0x0C = 0x60 (vpins 5 and 6) before starting
;     the engine, exactly as verif/top/test_i2c_target.py does.
;
; FRAME START DETECTION: the inhibit, not an edge.  A host starts a frame by
; pulling CLK low for >= 100 us (the clock inhibit) with DATA released, then
; asserting the start bit and releasing CLK.  A data bit's low phase is only
; half a period, so "CLK still low one bit period after the falling edge" is
; the inhibit: instructions 01-04 check exactly that, and 05 rejects a frame
; whose start bit reads 1 (DATA is stable from the inhibit until the first
; data bit's falling edge, so the sample is race-free).  Any ordinary pulse
; (including the ones this program makes for its own ACK) is rejected at 02/03
; and the monitor re-arms, so a stray edge cannot desynchronise the receiver
; and a refused frame is drained synchronously (14-16) instead of being
; re-parsed as garbage.
;
; THE BYTE STAYS IN isr[7:0], AND THE PARITY BIT IS JUDGED ON THE WIRE.
; This is a deliberate change from the first revision, which fed the 9 sampled
; bits (8 data + parity) into a 1-bit CRC and pushed lane 1.  That worked for
; the CRC but not for the byte: the LSB-first funnel is
;   isr <= {isr[31:8], bit_i, isr[7:1]}          (src/pe_engine.v rx_funnel)
; so a 9th sample inserts the parity bit at isr[7] and shifts the byte DOWN
; into isr[7:1] — it loses bit 0 and never reaches isr[15:8].  PUSH_RX ., 1
; therefore pushed 0x00, which is exactly what the bench measured (two ACKed
; frames, RX FIFO = [0x00, 0x00]).  There is no XOR and no lane join in the
; ISA, so the byte cannot be re-assembled after a destructive 9th shift.
;
; So: eight SHIFT_IN samples assemble the byte at isr[7:0] and feed the 1-bit
; CRC (width 1, poly 1 => crc_step == crc ^ bit), whose residue after 8 bits
; is the XOR of the byte = the byte's Hamming-weight parity.  CRC_OP verify
; against .crc_resid = 1 leaves CRC_OK = "the byte has an ODD number of ones".
; The wire parity bit then only has to be compared against the required value,
; and it is tested with the DATA_IN_0 / DATA_IN_1 condition codes on the
; parity cell's rising edge — no ISR write, so the byte survives:
;   odd-weight byte  -> odd parity requires the parity bit to be 0 (DATA low)
;   even-weight byte -> odd parity requires the parity bit to be 1 (DATA high)
; A frame that fails a start, parity or stop test is drained (14-16) and
; pushes nothing.
;
; BUDGET: 35 words of 64.
;
; NOT IMPLEMENTED: host commands (0xFF reset, 0xF4 enable, 0xED/0xF3 LED and
; rate), the two-device bus (a keyboard asking for the channel via the inhibit
; while another device owns it), and the host-initiated inhibit/reset
; handshake.  See docs/PS2.md.
;
; Wiring (vpins): DATA on 5 (uio[0]), CLK on 6 (uio[1]); both open-drain,
; PIN_CLASS = 0x60.

.eng 0
.bit_period 600
.codec 0x000             ; NRZ, LSB-first, no auto-clock (the host clocks)
.crc_poly 1              ; 1-bit LFSR: crc_step == crc ^ bit  (byte weight)
.crc_ctrl 0x081          ; [5:0]=1 width, [7]=1 feed received bits
.crc_resid 1             ; eight data bits: odd number of ones -> CRC_OK
.pin_class 0x060         ; vpins 5 and 6 open-drain (a batch loader applies
                         ;   this; the bench writes 0x0C itself, see above)
.map DATA 5              ; PS/2 DATA (open-drain)
.map CLK  6              ; PS/2 CLK  (open-drain)
.map AUX  31
.map DIN  5              ; DATA reads back on its own line
.map CIN  6              ; CLK reads back (the host's clock, our ACK pulse)
.map AIN  31

BOOT:   SET_PINS  ., 0x0F                ; 00 idle: both lines released high
; ---------------- bus monitor: only a clock inhibit starts a frame
MON:    WAIT_COND ., 0, CLK_FALL         ; 01 any falling edge
        NOP_DLY   ., 2, TIMER_EXPIRED    ; 02 wait one bit period
        NOP_DLY   MON, 0, CLK_IN_1       ; 03 already high: an ordinary pulse
        WAIT_COND MON, 64, CLK_RISE      ; 04 inhibit confirmed: the start's rise
        NOP_DLY   MON, 0, DATA_IN_1      ; 05 start bit 1: not a frame start
        CRC_OP    ., 0                   ; 06 byte-weight LFSR := 0
        LOAD_CNT  ., 8                   ; 07
; ---------------- 8 data bits, sampled at the host's rising edges
RCVB:   WAIT_COND MON, 32, CLK_FALL      ; 08 the bit's low phase (host sets DATA)
        WAIT_COND MON, 32, CLK_RISE      ; 09 rising edge: the bit is valid
        SHIFT_IN  ., 1                   ; 0A -> isr[7:0] = the byte, LSB first
        DEC_JNZ   RCVB, 0, ALWAYS        ; 0B
; ---------------- the parity bit: compare the wire level, do not shift it
        WAIT_COND MON, 32, CLK_FALL      ; 0C the parity cell's low phase
        WAIT_COND MON, 32, CLK_RISE      ; 0D parity bit valid on DATA
        CRC_OP    ., 2                   ; 0E verify byte weight: CRC_OK = odd
        NOP_DLY   PONE, 0, CRC_OK        ; 0F odd weight: parity must be 0
        NOP_DLY   PGOOD, 0, DATA_IN_1    ; 10 even weight: parity must be 1
        NOP_DLY   PBAD, 0, ALWAYS        ; 11 even weight, DATA low: parity 0
PONE:   NOP_DLY   PGOOD, 0, DATA_IN_0    ; 12 odd weight, DATA high: parity 1
        NOP_DLY   PBAD, 0, ALWAYS        ; 13 (odd weight, DATA low: parity 0)
; ---------------- bad parity (or a bad stop): drain the frame, no ACK
PBAD:   WAIT_COND MON, 32, CLK_FALL      ; 14 the stop bit's clock
        WAIT_COND MON, 32, CLK_RISE      ; 15
        NOP_DLY   MON, 0, ALWAYS         ; 16 both lines stay released
; ---------------- good parity: the stop bit must read 1
PGOOD:  WAIT_COND MON, 32, CLK_FALL      ; 17 the stop bit's clock
        WAIT_COND MON, 32, CLK_RISE      ; 18 the 11th rising edge
        NOP_DLY   MON, 0, DATA_IN_0      ; 19 stop bit 0: framing error, no ACK
; ---------------- acknowledge: DATA low, then CLK low, then release CLK, DATA
        NOP_DLY   ., 1, TIMER_EXPIRED    ; 1A let the stop bit's high phase run
                                       ;    its full half period first: the
                                       ;    host samples the stop bit on the
                                       ;    rising edge at 18 and a real host
                                       ;    is still reading it here
ACK:    NOP_DLY   ., 0, ALWAYS, [DATA=LOW]   ; 1B pull DATA low (the ACK level)
        NOP_DLY   ., 0, ALWAYS, [CLK=LOW]    ; 1C then take the clock
        NOP_DLY   ., 2, TIMER_EXPIRED    ; 1D hold one bit period
        NOP_DLY   ., 0, ALWAYS, [CLK=HIGH]   ; 1E release CLK: the host reads
                                       ;    DATA = 0 on this rising edge
        NOP_DLY   ., 2, TIMER_EXPIRED    ; 1F
        NOP_DLY   ., 0, ALWAYS, [DATA=HIGH]  ; 20 release DATA: bus idle
        PUSH_RX   ., 0                   ; 21 isr[7:0] (intact byte) -> RX FIFO
        NOP_DLY   MON, 0, ALWAYS         ; 22 back to the monitor
