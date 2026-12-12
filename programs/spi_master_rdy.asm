; spi_master_rdy.asm — SPI mode 0 master that honours a ready line.
;
; The SPI framing is exactly the stock spi_master.asm: auto-clock mode 0,
; MSB first, CS on AUX, 8-bit full duplex per byte. The only addition is the
; WAIT_COND on the third input slot (AIN, mapped to the consumer's READY
; pin) before each transaction. If the consumer is not ready the master does
; not start the clock — it waits, so its RX FIFO never fills.
;
; Remember the COND name follows the INPUT SLOT: a pin mapped through AIN is
; read with AUX_IN_1.
.eng 0
.bit_period 6
.codec 0x50              ; [4]=MSB-first, [7:6]=01 auto-clock
.map DATA 8              ; MOSI
.map CLK  9              ; SCLK
.map AUX  10             ; CS
.map DIN  3              ; MISO
.map CIN  31
.map AIN  11             ; READY from the consumer

IDLE:   WAIT_COND ., 0, AUX_IN_1                  ; consumer ready?
        POP_TX   ., 0                             ; next byte
        NOP_DLY  ., 2, TIMER_EXPIRED, [AUX=LOW]   ; select
        SHIFT_IO ., 8                             ; MOSI out, MISO in, SCLK auto
        PUSH_RX  .                                ; captured byte -> RX FIFO
        NOP_DLY  ., 2, TIMER_EXPIRED, [AUX=HIGH]  ; deselect
        NOP_DLY  IDLE, 0, ALWAYS
