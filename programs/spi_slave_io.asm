; spi_slave_io.asm — SPI mode-0 slave, FULL DUPLEX, bit-banged on the
; external master's clock.
;
; The receive half is spi_slave.asm's: SCLK and CS are inputs (CIN, AIN),
; and every bit is taken by waiting for the master's rising edge and
; issuing SHIFT_IN ., 1 (sample-and-shift).  The engine is NOT the clock
; owner, so the SHIFT_IN/SHIFT_OUT bit period is only their completion
; spacing, never a clock the engine generates.
;
; The transmit half is the delta.  MISO is presented by SHIFT_OUT ., 1:
; the codec is MSB-first (CODEC_CFG[4]), so POP_TX loads the byte into
; OSR[31:24] and each call drives osr[31] at its issue cycle and shifts
; left.  Eight calls put out bits 7..0 in order.  The call is issued
; *after* the sample it follows, i.e. ~10 cycles after one rising edge
; and therefore ~20 cycles before the next one: the next bit is stable
; long before the master samples it, which is what mode 0 asks for.
;
; POP_TX is INSIDE the frame (after CS falls), not at the top of the
; loop: a byte that arrived while the previous frame was still on the
; wire must be the one this frame sends, and a POP_TX taken earlier
; would have committed to the idle pattern.  CS-to-first-edge must
; therefore exceed ~4 cycles; every real master gives half a period.
;
; Wiring (vpins): MISO on DATA (driven), MOSI on DIN, SCLK on CIN,
; CS on AIN (active low).  The test maps them to distinct wires.
;
; TX starvation: the frame is clocked in even when the TX FIFO is empty, so a
; byte arriving only in the SPI->UART direction still gets sampled.  POP_TX's
; semantics are the reason the COND field matters here: with a byte available
; the PC follows COND (ALWAYS would take the target), and only the empty case
; uses IMM (IMM=0 stalls, IMM!=0 jumps to the target).  COND=NEVER therefore
; means "continue at PC+1 with the byte, jump to the idle pattern when empty".
; An idle transmitter presents 0xFF (MISO held high) while CS is asserted.
;
; ACK IN BAND.  A master that reads MISO back gets a status byte per frame:
;   * any value other than 0xFF -- the byte was accepted (and is the peer's
;     data byte);
;   * 0xFF -- NOT accepted: either the RX FIFO is full at frame start (the
;     receiver is the slow side) or nothing was queued to send.
; The 0xFF case is one instruction: `NOP_DLY IDLE_TX, 0, RX_FULL` on entry.
; That is the whole ACK mechanism -- no extra pin and no extra wire, and the
; master already captures the returned byte in its own RX FIFO (spi_master's
; SHIFT_IO + PUSH_RX).  The sender learns per frame whether the far end took
; the byte; the *dropped* byte is still gone, so a retry needs the sender to
; keep a copy.  PUSH_RX on a full FIFO is a no-op here (the engine drops it
; and sets its unconnected sticky flag), so IDLE_TX's shared tail is safe.
;
; ABORT / RESYNC.  Every per-bit wait carries a watchdog (IMM=255) whose
; target is RESYNC.  The watchdog is in HALF-BIT units (dly_timed = IMM x
; BIT_PERIOD / 2), so at BIT_PERIOD=8 it is 1020 cycles.  Without it a master
; that stops clocking or raises CS mid-byte parks the lane in WAIT_COND for
; ever with no error, and the next frame resumes at the wrong bit -- silently
; misaligned bytes.  With it, a stalled frame is abandoned (no PUSH_RX, so
; nothing false is queued) and the slave waits for CS high before re-arming.
; Two consequences, both deliberate:
;   * the minimum master clock is one bit per 1020 cycles (about 59 kHz at
;     BP=8), because the slave cannot tell a slow clock from a stalled one;
;   * the abort must leave CS high for more than 1020 cycles before the next
;     frame, or the retry simply continues the old bit count.  A faster
;     re-framing needs a smaller IMM at a correspondingly higher clock floor.
; Where the abort lands on a wait, not on the DONE tail: CS is already high,
; so RESYNC's wait passes and the next CS low starts a clean frame.
;
; Timing envelope: one bit costs WAIT_COND latency (~3) + SHIFT_IN
; (BIT_PERIOD) + SHIFT_OUT (BIT_PERIOD) ~= 20 cycles at BIT_PERIOD=8, so
; the half period must exceed ~20 cycles: 1 MHz SCLK (30 at 60 MHz) has
; margin, and BIT_PERIOD can be lowered to 4 for ~2.5 MHz.
.eng 2
.bit_period 8
.codec 0x10              ; [4]=MSB-first; no auto-clock (external clock)
.map DATA 5              ; MISO (driven)
.map CLK  31
.map AUX  31
.map DIN  3              ; MOSI
.map CIN  4              ; SCLK from the master
.map AIN  2              ; CS, active low

START:   SET_PINS  ., 0x00                 ; release every slot
LOOP:    WAIT_COND ., 0, AUX_IN_0          ; frame starts (CS low)
         NOP_DLY   IDLE_TX, 0, RX_FULL     ; receiver full -> 0xFF = NACK
         POP_TX    IDLE_TX, 1, NEVER       ; nothing queued -> 0xFF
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
DONE:    PUSH_RX   .                       ; ISR[7:0] -> RX FIFO (bridge source)
         WAIT_COND ., 0, AUX_IN_1          ; frame ends (CS high)
         SET_PINS  LOOP, 0x00              ; release MISO, next frame

; TX FIFO empty: clock the frame in anyway, MISO held high for all 8 bits.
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

; A frame stalled under the watchdog: abandon it (no PUSH_RX, so no false
; byte is queued), release MISO, and wait for CS high before re-arming.
RESYNC:  SET_PINS  ., 0x00
         WAIT_COND ., 0, AUX_IN_1
         SET_PINS  LOOP, 0x00
