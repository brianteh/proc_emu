; madeup_sync5_gen_paced.asm — line-rate S5 producer with Stage-0 pacing.
;
; Same as madeup_sync5_gen.asm but parks while its RX FIFO is full. The
; bridge drains RX into the consumer's TX FIFO; when the consumer is slower
; the bridge stops, RX fills, and this program waits instead of shifting a
; byte it could not store. A sustained rate mismatch then shows up as a
; longer wall-clock time, not as lost bytes.
.eng 0
.bit_period 8
.codec 0x50              ; [4]=MSB-first, [7:6]=01 auto-clock
.map DATA 31
.map CLK  9
.map AUX  31
.map DIN  3
.map CIN  31
.map AIN  31

LOOP:   WAIT_COND ., 0, RX_NOT_FULL
        SHIFT_IN ., 5
        PUSH_RX  .
        NOP_DLY  LOOP, 0, ALWAYS
