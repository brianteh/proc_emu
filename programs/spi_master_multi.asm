; spi_master_multi.asm — SPI mode 0 controller, FOUR bytes in ONE CS window
; Engine 0. BIT_PERIOD = 6 @ 60 MHz -> ~10 MHz SCLK at the target (scaled in
; the tests). The same auto-clock half-bit grid as spi_master.asm, but with
; packet chaining (CODEC_CFG[9], `.chain 1`) so CS stays low for the whole
; frame.
;
; The frame is a register read: byte 0 is the command/address, bytes 1..3
; are the three bytes the target shifts back on MISO. The master receives
; those three (plus the status byte the target drives during the command) in
; ISR lanes 3..0 — the MSB-first funnel shifts the whole 32-bit ISR, so four
; 8-bit shifts in a row land as byte0 in [31:24] .. byte3 in [7:0], the
; documented multi-byte receive convention. PUSH_RX then drains the lanes in
; order, after the frame.
;
; What chaining buys here is the FRAME, not just the clock: with four
; separate SHIFT_IO instructions (spi_master.asm) the frame is 5-6 cycles
; apart per byte and the half-bit grid would break at every instruction
; boundary, so a target that counted SCLK edges across the whole CS window
; would see a stretch between bytes. Chained, byte k+1's first bit lands on
; byte k's completion tick: SCLK rests at CPOL for zero cycles between the
; bytes, no edge is added and none is missing (16 per byte, 64 per frame).
;
; The DATA side of the chain: a chained SHIFT_OUT/SHIFT_IO takes its byte
; from the TX FIFO at the hand-over tick, so the OSR does not need a POP_TX
; between bytes — which would be exactly the fetch gap chaining removes. The
; first byte still comes from POP_TX (nothing is chained into the frame).
;
; SCLK is parked at CPOL before CS asserts, as in every CPOL=0 program in
; the tree: the issue tick of SHIFT_IO drives SCLK to CPOL, so a program that
; leaves it released high puts a falling edge inside an already-selected
; window.

.eng 0
.bit_period 6
.codec 0x50              ; [4]=MSB-first, [7:6]=01 auto-clock
.chain 1                 ; CODEC_CFG[9]: four bytes, one CS window
.map DATA 8              ; MOSI
.map CLK  9              ; SCLK
.map AUX  10             ; CS
.map DIN  3              ; MISO
.map CIN  31
.map AIN  31

IDLE:   POP_TX   ., 0                             ; first byte of the frame
        NOP_DLY  ., 2, TIMER_EXPIRED, [CLK=LOW]          ; park SCLK at CPOL (0)
        NOP_DLY  ., 2, TIMER_EXPIRED, [CLK=LOW, AUX=LOW] ; select; clock parked
        SHIFT_IO ., 8                            ; byte 0: command (OSR)
        SHIFT_IO ., 8                            ; byte 1: chained, FIFO -> OSR
        SHIFT_IO ., 8                            ; byte 2
        SHIFT_IO ., 8                            ; byte 3; ISR holds all four
        PUSH_RX  ., 3                            ; received byte 0 (status)
        PUSH_RX  ., 2                            ; received byte 1 (register)
        PUSH_RX  ., 1                            ; received byte 2
        PUSH_RX  .                               ; received byte 3 (lane 0)
        NOP_DLY  ., 2, TIMER_EXPIRED, [AUX=HIGH] ; deselect, clock still parked
        NOP_DLY  IDLE, 0, ALWAYS
