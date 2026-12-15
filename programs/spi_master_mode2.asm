; spi_master_mode2.asm — SPI mode 2 master (CPOL=1, CPHA=0)
;
; Software-clocked 8-bit full duplex, MSB first. SCLK idles high. MOSI is
; presented before the leading/falling edge; MISO is sampled on the
; leading/falling edge and the trailing/rising edge changes MOSI.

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
        SHIFT_OUT ., 1, ALWAYS             ; bit 7 set up while SCLK high
        NOP_DLY   ., 1, TIMER_EXPIRED
        LOAD_CNT ., 8
LOOP:   SHIFT_IN  ., 1, ALWAYS, [CLK=LOW]  ; leading/falling: sample MISO
        NOP_DLY   ., 1, TIMER_EXPIRED
        SHIFT_OUT ., 1, ALWAYS, [CLK=HIGH] ; trailing/rising: next MOSI bit
        NOP_DLY   ., 1, TIMER_EXPIRED
        DEC_JNZ   LOOP, 0, ALWAYS
        PUSH_RX   .
        NOP_DLY   ., 1, TIMER_EXPIRED, [AUX=HIGH]
        NOP_DLY   IDLE, 0, ALWAYS
