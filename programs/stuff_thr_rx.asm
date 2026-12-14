; stuff_thr_rx.asm — programmable USB destuffing threshold receive
;
; Waits for the rising edge of the first wire bit on DIN, shifts 8 LOGICAL
; bits with the USB destuffer at threshold 4 (CODEC_CFG[13:10]=4), then
; pushes the received byte into the RX FIFO.

.eng 0
.bit_period 32
.codec 0x1004                ; NRZ | USB stuffer | threshold 4 | LSB-first
.map DATA 31
.map CLK  31
.map AUX  31
.map DIN  3
.map CIN  31
.map AIN  31

START:  WAIT_COND ., 0, DATA_RISE
        SHIFT_IN  ., 8
        PUSH_RX   ., 0
        HALT_IRQ  ., 1
