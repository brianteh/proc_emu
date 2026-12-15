; spi_master_mode3.asm — SPI mode 3 master (CPOL=1, CPHA=1)
;
; Software-clocked 8-bit full duplex, MSB first. SCLK idles high. On the
; leading/falling edge MOSI changes and the slave presents MISO; on the
; trailing/rising edge MISO is sampled.

.eng 0
.bit_period 16
.codec 0x10              ; [4]=MSB-first, no auto-clock
.map DATA 8              ; MOSI
.map CLK  9              ; SCLK
.map AUX  10             ; CS
.map DIN  3              ; MISO
.map CIN  31
.map AIN  31

START:  SET_PINS ., 0x3E                  ; DATA oe, CLK high/oe, CS high/oe
IDLE:   POP_TX   ., 0
        NOP_DLY  ., 2, TIMER_EXPIRED, [AUX=LOW]
        LOAD_CNT ., 8
LOOP:   SHIFT_OUT ., 1, ALWAYS, [CLK=LOW]  ; leading/falling: MOSI next bit
        NOP_DLY   ., 1, TIMER_EXPIRED
        SHIFT_IN  ., 1, ALWAYS, [CLK=HIGH] ; trailing/rising: sample MISO
        NOP_DLY   ., 1, TIMER_EXPIRED
        DEC_JNZ   LOOP, 0, ALWAYS
        PUSH_RX   .
        NOP_DLY   ., 1, TIMER_EXPIRED, [AUX=HIGH]
        NOP_DLY   IDLE, 0, ALWAYS
