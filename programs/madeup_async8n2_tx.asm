; madeup_async8n2_tx.asm — made-up asynchronous protocol "A82".
;
; Not UART: 8 data bits LSB first but TWO stop bits (so a receiver that only
; checks one stop bit would quietly accept a broken frame). No clock line.
;
; Assistive primitives used: SET_PINS (line idle state), POP_TX (FIFO ->
; OSR), SHIFT_OUT (self-timed bit stream at BIT_PERIOD), TIMER_EXPIRED
; half-bit delays, per-bit side-sets on DATA, REBASE for the start edge.
.eng 0
.bit_period 8
.map DATA 8              ; TX line
.map CLK  31
.map AUX  31
.map DIN  31
.map CIN  31
.map AIN  31

START:  SET_PINS  IDLE, 0x03          ; DATA=1, oe=1 (line idle high)
IDLE:   POP_TX    ., 0                ; stall until a byte is queued
        NOP_DLY   ., 2, TIMER_EXPIRED, [DATA=LOW, REBASE]  ; start bit
        SHIFT_OUT ., 8                                      ; 8 data bits LSB first
        NOP_DLY   ., 2, TIMER_EXPIRED, [DATA=HIGH]          ; stop bit 1
        NOP_DLY   ., 2, TIMER_EXPIRED, [DATA=HIGH]          ; stop bit 2
        NOP_DLY   IDLE, 0, ALWAYS
