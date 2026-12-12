; madeup_sync5.asm — made-up synchronous protocol "S5".
;
; A deliberate variant of a two-wire synchronous link, used to prove the
; engine + golden model agree on a protocol that is neither SPI-with-8-bits
; nor UART:
;   * 5-bit frames (not 8), MSB first
;   * CS on AUX, active low, one bit period of setup/hold
;   * the engine is the clock master (auto-clock), SCLK idles low
;   * full duplex: MOSI comes from the TX FIFO, MISO is captured into the
;     RX FIFO
;
; Assistive primitives used: CODEC auto-clock + MSB-first (.codec 0x50),
; SHIFT_IO (one instruction clocks out N bits and captures N in), AUX
; side-sets, TIMER_EXPIRED delays, PUSH_RX / POP_TX.
;
; Engine 0 by default; the top-level translation test loads it into either
; engine through the host.
.eng 0
.bit_period 8
.codec 0x50              ; [4]=MSB-first, [7:6]=01 auto-clock
.map DATA 8              ; MOSI
.map CLK  9              ; SCLK, driven by the engine
.map AUX  10             ; CS, active low
.map DIN  3              ; MISO
.map CIN  31
.map AIN  31

IDLE:   POP_TX   ., 0                            ; next 5-bit word -> OSR
        NOP_DLY  ., 2, TIMER_EXPIRED, [AUX=LOW]  ; CS assert, one bit setup
        SHIFT_IO ., 5                            ; 5 bits out, 5 bits in, SCLK auto
        NOP_DLY  ., 2, TIMER_EXPIRED, [AUX=HIGH] ; CS release
        PUSH_RX  .                               ; captured 5 bits -> RX FIFO
        NOP_DLY  IDLE, 0, ALWAYS
