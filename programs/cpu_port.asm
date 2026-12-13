; cpu_port.asm — the CPU's own byte port, on engine pins, FULL DUPLEX.
;
; The host SPI register bus costs 5 bytes of wire per payload byte (address +
; 4 data), so it is a control path, not a data path: ~94 kB/s per direction
; once the CPU polls TX_STATUS.  This program gives the CPU a plain mode-0
; SPI slave on engine pins instead -- 8 wire bits per byte, clocked by the
; CPU -- and a READY output so the CPU can pace itself:
;
;   CPU_CLK  -> CIN     CPU_MOSI -> DIN     CPU_MISO <- DATA
;   CPU_CS   -> AIN     READY    <- AUX     (high = the chip has FIFO room)
;
; Both directions are the spi_slave_io pattern on one engine: MISO is
; presented by SHIFT_OUT ., 1 (MSB-first, so osr[31] then shift) issued
; after the sample it follows, and the sample is SHIFT_IN ., 1 on the
; master's rising edge.  The CPU sees an ordinary SPI mode-0 slave, so any
; MCU's SPI master drives it; READY is a GPIO input on the CPU side.
;
; Engine budget: one engine for the CPU port leaves two for the wire, which
; is exactly what a bidirectional link needs (TX engine + RX engine).  The
; bridge then routes CPU->wire and wire->CPU, both live at once.
;
; READY is a PER-FRAME signal, not a live one.  The engine has no
; conditional side-set, so the level is computed once, after PUSH_RX and
; before CS is released, and it is then held while the program waits for the
; next CS.  Consequences, all deliberate:
;   * the CPU must read READY after the previous frame, before it asserts CS
;     again -- which is exactly when a master looks at a ready line;
;   * draining the FIFO through the HOST bus does NOT update READY until one
;     more frame completes, because the engine never sees the host pop;
;   * one frame of slack: a byte may start after the FIFO became full.  With
;     an 8-deep FIFO and a wire several times slower than this port, that
;     slack is never reached in practice.
;
; OVR (the CLK drive slot, vpin 14) makes the drop VISIBLE, without RTL.
; sticky_rxovr exists inside the engine but pe_top leaves st_ro0/1/2
; unconnected, so nothing outside the core can see it; and the third engine
; cannot help either -- engines share only bytes through the bridge, and an
; overflow happens exactly when that byte path is blocked.  So the port
; drives the FIFO state out on a pin instead: OVR high with READY low means
; "the RX FIFO was full at the end of the last frame, so a byte was (or is
; about to be) dropped".  Non-sticky by construction: it clears by itself as
; soon as a frame ends with room.  Cost is two SET_PINS immediates, no
; instructions, so the bit loop is untouched.
;
; ABORT / RESYNC.  Every per-bit wait carries a watchdog (IMM=255, counted in
; HALF-BIT units: IMM x BIT_PERIOD / 2 = 510 cycles at BIT_PERIOD=4).  A CPU
; that stops clocking or releases CS mid-byte is abandoned without a
; PUSH_RX -- no false byte -- and the port waits for CS high before
; re-arming.  The floor that implies: a bit slower than 60 MHz / 510 is
; treated as a stall, and an aborted frame needs CS high for longer than
; that before the next one.
;
; Timing: one bit costs WAIT_COND (~3) + SHIFT_IN (BIT_PERIOD) + SHIFT_OUT
; (BIT_PERIOD) = ~11 cycles at BIT_PERIOD=4, so the CPU's half period must
; exceed ~11 cycles: 3.75 MHz (HALF=8) has margin, and 5 MHz (HALF=6) is
; marginal.  Eight bits per byte at 16 cycles/bit is ~469 kB/s per
; direction, against ~94 kB/s for the host register bus.
.eng 0
.bit_period 4
.codec 0x10              ; [4]=MSB-first; no auto-clock (CPU owns the clock)
.map DATA 5              ; CPU_MISO
.map CLK  14             ; OVR (uo_out[3]): RX FIFO full as of the last frame
.map AUX  13             ; READY (uo_out[2], output-only)
.map DIN  1              ; CPU_MOSI
.map CIN  0              ; CPU_CLK
.map AIN  2              ; CPU_CS, active low

