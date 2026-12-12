; spi_master_paced.asm — SPI mode 0 master that paces on its own RX FIFO.
;
; Stage-0 flow control, no RTL change. When this engine feeds a slower
; protocol through the bridge, its RX FIFO (which the bridge drains) is the
; only buffer on the producing side. Starting a transaction while that FIFO
; is full overflows it and sets sticky_rxovr; this program checks RX_FULL
; first, so it simply stops clocking until the bridge has made room. The
; peer sees longer CS gaps instead of lost bytes.
;
; Engine 0. BIT_PERIOD = 6 @ 60 MHz -> 10 MHz SCLK (scaled in tests).
.eng 0
.bit_period 6
.codec 0x50              ; [4]=MSB-first, [7:6]=01 auto-clock
.map DATA 8              ; MOSI
.map CLK  9              ; SCLK
.map AUX  10             ; CS, idles high
.map DIN  3              ; MISO
.map CIN  31
.map AIN  31

; Wait until the RX FIFO has room: a transaction would have nowhere to put
; the received byte. WAIT_COND stalls without shifting or clocking.
IDLE:   WAIT_COND ., 0, RX_NOT_FULL
        POP_TX   ., 0                            ; wait for a byte to send
        NOP_DLY  ., 2, TIMER_EXPIRED, [AUX=LOW]  ; select, one bit of setup
        SHIFT_IO ., 8                            ; MOSI out, MISO in, SCLK auto
        PUSH_RX  .                               ; save the received byte
        NOP_DLY  ., 2, TIMER_EXPIRED, [AUX=HIGH, CLK=LOW] ; deselect, park SCLK low
        NOP_DLY  IDLE, 0, ALWAYS
