; spi_master_mode2.asm — SPI mode 2 controller, 8-bit full duplex per byte
; Engine 0. BIT_PERIOD = 6 @ 60 MHz -> 10 MHz SCLK (scaled in the test).
;
; spi_master.asm with CODEC_CFG[10] CPOL = 1 and [11] CPHA = 0: SCLK idles
; HIGH, the leading edge is the falling one (the peer is sampled there, as
; in mode 0) and MOSI is launched on the trailing (rising) edge. Bit timing
; is mode 0's: one BIT_PERIOD per bit, launch -> sample = half a bit,
; completion at issue+CNT*BIT_PERIOD.  MSB-first.  CS lives on the AUX slot.
;
; No pre-CS clock park. The engine defines no idle level for a released CLK
; slot (it only drops drv_clk_oe, src/pe_engine.v release_pins), and this
; project's convention is released = HIGH (a pull-up on the wire:
; verif/top/test_emu.py defaults EMU_EXT_IN to 0x1f, docs/EXTERNAL_CROSSCHECK.md
; calls the idle bus "released-high"). CPOL=1 is that released level, so the
; line already sits at the mode's idle level before CS falls and the shift's
; issue tick (which drives SCLK to CPOL) changes nothing. A CPOL=0 program on
; the same bus is the one that needs a park - see spi_master_mode1.asm.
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
.codec 0x450             ; [4]=MSB-first, [7:6]=01 auto-clock, [10]=CPOL
.map DATA 8             ; MOSI
.map CLK  9             ; SCLK
.map AUX  10            ; CS
.map DIN  3             ; MISO
.map CIN  31
.map AIN  31

IDLE:   POP_TX   ., 0                             ; wait for a byte
        NOP_DLY  ., 2, TIMER_EXPIRED, [AUX=LOW]   ; select, one bit of setup
        SHIFT_IO ., 8                             ; MOSI out, MISO in, SCLK auto
        PUSH_RX  .                                ; save the received byte
        NOP_DLY  ., 2, TIMER_EXPIRED, [AUX=HIGH]  ; deselect
        NOP_DLY  IDLE, 0, ALWAYS
