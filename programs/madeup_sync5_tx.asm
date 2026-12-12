; madeup_sync5_tx.asm — S5 transmit-only sink.
;
; The translation sink only consumes: it pops a byte from its TX FIFO and
; clocks it out over S5. It does NOT execute PUSH_RX, so its (unused) RX
; FIFO never fills and never sets sticky_rxovr — otherwise a long run would
; set an overflow flag that has nothing to do with the data path and would
; mask the producer's real state.
;
; SHIFT_OUT (not SHIFT_IO) drives MOSI and the auto-clock without sampling
; a data input, so DIN is mapped to "none".
.eng 1
.bit_period 8
.codec 0x50              ; [4]=MSB-first, [7:6]=01 auto-clock
.map DATA 8
.map CLK  9
.map AUX  10
.map DIN  31
.map CIN  31
.map AIN  31

IDLE:   POP_TX   ., 0                            ; stall until the bridge delivers
        NOP_DLY  ., 2, TIMER_EXPIRED, [AUX=LOW]  ; CS assert
        SHIFT_OUT ., 5                           ; 5 bits out, SCLK auto
        NOP_DLY  ., 2, TIMER_EXPIRED, [AUX=HIGH] ; CS release
        NOP_DLY  IDLE, 0, ALWAYS
