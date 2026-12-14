; midi_rx.asm — MIDI receiver, 8N1 at 31250 baud, LSB first
; Engine 1. BIT_PERIOD = 1920 @ 60 MHz -> 31250 baud exactly.
;
; The receive half of the MIDI lane is the stock uart_rx shape: wait for a
; start edge, walk the issue point to the middle of the start bit, reject a
; false start, advance to 1.5 bit periods, sample the eight data bits at
; their centres (LSB first), require the stop bit high, then push the byte.
; A framing error (low stop) takes the FRERR branch and pushes nothing, so a
; missing stop bit is an absent byte rather than a garbage one; the program
; resynchronises on the next start edge. There is no parity slot (MIDI has
; none), so no parity check exists.
;
; What the fixed grid buys and what it costs, measured (docs/MIDI.md has the
; table and test_rx_contiguous_rate_window asserts both ends of it):
;   * the stop check is the instruction after SHIFT_IN, so it samples 9.5
;     nominal bit periods after the start edge -- the centre of a nominal
;     peer's stop bit;
;   * contiguous characters (exactly one stop bit, as a MIDI transmitter
;     sends them) decode unchanged from 1828 cycles/bit (-4.8%) to 2016
;     (+5.0%); a peer that leaves one idle bit after each stop decodes at the
;     full +-5%;
;   * at -5.0% contiguous the check lands on the NEXT character's start bit
;     (a -5% peer's stop bit ends at 9.5 nominal bit periods) and the loop is
;     a few cycles too late to see that falling edge, so characters are
;     corrupted or dropped. That is a property of an 8-sample ISR window plus
;     a check-after-completion, not a tuning miss, and it is documented rather
;     than hidden. DPLL (CODEC_CFG[5]) was considered for it and rejected: it
;     only re-anchors on edges, so it would rescue edge-carrying bytes and
;     still fail an all-ones one -- a content-dependent pass is not a
;     capability.
;
; What the program deliberately does NOT do is parse MIDI messages. The
; status byte (0x80..0xFF) and its 0..2 data bytes (0x00..0x7F) are a
; byte stream as far as the engine is concerned: PUSH_RX delivers each
; received character unchanged and the host reconstructs Note On (0x90),
; Note Off (0x80), Control Change (0xB0), Program Change (0xC0), Timing
; Clock (0xF8) and running status. docs/MIDI.md states this contract.
;
; The receive pin is an input only: DATA is mapped to 31 ("no pin"), so the
; SET_PINS 0x00 release cannot fight the sender. No .pin_class is needed;
; MIDI RX on this chip is a TTL-level UART input (the opto-isolator is
; external, docs/MIDI.md).

.eng 1
.bit_period 1920
.map DATA 31       ; receive only: this program drives no pin
.map CLK  31
.map AUX  31
.map DIN  3        ; RX reads vpin 3 (ui_in[6] at the chip top)
.map CIN  31
.map AIN  31

RXIDLE: SET_PINS  ., 0x00              ; release every slot (pure input)
WAIT_S: WAIT_COND ., 0, DATA_FALL      ; wait for the start edge, no watchdog
        NOP_DLY   ., 1, TIMER_EXPIRED   ; advance half a bit -> mid start
        NOP_DLY   RXIDLE, 0, DATA_IN_1  ; still high? false start, restart
        NOP_DLY   ., 2, TIMER_EXPIRED   ; advance a full bit -> 1.5T
        SHIFT_IN  ., 8                  ; sample 8 bits at their centres
        NOP_DLY   FRERR, 0, DATA_IN_0   ; stop must be high, else frame error
        PUSH_RX   .                     ; ISR[7:0] -> RX FIFO
        NOP_DLY   WAIT_S, 0, ALWAYS     ; next frame, no idle needed
FRERR:  NOP_DLY   RXIDLE, 0, ALWAYS     ; dropped byte, resync from scratch
