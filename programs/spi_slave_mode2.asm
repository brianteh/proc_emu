; spi_slave_mode2.asm — SPI mode 2 slave (CPOL=1, CPHA=0), receive path
;
; SCLK idles high; MOSI is sampled on the leading/falling edge.

.eng 0
.bit_period 16
.codec 0x10
.map DATA 5
.map CLK  31
.map AUX  31
.map DIN  3
.map CIN  4
.map AIN  2

START:  SET_PINS ., 0x00
WAIT_CS: WAIT_COND ., 0, AUX_IN_0
        LOAD_CNT   ., 8
LOOP:   WAIT_COND  RESYNC, 255, CLK_FALL
        SHIFT_IN   ., 1
        DEC_JNZ    LOOP, 0, ALWAYS
        PUSH_RX    .
        WAIT_COND  ., 0, AUX_IN_1
        NOP_DLY    WAIT_CS, 0, ALWAYS
RESYNC: SET_PINS ., 0x00
        WAIT_COND  ., 0, AUX_IN_1
        NOP_DLY    WAIT_CS, 0, ALWAYS
