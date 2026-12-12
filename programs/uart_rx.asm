; uart_rx.asm — UART receiver, 8N1, LSB first
; Engine 1. BIT_PERIOD = 521 @ 60 MHz -> 115200 baud.
;
; SHIFT_IN samples its FIRST bit at its own issue, so the program walks the
; issue point to 1.5 bit periods past the start edge: half bit + full bit
; (after a false-start check in the middle of the start bit). Samples then
; land at ~1.5T + k*T — the centers of bits 0..7. The stop bit is checked
; right after the last sample.

.eng 1
.bit_period 521
.map DATA 31
.map CLK  31
.map AUX  31
.map DIN  3         ; RX reads vpin 3 (input pin)
.map CIN  31
.map AIN  31

RXIDLE: SET_PINS  ., 0x00              ; release every slot (pure input)
WAIT_S: WAIT_COND ., 0, DATA_FALL      ; wait for the start edge, no watchdog
        NOP_DLY   ., 1, TIMER_EXPIRED   ; advance half a bit -> mid start
        NOP_DLY   RXIDLE, 0, DATA_IN_1  ; still high? false start, restart
        NOP_DLY   ., 2, TIMER_EXPIRED   ; advance a full bit -> 1.5T
        SHIFT_IN  ., 8                  ; sample 8 bits at their centers
        NOP_DLY   FRERR, 0, DATA_IN_0   ; stop must be high, else frame error
        PUSH_RX   .                     ; ISR[7:0] -> RX FIFO
        NOP_DLY   WAIT_S, 0, ALWAYS     ; next frame
FRERR:  NOP_DLY   RXIDLE, 0, ALWAYS     ; dropped byte, resync from scratch
