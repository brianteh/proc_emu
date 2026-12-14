; can_rx.asm — CAN 2.0A standard data frame receiver (bit-banged, single wire)
; Engine 1. BIT_PERIOD = 1200 @ 60 MHz -> 50 kbit/s. Same wire model as
; programs/can_tx.asm: vpin 5 is open-drain and serves as both output (the ACK
; slot) and input, so DOMINANT = 0 = pulled low, RECESSIVE = 1 = released.
;
; Frame accepted, in order (one BIT_PERIOD per bit, MSB first):
;   SOF 11-bit ID RTR IDE r0 DLC[3:0] data DLC bytes CRC[14:0] CRC delim
;   ACK slot (this program drives it dominant) ACK delim EOF(7) IFS(3)
;
; CODEC_CFG[3:2]=2 selects the CAN destuffer, [4] the MSB-first shifts and
; [5] the DPLL re-anchor. rx_sample_bit (src/pe_engine.v:625-669) drops the
; bit that follows five identical decoded bits and sets sticky_stuff if that
; bit was *not* the complement, and a dropped bit does not decrement the shift
; count (docs/ISA.md F16) — so one SHIFT_IN covers a field of any stuffed
; length and the frame's bit grid is not disturbed by stuffing.
;
; CRC: width 15, poly 0x4599, init 0, feed enabled. Every decoded (unstuffed)
; bit from SOF on feeds the LFSR, and the receiver's CRC check in CAN is
; "clock the received CRC sequence into the same register and expect a known
; residue". Feeding SOF..CRC[14:0] leaves 0x0000, so after one *more* bit it
; leaves crc_step(0, bit). The 16-bit shift below deliberately takes the CRC
; delimiter (always recessive, always fed) as that extra bit, so the residue
; to compare against is crc_step(0,1) = CRC_POLY = 0x4599. Two things fall out
; of that choice:
;   - the shift ends exactly one BIT_PERIOD after the delimiter's own sample
;     whether or not the transmitter inserted a stuff bit between the CRC and
;     the delimiter (that bit is discarded by the destuffer and consumes no
;     sample), so the ACK slot's position does not depend on stuffing. With
;     the DPLL on, the delimiter is sampled at its centre, so the shift ends
;     at the ACK slot's centre and that is the earliest the ACK can be
;     driven — see the ACK comments further down and docs/CAN.md;
;   - isr[0] is the delimiter itself, so its level is checked too.
; The residue is verified with CRC_OP 2, and a mis-compare also latches
; sticky_crcerr, which nothing here reads.
;
; DELIVER-THEN-JUDGE. The eight data bytes are pushed to the host RX FIFO as
; they arrive, before the CRC field has been seen, because the engine has one
; 32-bit ISR (a shift funnels nowhere else) and 64 payload bits do not fit
; across the CRC shift. A frame is therefore "accepted" iff it is terminated
; by: no host IRQ (STATUS[0], set by HALT_IRQ below on any rejection) AND
; this program drove the ACK slot dominant. A host that needs "no bytes on a
; bad frame" must discard the last 8 bytes when it sees the IRQ; that is
; stated as a limitation in docs/CAN.md, not hidden here.
;
; WHAT IS CHECKED: SOF dominant, RTR dominant (data frame, never remote), IDE
; dominant (11-bit identifier, never 29-bit), r0 dominant, DLC exactly 8, the
; CRC residue, the CRC delimiter, and the hardware STUFF_ERR flag. isr[18:0]
; after the header shift is {SOF, ID[10:0], RTR, IDE, r0, DLC[3:0]}, so each
; test is one BR_BIT: imm[5]=1 selects the ISR, imm[4:0] the bit, imm[6] the
; level that aborts.
;
; NOT IMPLEMENTED: the 11-bit identifier is *not* filtered (every well-formed
; identifier is accepted; MATCH compares isr[7:0] against one pattern and the
; program has no room for a second compare path), DLC other than 8 is
; rejected rather than received (LOAD_CNT takes an immediate only — there is
; no way to load a loop count from received bits, docs/ISA.md), error frames
; are neither generated nor detected (bit errors, stuff errors beyond the
; sticky flag, form errors other than the delimiter), there are no error
; counters / active-passive states, no arbitration, no overload frames, and
; no retransmission. A rejected frame is reported only as the IRQ.
;
; One hazard worth knowing (docs/CAN.md): the destuffer's run counter is only
; cleared by ENG_CTRL[0] (src/pe_engine.v:694), so it carries over from the
; previous frame. If a frame's CRC sequence ends with exactly five recessive
; bits, the following frame's SOF is taken for a stuff bit and is discarded;
; that frame then fails the residue check and is rejected (fail-closed, never
; silently accepted), but it is lost.

.eng 1
.bit_period 1200          ; 50 kbit/s at the 60 MHz ASIC target
.map DATA 5               ; vpin 5 = uio[0]: the CAN line, out (ACK) and in
.map CLK  31
.map AUX  31
.map DIN  5
.map CIN  31
.map AIN  31

