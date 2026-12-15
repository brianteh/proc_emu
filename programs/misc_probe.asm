; misc_probe.asm — coverage for the otherwise-unused loop/flag opcodes
;
; LOAD_CNT/DEC_JNZ run a 3-iteration loop, then FLAG_SYNC sets, waits for,
; clears and waits for the clear of flag 0 before halting. The cycle-exact
; co-sim compares PC/state every cycle, so a loop or flag bug diverges before
; the final halt.

.eng 0
.bit_period 8
.codec 0x00
.map DATA 31
.map CLK  31
.map AUX  31
.map DIN  31
.map CIN  31
.map AIN  31

START:  LOAD_CNT  ., 3
LOOP:   DEC_JNZ   LOOP, 0, ALWAYS
        FLAG_SYNC ., 0x00       ; set flag 0
        FLAG_SYNC ., 0x10       ; wait until flag 0 is set
        FLAG_SYNC ., 0x08       ; clear flag 0
        FLAG_SYNC ., 0x18       ; wait until flag 0 is clear
        HALT_IRQ  ., 1
