; madeup_sync5_gen_rdy.asm — S5 producer that honours a ready line.
;
; Flow-control variant 2 (the "ready line"), no RTL change: before starting
; a frame it waits for the third input slot (AIN, mapped to the consumer's
; READY pin) to be high. Note the COND name follows the INPUT SLOT, so this
; is AUX_IN_1 even though the pin is mapped through AIN. This is the
; direct-visibility form of flow control — the producer learns about room
; before sending, so its own RX FIFO never fills.
;
; WAIT_COND has no watchdog here (IMM=0): the producer simply parks until
; the consumer is ready. Add a timeout + branch if a lost handshake must be
; recovered.
.eng 0
.bit_period 8
.codec 0x50              ; [4]=MSB-first, [7:6]=01 auto-clock
.map DATA 31
.map CLK  5
.map AUX  31
.map DIN  3
.map CIN  31
.map AIN  10             ; READY from the consumer

LOOP:   WAIT_COND ., 0, AUX_IN_1
        SHIFT_IN  ., 5
        PUSH_RX   .
        NOP_DLY   LOOP, 0, ALWAYS