; CODEC_CFG: [4]=MSB first, [3:2]=2 CAN 5x destuffing, [5]=DPLL. The DPLL
; is not optional here. SHIFT_IN takes its first sample AT the issue and
; every later one exactly BIT_PERIOD after it (docs/ISA.md), while the
; transmitter's own grid gains a dispatch gap at every instruction boundary
; inside the frame — the header is three SHIFT_OUTs, so the wire's bit 16
; starts a few cycles after 16*BIT_PERIOD. Against a bench BFM that drives
; exact BIT_PERIODs those two grids never touch; against programs/can_tx.asm
; they do, and the sample for bit 16 lands in bit 15, which reads DLC[2]=1
; and rejects a well-formed frame (verif/top/test_can.py
; test_two_nodes_exchange_a_frame). [5] makes every observed edge re-anchor
; bit_dly to half a bit (src/pe_engine.v:1264-1267), i.e. a sample at the
; centre of each bit, which is what a CAN receiver's bit timing is for.
.codec     0x0038         ; [5]=DPLL, [4]=MSB first, [3:2]=2 CAN destuffing
.crc_poly  0x4599         ; x^15+x^14+x^10+x^8+x^7+x^4+x^3+1 (x^15 implied)
.crc_ctrl  0x008F         ; [7]=feed enable, [5:0]=15, [6]=0 -> init 0
.crc_resid 0x4599         ; residue after SOF..CRC + the CRC delimiter
.pin_class 0x0020         ; vpin 5 open-drain: dominant pulls low

RXIDLE: SET_PINS  ., 0x00         ; release the line: recessive idle
WAIT:   WAIT_COND ., 0, DATA_FALL ; SOF is a falling edge; no watchdog
        CRC_OP    ., 0            ; LFSR := 0
        SHIFT_IN  ., 19           ; SOF|ID[10:0]|RTR|IDE|r0|DLC[3:0]
        BR_BIT    BAD, 0x72       ; abort if isr[18] (SOF) is not dominant
        BR_BIT    BAD, 0x66       ; abort if isr[6]  (RTR) is not dominant
        BR_BIT    BAD, 0x65       ; abort if isr[5]  (IDE) is not dominant
        BR_BIT    BAD, 0x64       ; abort if isr[4]  (r0)  is not dominant
        BR_BIT    BAD, 0x23       ; abort if isr[3] (DLC[3]) is not 1
        BR_BIT    BAD, 0x62       ; abort if isr[2] (DLC[2]) is 1
        BR_BIT    BAD, 0x61       ; abort if isr[1] (DLC[1]) is 1
        BR_BIT    BAD, 0x60       ; abort if isr[0] (DLC[0]) is 1
        LOAD_CNT  ., 8            ; DLC = 8 -> eight data bytes
DBYTE:  SHIFT_IN  ., 8            ; one data byte, MSB first
        PUSH_RX   ., 0            ; -> host RX FIFO (lane 0 = isr[7:0])
        DEC_JNZ   DBYTE, 0, ALWAYS
        SHIFT_IN  ., 16           ; CRC[14:0] + CRC delimiter
        BR_BIT    BAD, 0x20       ; abort if isr[0] (delimiter) is dominant
        CRC_OP    ., 2            ; CRC_OK := (LFSR == 0x4599)
        NOP_DLY   OKP, 0, CRC_OK  ; residue good -> OKP, else reject
BAD:    HALT_IRQ  RESYNC, 0       ; reject: raise host IRQ, then idle-wait
OKP:    NOP_DLY   BAD, 0, STUFF_ERR ; a rolled-over run counter = stuff error
        SET_PINS ., 0x02          ; ACK slot: level 0 + oe, i.e. pull the
                                  ; pad down (SET_PINS imm[0]=level,
                                  ; imm[1]=oe; on an open-drain pin low
                                  ; is dominant and high releases)
        NOP_DLY   ., 1, TIMER_EXPIRED ; HALF a bit period, not one. With the
                                  ; DPLL sampling every bit at its centre, the
                                  ; 16-bit CRC+delimiter shift has just
                                  ; completed at the ACK slot's centre, so
                                  ; the drive cannot start earlier and a
                                  ; full bit of it would run half a bit into
                                  ; the ACK delimiter, which must be
                                  ; recessive. The slot's second half is
                                  ; enough for any transmitter sampling in
                                  ; the slot (can_tx.asm reads it as a
                                  ; window over exactly that half). docs/CAN.md.
        SET_PINS  ., 0x00         ; release (the ACK delimiter is recessive)
        NOP_DLY   ., 22, TIMER_EXPIRED ; ACK delim + EOF(7) + IFS(3) = 11 bits
        NOP_DLY   WAIT, 0, ALWAYS
RESYNC: NOP_DLY   ., 18, TIMER_EXPIRED ; bus idle = 9 recessive bit periods
        NOP_DLY   RESYNC, 0, DATA_IN_0 ; still dominant mid-frame -> keep waiting
        NOP_DLY   WAIT, 0, ALWAYS
