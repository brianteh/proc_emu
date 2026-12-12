; madeup_extclk_rx.asm — made-up externally-clocked capture "E5".
;
; The far end owns the clock. It runs at its own rate (the test drives
; 6 cycles/bit) while this engine's BIT_PERIOD is deliberately set to 16,
; i.e. a 2.7x mismatch. The program waits for each externally generated
; rising edge and samples the data line immediately, so the capture is
; rate-independent: the edge wait, not BIT_PERIOD, decides when a bit is
; taken. Eight bits make a full byte, so the ISR is replaced every frame.
;
; Assistive primitives used: WAIT_COND with an input-clock edge condition
; (CLK_RISE on the CIN pin), SHIFT_IN 1 as a single-bit sample-and-shift,
; MSB-first CODEC, PUSH_RX.
.eng 1
.bit_period 16
.codec 0x10              ; [4]=MSB-first, no auto-clock (the far end clocks)
.map DATA 31
.map CLK  31
.map AUX  31
.map DIN  3              ; data from the far end
.map CIN  4              ; the far end's clock
.map AIN  31

FRAME:  WAIT_COND ., 0, CLK_RISE
        SHIFT_IN  ., 1
        WAIT_COND ., 0, CLK_RISE
        SHIFT_IN  ., 1
        WAIT_COND ., 0, CLK_RISE
        SHIFT_IN  ., 1
        WAIT_COND ., 0, CLK_RISE
        SHIFT_IN  ., 1
        WAIT_COND ., 0, CLK_RISE
        SHIFT_IN  ., 1
        WAIT_COND ., 0, CLK_RISE
        SHIFT_IN  ., 1
        WAIT_COND ., 0, CLK_RISE
        SHIFT_IN  ., 1
        WAIT_COND ., 0, CLK_RISE
        SHIFT_IN  ., 1
        PUSH_RX   .                    ; ISR[7:0] -> RX FIFO
        NOP_DLY   FRAME, 0, ALWAYS
