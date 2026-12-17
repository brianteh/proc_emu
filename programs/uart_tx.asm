; uart_tx.asm — UART transmitter, 8N1, LSB first
; Engine 0. BIT_PERIOD = 521 @ 60 MHz -> 115200 baud.
;
; Frame: start (low) + 8 data bits + stop (high), each one bit period.
; Timed delays are issue-to-issue in half-bit units: IMM=2 -> one full bit
; (with the SRAM fetch stage between sequential instructions, each timed
; instruction adds one pipeline cycle, so the frame is slightly over 10 bits).

.eng 0
.bit_period 521
.map DATA 8        ; TX drives vpin 8 (uo_out-style push-pull pin)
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
