; spi_slave.asm — SPI mode-0 slave (receive only), bit-banged on the
; external master's clock.
;
; The engine is NOT the clock owner here: SCLK and CS are inputs (CIN, AIN)
; and every bit is taken by waiting for the master's rising edge and issuing
; SHIFT_IN ., 1 (sample-and-shift). That is the only way to receive on an
; external clock — the SHIFT_IN/SHIFT_OUT bit period is self-timed.
;
; Wiring (vpins): MOSI on DIN, SCLK on CIN, CS on AIN. MISO is not driven
; in this example (SET_PINS releases every slot), so the master simply reads
; whatever its MISO line idles at.
;
; Timing envelope: each edge costs ~3-4 cycles of synchroniser + WAIT_COND
; latency, so the half period must be comfortably longer than that. 1 MHz
; SCLK (30 cycles half at 60 MHz) has wide margin; a few MHz is the ceiling.
.eng 0
.bit_period 16
.codec 0x10              ; [4]=MSB-first; no auto-clock (external clock)
.map DATA 5              ; MISO (not driven here)
.map CLK  31
.map AUX  31
.map DIN  3              ; MOSI
.map CIN  4              ; SCLK from the master
.map AIN  2              ; CS, active low

SETUP:   SET_PINS  ., 0x00                 ; release every slot (pure input)
WAIT_CS: WAIT_COND ., 0, AUX_IN_0          ; frame starts (CS low)
BIT7:    WAIT_COND ., 0, CLK_RISE
         SHIFT_IN  ., 1
BIT6:    WAIT_COND ., 0, CLK_RISE
         SHIFT_IN  ., 1
BIT5:    WAIT_COND ., 0, CLK_RISE
         SHIFT_IN  ., 1
BIT4:    WAIT_COND ., 0, CLK_RISE
         SHIFT_IN  ., 1
BIT3:    WAIT_COND ., 0, CLK_RISE
         SHIFT_IN  ., 1
BIT2:    WAIT_COND ., 0, CLK_RISE
         SHIFT_IN  ., 1
BIT1:    WAIT_COND ., 0, CLK_RISE
         SHIFT_IN  ., 1
BIT0:    WAIT_COND ., 0, CLK_RISE
         SHIFT_IN  ., 1
         PUSH_RX   .                       ; ISR[7:0] -> RX FIFO (bridge source)
         WAIT_COND ., 0, AUX_IN_1          ; frame ends (CS high)
         NOP_DLY   WAIT_CS, 0, ALWAYS
