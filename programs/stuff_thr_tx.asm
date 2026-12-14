; stuff_thr_tx.asm — programmable USB stuffing threshold over 8 one-bits
;
; CODEC_CFG[13:10] = 4 overrides the legacy USB threshold (6 ones): the
; 0xFF byte produces 1 1 1 1 0 1 1 1 1 0 on the wire (a stuff 0 after
; the 4th and after the 8th one, including the trailing drained stuff bit).

.eng 0
.bit_period 8
.codec 0x1004                ; NRZ | USB stuffer | threshold 4 | LSB-first
.map DATA 8
.map CLK  31
.map AUX  31
.map DIN  31
.map CIN  31
.map AIN  31

START:  SHIFT_IMM ., 0xFF
        HALT_IRQ  ., 1
