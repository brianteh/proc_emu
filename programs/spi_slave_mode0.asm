; spi_slave_mode0.asm — SPI mode 0 slave (CPOL=0, CPHA=0), receive path
;
; Compact loop form of spi_slave.asm: sample MOSI on SCLK rising edges.
; CS on AIN (active low), MOSI on DIN, SCLK on CIN. Watchdog abandons a
; stalled frame without pushing a false byte.

.eng 0
.bit_period 16
.codec 0x10              ; MSB-first, external clock
.map DATA 5
.map CLK  31
.map AUX  31
.map DIN  3
.map CIN  4
.map AIN  2

START:  SET_PINS ., 0x00
WAIT_CS: WAIT_COND ., 0, AUX_IN_0
        LOAD_CNT   ., 8
LOOP:   WAIT_COND  RESYNC, 255, CLK_RISE
        SHIFT_IN   ., 1
        DEC_JNZ    LOOP, 0, ALWAYS
        PUSH_RX    .
        WAIT_COND  ., 0, AUX_IN_1
        NOP_DLY    WAIT_CS, 0, ALWAYS
RESYNC: SET_PINS ., 0x00
        WAIT_COND  ., 0, AUX_IN_1
        NOP_DLY    WAIT_CS, 0, ALWAYS
