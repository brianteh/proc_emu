; madeup_sync5_gen.asm — free-running S5 receiver used as a stress producer.
;
; No POP_TX: this variant only receives (SHIFT_IN 5) and queues the result,
; so it produces one frame every 5 bit periods with no host involvement.
; That makes it a genuine line-rate producer for the sync->sync flow-control
; experiment: the only thing that can slow it down is its own RX FIFO.
;
; CLK is engine-generated (auto-clock), DIN is the data input; there is no
; CS because the sink of this experiment is a separate engine.
.eng 0
.bit_period 8
.codec 0x50              ; [4]=MSB-first, [7:6]=01 auto-clock
.map DATA 31
.map CLK  9
.map AUX  31
.map DIN  3
.map CIN  31
.map AIN  31

LOOP:   SHIFT_IN ., 5
        PUSH_RX  .
        NOP_DLY  LOOP, 0, ALWAYS
