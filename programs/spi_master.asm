; spi_master.asm — SPI mode 0 controller, 8-bit full duplex per byte
; Engine 0. BIT_PERIOD = 6 @ 60 MHz -> 10 MHz SCLK (scaled in the test).
;
; Auto-clock (CODEC_CFG[7:6]) gives mode-0 timing per bit: MOSI changes at
; the falling edge (bit start), the peer is sampled at the rising edge
; (bit mid). MSB-first. CS lives on the AUX slot.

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
        NOP_DLY  ., 2, TIMER_EXPIRED, [AUX=LOW]  ; select, one bit of setup
        SHIFT_IO ., 8                            ; MOSI out, MISO in, SCLK auto
        PUSH_RX  .                               ; save the received byte
        NOP_DLY  ., 2, TIMER_EXPIRED, [AUX=HIGH] ; deselect
        NOP_DLY  IDLE, 0, ALWAYS