START:   SET_PINS  LOOP, 0x38              ; released, READY high, OVR low
LOOP:    WAIT_COND ., 0, AUX_IN_0          ; CPU asserts CS
         POP_TX    IDLE_TX, 1, NEVER       ; byte for the CPU, or 0xFF
         SHIFT_OUT ., 1                    ; MISO bit 7
BIT7:    WAIT_COND RESYNC, 255, CLK_RISE
         SHIFT_IN  ., 1                    ; sample MOSI bit 7
         SHIFT_OUT ., 1                    ; MISO bit 6
BIT6:    WAIT_COND RESYNC, 255, CLK_RISE
         SHIFT_IN  ., 1
         SHIFT_OUT ., 1
BIT5:    WAIT_COND RESYNC, 255, CLK_RISE
         SHIFT_IN  ., 1
         SHIFT_OUT ., 1
BIT4:    WAIT_COND RESYNC, 255, CLK_RISE
         SHIFT_IN  ., 1
         SHIFT_OUT ., 1
BIT3:    WAIT_COND RESYNC, 255, CLK_RISE
         SHIFT_IN  ., 1
         SHIFT_OUT ., 1
BIT2:    WAIT_COND RESYNC, 255, CLK_RISE
         SHIFT_IN  ., 1
         SHIFT_OUT ., 1
BIT1:    WAIT_COND RESYNC, 255, CLK_RISE
         SHIFT_IN  ., 1
         SHIFT_OUT ., 1                    ; MISO bit 0
BIT0:    WAIT_COND RESYNC, 255, CLK_RISE
         SHIFT_IN  ., 1                    ; sample MOSI bit 0
DONE:    PUSH_RX   .                       ; MOSI byte -> RX FIFO (bridge source)
RDY_SEL: NOP_DLY   RDY_LO, 0, RX_FULL      ; full -> READY low, OVR high
         WAIT_COND RDY_HI, 0, AUX_IN_1     ; frame ends
RDY_HI:  SET_PINS  LOOP, 0x38              ; release MISO, READY high, OVR low
RDY_LO:  WAIT_COND ., 0, AUX_IN_1
         SET_PINS  LOOP, 0x2C              ; release MISO, READY low, OVR high

; Nothing queued for the CPU: clock the frame in anyway, MISO held high.
IDLE_TX: WAIT_COND ., 0, AUX_IN_0, [DATA=HIGH]
I7:      WAIT_COND RESYNC, 255, CLK_RISE, [DATA=HIGH]
         SHIFT_IN  ., 1
I6:      WAIT_COND RESYNC, 255, CLK_RISE, [DATA=HIGH]
         SHIFT_IN  ., 1
I5:      WAIT_COND RESYNC, 255, CLK_RISE, [DATA=HIGH]
         SHIFT_IN  ., 1
I4:      WAIT_COND RESYNC, 255, CLK_RISE, [DATA=HIGH]
         SHIFT_IN  ., 1
I3:      WAIT_COND RESYNC, 255, CLK_RISE, [DATA=HIGH]
         SHIFT_IN  ., 1
I2:      WAIT_COND RESYNC, 255, CLK_RISE, [DATA=HIGH]
         SHIFT_IN  ., 1
I1:      WAIT_COND RESYNC, 255, CLK_RISE, [DATA=HIGH]
         SHIFT_IN  ., 1
I0:      WAIT_COND RESYNC, 255, CLK_RISE, [DATA=HIGH]
         SHIFT_IN  ., 1
         NOP_DLY   DONE, 0, ALWAYS

; A frame stalled under the watchdog: abandon it (no PUSH_RX), release MISO,
; hold READY low, wait for CS high, then re-evaluate READY and re-arm.
RESYNC:  SET_PINS  ., 0x2C
         WAIT_COND ., 0, AUX_IN_1
         NOP_DLY   RDY_SEL, 0, ALWAYS
