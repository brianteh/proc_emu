; spi_master_mode1.asm — SPI mode 1 master (CPOL=0, CPHA=1)
;
; Software-clocked 8-bit full duplex, MSB first. SCLK idles low. On the
; leading/rising edge MOSI changes and the slave presents MISO; on the
; trailing/falling edge MISO is sampled. BIT_PERIOD=16 gives 8-cycle halves.

.eng 0
.bit_period 16
.codec 0x10              ; [4]=MSB-first, no auto-clock
.map DATA 8              ; MOSI
.map CLK  9              ; SCLK
.map AUX  10             ; CS
.map DIN  3              ; MISO
.map CIN  31
.map AIN  31

START:  SET_PINS ., 0x3A                  ; DATA oe, CLK low/oe, CS high/oe
IDLE:   POP_TX   ., 0                     ; wait for a byte
        NOP_DLY  ., 2, TIMER_EXPIRED, [AUX=LOW]
        LOAD_CNT ., 8
LOOP:   SHIFT_OUT ., 1, ALWAYS, [CLK=HIGH] ; leading edge: MOSI next bit
        NOP_DLY   ., 1, TIMER_EXPIRED     ; half bit high
        SHIFT_IN  ., 1, ALWAYS, [CLK=LOW]  ; trailing edge: sample MISO
        NOP_DLY   ., 1, TIMER_EXPIRED     ; half bit low
        DEC_JNZ   LOOP, 0, ALWAYS
        PUSH_RX   .
        NOP_DLY   ., 1, TIMER_EXPIRED, [AUX=HIGH]
        NOP_DLY   IDLE, 0, ALWAYS
