; manchester_pair.asm — Manchester TX with CODEC_CFG[14] PAIR_EN
;
; Engine 0. Exercises tx_drive_bit's pair-mode complement in both halves of
; a Manchester bit: the mid-bit tick drives DATA to man_bit and must also
; update CLK (D-) to its complement. One TX byte from the FIFO, then halt.

.eng 0
.bit_period 8
.codec 0x4012                ; PAIR_EN | Manchester TX (2) | MSB-first
.map DATA 8
.map CLK  9
.map AUX  31
.map DIN  31
.map CIN  31
.map AIN  31

START:  POP_TX    ., 0
        SHIFT_OUT ., 8
        NOP_DLY   ., 2, TIMER_EXPIRED
IDLE:   HALT_IRQ  ., 1
