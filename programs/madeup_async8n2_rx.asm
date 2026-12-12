; madeup_async8n2_rx.asm — made-up asynchronous protocol "A82" receiver.
;
; 8 data bits LSB first, idle high, TWO stop bits. Both stop bits are
; checked, so a frame truncated to one stop bit is rejected (a real UART
; receiver would accept it). Detection and sampling follow the same
; strategy as uart_rx.asm:
;
;   start edge -> +0.5 bit (mid start, false-start check) -> +1 bit (1.5T)
;   SHIFT_IN 8 samples at 1.5T + k*T, i.e. the centre of bits 0..7
;   then one full bit to stop bit 1's centre, then one more to stop 2.
;
; Assistive primitives used: WAIT_COND with a pin-edge condition
; (DATA_FALL), TIMER_EXPIRED half-bit delays, SHIFT_IN, PUSH_RX.
.eng 1
.bit_period 8
.map DATA 31
.map CLK  31
.map AUX  31
.map DIN  3              ; RX line
.map CIN  31
.map AIN  31

RXIDLE: SET_PINS  ., 0x00              ; release every slot (pure input)
WAIT_S: WAIT_COND ., 0, DATA_FALL      ; wait for the start edge
        NOP_DLY   ., 1, TIMER_EXPIRED  ; advance half a bit -> mid start
        NOP_DLY   RXIDLE, 0, DATA_IN_1 ; still high? false start, restart
        NOP_DLY   ., 2, TIMER_EXPIRED  ; advance a full bit -> 1.5T
        SHIFT_IN  ., 8                 ; sample 8 bits at their centres
        NOP_DLY   FRERR, 0, DATA_IN_0  ; stop 1 must be high
        NOP_DLY   ., 2, TIMER_EXPIRED  ; advance one bit -> stop 2 centre
        NOP_DLY   FRERR, 0, DATA_IN_0  ; stop 2 must be high
        PUSH_RX   .                    ; ISR[7:0] -> RX FIFO
        NOP_DLY   WAIT_S, 0, ALWAYS
FRERR:  NOP_DLY   RXIDLE, 0, ALWAYS    ; dropped byte, resync from scratch
