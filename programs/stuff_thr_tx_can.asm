; stuff_thr_tx_can.asm — programmable CAN stuffing threshold
;
; CODEC_CFG[13:10] = 4 with CAN mode (insert the complement after 4 equal
; bits). 0x0F shifted LSB-first is 1 1 1 1 0 0 0 0; the wire is
; 1 1 1 1 0 0 0 0 1 0 (complement after the 4 ones and after the run of
; four zeros that includes the first inserted 0).

.eng 0
.bit_period 8
.codec 0x1008                ; NRZ | CAN stuffer | threshold 4 | LSB-first
.map DATA 8
.map CLK  31
.map AUX  31
.map DIN  31
.map CIN  31
.map AIN  31

START:  SHIFT_IMM ., 0x0F
        HALT_IRQ  ., 1
