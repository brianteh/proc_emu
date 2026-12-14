; uart_9n1.asm — UART transmitter, 9 data bits, no parity, one stop (9N1)
; Engine 0. BIT_PERIOD = 521 @ 60 MHz -> 115163 baud.
;
; Frame: start (low) + 9 data bits (LSB first) + stop (high), one BIT_PERIOD
; per bit. Eleven bit times, the same length as 8E1 — the difference is what
; the tenth bit means, and it is a data bit here.
;
; Where the ninth bit comes from. A character is TWO bytes in the engine's TX
; FIFO, pushed back to back:
;
;   byte 1 = the 8 data bits (d0..d7)
;   byte 2 = the carrier: only bit 0 is used, it becomes the ninth data bit
;
; The first POP_TX puts the character in the OSR and SHIFT_OUT ., 8 clocks it
; out, LSB first. The second POP_TX loads the carrier, and BR_BIT tests OSR[0]
; against the level the branch expects: IMM = 0b01000000 is "OSR, bit 0,
; expect 1", so a carrier with bit 0 set jumps to N9_1 and one with bit 0
; clear falls through to N9_0. Each of those drives its level for one bit
; period and then the stop bit follows. There is no way to test a bit and
; drive it in one instruction, so this is the cheapest construction the ISA
; allows: two branch targets, no loop, no CRC.
;
; Cost of the second byte, stated plainly: nine data bits do not fit in an
; 8-bit FIFO word, so the host pays one FIFO word per character for one bit
; of payload, and the two bytes must both be queued before the frame starts.
; If the carrier is late the transmitter stalls inside POP_TX (IMM=0) holding
; the last data bit, which a peer sees as a dropped frame and a very long bit
; — the same failure mode any UART has when its source starves.
;
; There is no matching receiver: see docs/UART_FRAMING.md §6 for why the
; receive funnel (8-bit byte lanes) cannot deliver nine bits.
;
; Measured at BIT_PERIOD=521 by verif/top/test_uart_parity.py::
; test_9n1_ninth_bit_is_data (all 11 slots asserted for eight character/
; carrier pairs, plus a byte where 9N1 and 8E1 must differ on the wire): the
; ninth data bit's edge is 10 cycles late (9*521+10 = 4699) and the stop
; bit's edge 11 (10*521+11 = 5221) — one instruction's difference from the
; parity transmitter's +4/+8 tail, because the ninth bit comes from a branch
; chain rather than from the CRC.

.eng 0
.bit_period 521
.map DATA 8        ; TX drives vpin 8 (uio[3] at the chip top)
.map CLK  31
.map AUX  31
.map DIN  31
.map CIN  31
.map AIN  31

.crc_poly 0x0000   ; no CRC in this framing: the tenth bit is data, not parity
.crc_ctrl 0x0000   ; feed off (width field 0 reads back as 1, unused)
.crc_resid 0x0000

START:  SET_PINS  IDLE, 0x03          ; DATA=1, oe=1 (line idle high)
IDLE:   POP_TX    ., 0                ; byte 1: the character -> OSR
        CRC_OP    ., 0                ; LFSR := 0 (feed is off; keeps state clean)
        NOP_DLY   ., 2, TIMER_EXPIRED, [DATA=LOW, REBASE]   ; start bit
        SHIFT_OUT ., 8                ; d0..d7, LSB first
        POP_TX    ., 0                ; byte 2: the ninth-bit carrier -> OSR
        BR_BIT    N9_1, 0x40          ; OSR[0] == 1 ? ninth data bit is 1
N9_0:   NOP_DLY   ., 2, TIMER_EXPIRED, [DATA=LOW]           ; ninth bit = 0
        NOP_DLY   IDLE, 2, TIMER_EXPIRED, [DATA=HIGH]       ; stop bit, loop
N9_1:   NOP_DLY   ., 2, TIMER_EXPIRED, [DATA=HIGH]          ; ninth bit = 1
        NOP_DLY   IDLE, 2, TIMER_EXPIRED, [DATA=HIGH]       ; stop bit, loop
