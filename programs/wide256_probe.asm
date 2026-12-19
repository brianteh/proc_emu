; wide256_probe.asm — prove 256-word program store + 8-bit fetch path.
; Executes 70 sequential NOP_DLY words, then drives DATA high and halts.
.eng 0
.bit_period 64
.map DATA 13
.map CLK  31
.map AUX  31
.map DIN  3
.map CIN  31
.map AIN  31

START:  NOP_DLY  ., 0
        NOP_DLY  ., 0
        NOP_DLY  ., 0
        NOP_DLY  ., 0
        NOP_DLY  ., 0
        NOP_DLY  ., 0
        NOP_DLY  ., 0
        NOP_DLY  ., 0
        NOP_DLY  ., 0
        NOP_DLY  ., 0
        NOP_DLY  ., 0
        NOP_DLY  ., 0
        NOP_DLY  ., 0
        NOP_DLY  ., 0
        NOP_DLY  ., 0
        NOP_DLY  ., 0
        NOP_DLY  ., 0
        NOP_DLY  ., 0
        NOP_DLY  ., 0
        NOP_DLY  ., 0
        NOP_DLY  ., 0
        NOP_DLY  ., 0
        NOP_DLY  ., 0
        NOP_DLY  ., 0
        NOP_DLY  ., 0
        NOP_DLY  ., 0
        NOP_DLY  ., 0
        NOP_DLY  ., 0
        NOP_DLY  ., 0
        NOP_DLY  ., 0
        NOP_DLY  ., 0
        NOP_DLY  ., 0
        NOP_DLY  ., 0
        NOP_DLY  ., 0
        NOP_DLY  ., 0
        NOP_DLY  ., 0
        NOP_DLY  ., 0
        NOP_DLY  ., 0
        NOP_DLY  ., 0
        NOP_DLY  ., 0
        NOP_DLY  ., 0
        NOP_DLY  ., 0
        NOP_DLY  ., 0
        NOP_DLY  ., 0
        NOP_DLY  ., 0
        NOP_DLY  ., 0
        NOP_DLY  ., 0
        NOP_DLY  ., 0
        NOP_DLY  ., 0
        NOP_DLY  ., 0
        NOP_DLY  ., 0
        NOP_DLY  ., 0
        NOP_DLY  ., 0
        NOP_DLY  ., 0
        NOP_DLY  ., 0
        NOP_DLY  ., 0
        NOP_DLY  ., 0
        NOP_DLY  ., 0
        NOP_DLY  ., 0
        NOP_DLY  ., 0
        NOP_DLY  ., 0
        NOP_DLY  ., 0
        NOP_DLY  ., 0
        NOP_DLY  ., 0
        NOP_DLY  ., 0
        NOP_DLY  ., 0
        NOP_DLY  ., 0
        NOP_DLY  ., 0
        NOP_DLY  ., 0
        NOP_DLY  ., 0
FAR70:  SET_PINS ., 0x03         ; DATA high + OE, only reached at address 70
        NOP_DLY  FAR70, 0        ; hold the far-address verdict
