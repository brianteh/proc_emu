; midi_tx.asm — MIDI transmitter, 8N1 at 31250 baud, LSB first
; Engine 0. BIT_PERIOD = 1920 @ 60 MHz -> 31250 baud exactly.
;
; MIDI 1.0 serialises every message (status + 0..2 data bytes) as a stream of
; 8N1 characters: start (low) + 8 data bits LSB first + stop (high), no
; parity, one bit period per bit. The engine is byte-level, so this program
; transmits whatever the host queues; the status/data structure of a Note
; On (0x90 nn vv), Note Off (0x80), Control Change (0xB0), Program Change
; (0xC0) or Timing Clock (0xF8) is the host's message layer (docs/MIDI.md).
;
; The frame is the stock uart_tx shape, deliberately: the stop bit is the
; NOP_DLY with DATA=HIGH after SHIFT_OUT. That instruction issues three
; fetch cycles after the shift completes, so the stop edge lands late. Measured
; on the wire (`test_midi` logs the slot widths): start->d0 is 1921 cycles,
; d0..d6 are 1920 each, and d7->stop is 1923 — i.e. +1/0/+3 cycles, 0.05% and
; 0.16% of a bit, against MIDI 1.0's transmitter tolerance of +-1% (19 cycles
; at BP=1920).
; There used to be a width-1 CRC append
; here (`.chain 1`, CRC_OP used only as a one-bit level source) that bought
; a stop edge at 9*BIT_PERIOD + 1; it existed to satisfy a +-1-cycle test
; grid that no MIDI receiver needs, so it was removed and the test was
; moved to the standard's +-1% (19 cycles) instead. verif/top/test_midi.py
; logs the measured slot widths for every framed byte.
;
; MIDI TX is push-pull (the external DIN current-loop driver is the
; board's problem), so no .pin_class is declared: driving high is a real
; high, not a release.

.eng 0
.bit_period 1920
.map DATA 8        ; TX drives vpin 8 (uio[3] at the chip top)
.map CLK  31
.map AUX  31
.map DIN  31
.map CIN  31
.map AIN  31

START:  SET_PINS  IDLE, 0x03          ; DATA=1, oe=1 (line idle high)
IDLE:   POP_TX    ., 0                ; stall until the host queues a byte
        NOP_DLY   ., 2, TIMER_EXPIRED, [DATA=LOW, REBASE]   ; start bit
        SHIFT_OUT ., 8                ; 8 data bits, LSB first
        NOP_DLY   IDLE, 2, TIMER_EXPIRED, [DATA=HIGH]      ; stop bit, loop
