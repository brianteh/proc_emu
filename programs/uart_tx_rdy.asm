; uart_tx_rdy.asm — UART 8N1 transmitter with a ready line.
;
; The UART framing is byte-for-byte the stock uart_tx.asm (idle high, start,
; 8 data LSB first, stop, one BIT_PERIOD per bit). The only addition is a
; flow-control pin: AUX is driven high while the program is waiting for a
; byte (it is parked inside POP_TX) and low from the instruction that claims
; the byte until the next loop. That is the "ready line" of
; docs/FLOW_CONTROL_STAGES.md: a producer that reads this pin stops clocking
; before the TX FIFO can overflow.
;
; Ordering is mandatory: READY is raised BEFORE POP_TX, because the program
; is parked inside POP_TX when the FIFO is empty and could not change a pin.
.eng 1
.bit_period 521
.map DATA 8              ; UART TX line
.map CLK  31
.map AUX  11             ; READY
.map DIN  31
.map CIN  31
.map AIN  31

START:  SET_PINS  IDLE, 0x03          ; DATA=1, oe=1 (line idle high)
IDLE:   NOP_DLY   ., 0, ALWAYS, [AUX=HIGH]   ; room for a byte
        POP_TX    ., 0                        ; stall here with READY high
        NOP_DLY   ., 2, TIMER_EXPIRED, [DATA=LOW, AUX=LOW, REBASE]  ; start
        SHIFT_OUT ., 8                        ; 8 data bits, LSB first
        NOP_DLY   IDLE, 2, TIMER_EXPIRED, [DATA=HIGH]               ; stop
