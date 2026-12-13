; match_probe.asm — the MATCH primitive, self-timed.
;
; Receives one 8-bit frame on DIN the way uart_rx does (start edge, then a
; sample at each bit centre), compares the byte against the masked pattern in
; CFG_MATCH (engine +0x2 = {mask[15:8], pattern[7:0]}) and drives the verdict
; on DATA, holding it until the next frame completes:
;
;   DATA high  the byte matched   (in ISR & mask) == (pattern & mask)
;   DATA low   it did not
;
; The verdict is HELD, not pulsed: the program never releases DATA between
; frames, so a reader can sample it whenever it likes.  The first frame is the
; only one whose verdict has no earlier value to sit on.
;
; The comparison IS the branch condition, exactly as BR_BIT's bit test is;
; "branch when different" is the same instruction with the targets swapped.
; imm[0] selects ISR (0) or OSR (1) as the byte to compare, so a program can
; filter on what it just sent as easily as on what it just received.
;
; This is the primitive that finds a frame boundary in a protocol nobody
; described: with mask = 0x00 it matches everything, with a partial mask it
; matches a field (an address with a wildcard nibble), and with 0xFF it is an
; exact byte compare.
.eng 0
.bit_period 64
.map DATA 13             ; verdict pin (uo_out[2]), held between frames
.map CLK  31
.map AUX  31
.map DIN  3              ; the wire being probed
.map CIN  31
.map AIN  31

IDLE:   WAIT_COND ., 0, DATA_FALL         ; start of a frame (verdict still held)
        NOP_DLY   ., 1, TIMER_EXPIRED     ; half a bit -> middle of start
        NOP_DLY   ., 2, TIMER_EXPIRED     ; a full bit -> 1.5 T
        SHIFT_IN  ., 8                    ; 8 samples at the bit centres
        MATCH     HIT, 0                  ; ISR[7:0] vs {mask, pattern}
        SET_PINS  NEXT, 0x02              ; no match: drive DATA low
HIT:    SET_PINS  NEXT, 0x03              ; match: drive DATA high
NEXT:   NOP_DLY   IDLE, 0, ALWAYS
