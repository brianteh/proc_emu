; spi_master_mode1.asm — SPI mode 1 controller, 8-bit full duplex per byte
; Engine 0. BIT_PERIOD = 6 @ 60 MHz -> 10 MHz SCLK (scaled in the test).
;
; spi_master.asm with the clock-phase bits of CODEC_CFG changed and one
; parking step added: [10] CPOL = 0 and [11] CPHA = 1. SCLK idles low
; (CPOL=0) and the data launch that mode 0 puts on the falling edge moves to
; the leading (rising) edge, with the peer sampled on the trailing (falling)
; edge. Bit timing is unchanged: one BIT_PERIOD per bit, the sample half a
; bit after the launch, and the shift still completes at
; issue+CNT*BIT_PERIOD.  MSB-first.  CS lives on the AUX slot.
;
; CPOL=0 is NOT the released level of the pin. The engine defines no idle
; level for a released CLK slot (it only drops drv_clk_oe, src/pe_engine.v
; release_pins), and this project's convention is released = HIGH (a
; pull-up on the wire: verif/top/test_emu.py defaults EMU_EXT_IN to 0x1f,
; docs/EXTERNAL_CROSSCHECK.md calls the idle bus "released-high"). So this
; program must park SCLK LOW before CS falls: the first shift would
; otherwise take the line from the released HIGH to CPOL=LOW at its own
; issue tick, which is a falling edge inside an already-active CS window --
; a CPOL=0 peer reads that as the trailing edge of bit 0 and shifts the
; whole frame. Modes 2 and 3 (CPOL=1) need no park on a pulled-up bus,
; because there the idle level IS the released level.
;
; NOT IMPLEMENTED in this program (it is a test vehicle, not a driver):
;   * one byte per CS window - consecutive SHIFT ops are separated by the
;     S_FETCH->S_FETCH2->S_EXEC fetch gap (5-6 cycles), which breaks the
;     half-bit grid; the auto-clock path also disables packet chaining
;     (CODEC_CFG[9]), so a multi-byte transfer needs one CS window per byte;
;   * master only: no CS input, so no multi-slave arbitration;
;   * no clock stretching (CODEC_CFG[8] is a receive feature; it cannot
;     slow a clock this engine generates);
;   * MSB-first only (CODEC_CFG[4] is set here and never toggled);
;   * the clock mode is fixed at load time - CODEC_CFG[11:10] is written
;     once, there is no runtime mode switch and no mode detect from the bus.

.eng 0
.bit_period 6
.codec 0x850             ; [4]=MSB-first, [7:6]=01 auto-clock, [11]=CPHA
.map DATA 8             ; MOSI
.map CLK  9             ; SCLK
.map AUX  10            ; CS
.map DIN  3             ; MISO
.map CIN  31
.map AIN  31

IDLE:   POP_TX   ., 0                             ; wait for a byte
        NOP_DLY  ., 2, TIMER_EXPIRED, [CLK=LOW]   ; park SCLK at CPOL before CS
        NOP_DLY  ., 2, TIMER_EXPIRED, [AUX=LOW]   ; select, one bit of setup
        SHIFT_IO ., 8                             ; MOSI out, MISO in, SCLK auto
        PUSH_RX  .                                ; save the received byte
        NOP_DLY  ., 2, TIMER_EXPIRED, [AUX=HIGH]  ; deselect
        NOP_DLY  IDLE, 0, ALWAYS
