; match_lane_probe.asm — MATCH on ISR byte lane 1 (IMM[2:1]=1).
; Receives two 8-bit frames; after the second SHIFT_IN the first byte sits in
; ISR[15:8].  MATCH imm=2 (source ISR, lane 1) compares that byte.
.eng 0
.bit_period 64
.codec 0x10             ; MSB-first funnel: previous byte shifts into lane 1
.map DATA 13
.map CLK  31
.map AUX  31
.map DIN  3
.map CIN  31
.map AIN  31

IDLE:   WAIT_COND ., 0, DATA_FALL
        NOP_DLY  ., 1, TIMER_EXPIRED
        NOP_DLY  ., 2, TIMER_EXPIRED
        SHIFT_IN ., 8
        WAIT_COND ., 0, DATA_FALL
        NOP_DLY  ., 1, TIMER_EXPIRED
        NOP_DLY  ., 2, TIMER_EXPIRED
        SHIFT_IN ., 8
        MATCH    HIT, 2              ; ISR lane 1 (previous frame)
        SET_PINS NEXT, 0x02          ; no match: DATA low
HIT:    SET_PINS NEXT, 0x03          ; match: DATA high
NEXT:   NOP_DLY  IDLE, 0, ALWAYS
