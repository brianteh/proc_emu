; onewire_master.asm — a 1-Wire (Dallas/Maxim) MASTER: reset + presence,
; two host-supplied command bytes, then two 8-bit read slots per byte.
; Engine 0. Single open-drain DATA line (vpin 5 = uio[0]); released = HIGH,
; driving low = dominant.
;
; SEQUENCE
;   1. reset pulse: DATA low for >= 480 us, then release.
;   2. presence window: wait, sample the line once inside 60..240 us,
;      finish draining the window (>= 240 us after the release) so the
;      slave's presence pulse is never talked over.
;   3. for each byte the host queued in the engine TX FIFO: 8 1-Wire
;      write slots, LSB first.  The test queues 0xCC (SKIP ROM) then
;      0xBE (READ SCRATCHPAD); POP_TX's empty case ends the phase, so the
;      host decides how many command bytes go on the wire.
;   4. two 8-bit reads (the DS18B20 scratchpad's temperature LSB and MSB).
;      Each read slot is bit-banged: the master pulls low, releases, and
;      samples at ~10 us; the eight 1-bit samples land in isr[7:0] LSB
;      first (LSB codec), so PUSH_RX hands the host the byte the slave
;      sent, not its mirror.
;   5. HALT.  No presence -> sample the idle line as one byte (0xFF, "no
;      device") and halt, so the host sees a count/flag difference.
;
; TIMING.  BIT_PERIOD is 32 cycles; every delay is expressed in HALF-bit
; units (IMM*BIT_PERIOD/2, docs/ISA.md), i.e. 16 cycles = 0.267 us per unit
; at the 60 MHz ASIC target.  Values measured on the wire at BP=32 by
; verif/top/test_onewire.py (us converted at 60 MHz); the two sample
; instants are computed from the instruction stream, because a sample is
; not a wire edge -- test_onewire_read_slot_sample_window bounds the read
; sample from the other side (a slave that releases a read 0 at ~7 us must
; break every byte), and test_onewire_late_presence_is_not_detected bounds
; the presence sample from above (a pulse that starts at 90 us must be
; missed).
;
;   window                        cycles    us @60MHz   spec
;   reset low                     30758     512.6      >= 480
;   release -> presence sample     3956      65.9      60..240 (1)
;   release -> first slot         14774     246.2      >= 240 (window)
;   write-1 / read slot low         132       2.2      1..15
;   write-0 slot low               3832      63.9      >= 60
;   slot period (fall to fall)   3966-4101 66.1-68.4   60..120 (2)
;   read sample after fall          600      10.0      <= 15 (3)
;   recovery, write-0 -> next fall  138       2.3      >= 1
;   recovery, write-1/read         3969      66.2      >= 1
;
; (1) the sample is a level read at 65.9 us; the presence pulse must still
;     be low then.  (2) 4101 cycles is the byte boundary, which carries the
;     2.1 us inter-byte gap.  (3) 600 cycles = 10.0 us after the falling
;     edge, and it is measured, not only computed: with the bench's slave
;     releasing its read 0 at 597 cycles every 0 reads as a 1, at 600 it
;     reads as a 0 again, so the sample instant is 598..600 cycles.  That is
;     5.0 us below the standard's 15 us limit -- a DS18B20 guarantees a read
;     0 stays low for >= 15 us after the falling edge, so sampling at 10 us
;     is the safe side and buys ~5 us of headroom for a slow slave.
;
; The presence sample at 65.9 us is a single level read of a legal device's
; pulse: t_PDH <= 60 us and t_PDL >= 60 us, so a compliant pulse is low from
; [60, 120] us at the earliest and [60, 150] at the latest -- 5.9 us of
; margin against the earliest legal start.  A device that asserts LATER than
; 65.9 us (out of t_PDH spec, or a slow RC edge) is reported as "no device";
; test_onewire_late_presence_is_not_detected runs exactly that case.  Making
; detection pulse-based instead of single-sample needs WAIT_COND DATA_IN_0
; (watchdog is IMM*BIT_PERIOD/2 <= 68 us at BP=32, so ~4 chained).
;
; PIN CLASS.  1-Wire needs an open-drain DATA line, and the class is a
; HOST register (PIN_CLASS, 0x0C), not a program field: the `.pin_class`
; directive below only records the requirement in the build config.  The
; harness must write 0x0C = 0x20 (bit 5 = vpin 5) before the engine runs,
; or "drive high" becomes a push-pull high and every release fights the
; slave's pull-down.  verif/top/test_onewire.py does that and asserts the
; readback.
;
; NOT IMPLEMENTED: search ROM (0xF0), MATCH ROM / multi-drop addressing,
; parasitic power, overdrive speed, CRC-8 (the scratchpad's 9th byte).
; See docs/ONEWIRE.md.

.eng 0
.bit_period 32             ; 533 ns per bit period; a delay unit is 267 ns
.codec 0x000               ; NRZ, LSB-first (CODEC_CFG[4]=0)
.pin_class 0x20            ; vpin 5 open-drain (host writes 0x0C = 0x20)
.map DATA 5                ; 1-Wire DATA (open drain) = uio[0]
.map DIN  5                ; reads its own line back
.map CLK  31
.map CIN  31
.map AUX  31
.map AIN  31

        ; ---- idle: line released, settle
        ; SET_PINS IMM is {AUX lvl, AUX oe, CLK lvl, CLK oe, DATA lvl, DATA oe}
        ; per slot, NOT the side-set action code: 0x02 drives DATA low,
        ; 0x03 drives it high, which on an open-drain pin is a release.
START:  SET_PINS  ., 0x03               ; DATA released (open-drain high)
        NOP_DLY   ., 8, TIMER_EXPIRED   ; 2.1 us idle
        ; ---- reset pulse
        SET_PINS  ., 0x02               ; DATA low: the reset pulse starts
        LOAD_CNT  ., 8
RSTL:   NOP_DLY   ., 240, TIMER_EXPIRED ; 8 x 64.0 us = 512.6 us low
        DEC_JNZ   RSTL, 0, ALWAYS
        SET_PINS  ., 0x03               ; release: presence window opens
        ; ---- presence: one sample inside 60..240 us of the release
        NOP_DLY   ., 247, TIMER_EXPIRED ; 65.9 us
        SHIFT_IN  ., 1                  ; sample: isr[7] (1 = nobody home)
        BR_BIT    NODEV, 0x67           ; ISR bit 7 == 1 -> no device
        NOP_DLY   ., 225, TIMER_EXPIRED ; drain the window: 3 x 60 us,
        NOP_DLY   ., 225, TIMER_EXPIRED ; so the first slot starts at
        NOP_DLY   ., 225, TIMER_EXPIRED ; 246 us, after the 240 us window
        ; ---- command bytes: 8 write slots each, LSB first
WBYTE:  POP_TX    RDONE, 1, NEVER       ; byte -> OSR, or reads when empty
        LOAD_CNT  ., 8
WBIT:   BR_BIT    W1, 0x40              ; OSR bit 0 == 1 -> write-1 slot
        ; write 0: low for the whole slot (~64 us), then release
        SET_PINS  ., 0x02               ; slot starts: DATA falls
        NOP_DLY   ., 8, TIMER_EXPIRED   ; 2.1 us
        SHIFT_OUT ., 1                  ; drive the 0, shift the OSR
        NOP_DLY   ., 231, TIMER_EXPIRED ; hold low to 63.9 us
        SET_PINS  ., 0x03               ; release: recovery until the next slot
        NOP_DLY   ., 8, TIMER_EXPIRED   ; 2.3 us of recovery
        DEC_JNZ   WBIT, 0, ALWAYS
        NOP_DLY   WBEND, 8, TIMER_EXPIRED
        ; write 1: low at the start of the slot, then released (~64 us high)
W1:     SET_PINS  ., 0x02               ; slot starts: DATA falls
        NOP_DLY   ., 8, TIMER_EXPIRED   ; 2.1 us low (spec: 1..15 us)
        SHIFT_OUT ., 1                  ; release the 1, shift the OSR
        NOP_DLY   ., 239, TIMER_EXPIRED ; high to the next slot at 66.1 us
        DEC_JNZ   WBIT, 0, ALWAYS
WBEND:  NOP_DLY   WBYTE, 8, TIMER_EXPIRED ; inter-byte gap, next byte
        ; ---- read: 2 bytes, one bit-banged slot per bit, LSB first
RDONE:  LOAD_CNT  ., 8
RB1:    SET_PINS  ., 0x02               ; slot starts: DATA falls
        NOP_DLY   ., 8, TIMER_EXPIRED   ; 2.1 us low
        SET_PINS  ., 0x03               ; release: the slave drives the bit
        NOP_DLY   ., 29, TIMER_EXPIRED  ; +7.7 us -> sample at 10.0 us
        SHIFT_IN  ., 1                  ; sample (isr[7], shifted down)
        NOP_DLY   ., 210, TIMER_EXPIRED ; fill the slot to 66.1 us
        DEC_JNZ   RB1, 0, ALWAYS
        PUSH_RX   .                     ; byte 0 -> host RX FIFO
        LOAD_CNT  ., 8
RB2:    SET_PINS  ., 0x02
        NOP_DLY   ., 8, TIMER_EXPIRED
        SET_PINS  ., 0x03
        NOP_DLY   ., 29, TIMER_EXPIRED  ; same sample instant as RB1
        SHIFT_IN  ., 1
        NOP_DLY   ., 210, TIMER_EXPIRED
        DEC_JNZ   RB2, 0, ALWAYS
        PUSH_RX   .                     ; byte 1 -> host RX FIFO
        HALT_IRQ  ., 1
        ; ---- no presence: one byte off the idle line (0xFF) and stop
NODEV:  SHIFT_IN  ., 8                  ; 8 samples of a released line
        PUSH_RX   .                     ; 0xFF = "no device answered"
        HALT_IRQ  ., 1
