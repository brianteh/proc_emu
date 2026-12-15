; spi_master_mode0.asm — SPI mode 0 master (CPOL=0, CPHA=0)
;
; Reference copy of the stock auto-clock mode-0 master: SCLK idles low,
; MOSI changes on the leading/falling edge, MISO is sampled on the
; trailing/rising edge. 8-bit full duplex, MSB first, CS on AUX.

.eng 0
.bit_period 6
.codec 0x50              ; [4]=MSB-first, [7:6]=01 auto-clock
.map DATA 8             ; MOSI
.map CLK  9             ; SCLK
.map AUX  10            ; CS
.map DIN  3             ; MISO
.map CIN  31
.map AIN  31

IDLE:   POP_TX   ., 0                             ; wait for a byte
        NOP_DLY  ., 2, TIMER_EXPIRED, [AUX=LOW]  ; select, one bit setup
        SHIFT_IO ., 8                            ; MOSI out, MISO in, SCLK auto
        PUSH_RX  .                               ; save received byte
        NOP_DLY  ., 2, TIMER_EXPIRED, [AUX=HIGH] ; deselect
        NOP_DLY  IDLE, 0, ALWAYS
