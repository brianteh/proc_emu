; madeup_sync5_paced.asm — S5 producer with Stage-0 flow control.
;
; Identical to madeup_sync5.asm except that it refuses to start a frame
; while its own RX FIFO is full. The bridge drains that FIFO into the
; consumer's TX FIFO; when the consumer is slower the bridge stops moving,
; this FIFO fills, and the program parks here instead of shifting a byte it
; could not store. The peer sees a longer CS gap — the mismatch is paid in
; time, not lost bytes.
;
; Assistive primitives: WAIT_COND on the FIFO condition RX_NOT_FULL
; (RX_FULL is the branchable inverse), plus the same CODEC/SHIFT_IO/CS
; machinery as the unpaced program.
.eng 0
.bit_period 8
.codec 0x50              ; [4]=MSB-first, [7:6]=01 auto-clock
.map DATA 8
.map CLK  9
.map AUX  10
.map DIN  3
.map CIN  31
.map AIN  31

IDLE:   WAIT_COND ., 0, RX_NOT_FULL               ; room for the received byte?
        POP_TX   ., 0                            ; next 5-bit word -> OSR
        NOP_DLY  ., 2, TIMER_EXPIRED, [AUX=LOW]  ; CS assert
        SHIFT_IO ., 5                            ; 5 bits out/in, SCLK auto
        NOP_DLY  ., 2, TIMER_EXPIRED, [AUX=HIGH] ; CS release
        PUSH_RX  .                               ; captured 5 bits -> RX FIFO
        NOP_DLY  IDLE, 0, ALWAYS
