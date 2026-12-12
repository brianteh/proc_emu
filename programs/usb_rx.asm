; usb_rx.asm — NRZI + USB destuff + DPLL re-anchor + CRC verify (MSB-first)
; Engine 1.
;
; The packet body arrives in two logical-count shifts (24 then 16):
; sync+PID+payload, then CRC16. The shift counter counts LOGICAL bits, so
; stuffed wire bits extend the shifts automatically; after 40 bits the
; funnel leaves PID in isr[31:24] and payload in isr[23:16]. The LFSR
; (reset before the first shift) covers all 40 received bits.
; PUSH_RX's IMM[1:0] selects the ISR byte lane.

.eng 1
.bit_period 8
.codec 0x35                  ; NRZI(01) | stuff=USB(01) | DPLL | MSB-first
.chain 1                     ; the 24+16 shifts hand over with no gap
.crc_poly 0x1021
.crc_ctrl 0xD0
.crc_resid 0x0000            ; overwritten by the test with the residue
.map DATA 31
.map CLK  31
.map AUX  31
.map DIN  3                  ; the NRZI line in
.map CIN  31
.map AIN  31

RXIDLE: SET_PINS  ., 0x00            ; released (listening)
WAIT_K: WAIT_COND ., 0, DATA_FALL    ; packet start (SYNC bit0's edge)
        CRC_OP    ., 0              ; reset LFSR (covers all 40 data bits)
        SHIFT_IN  ., 24             ; sync + PID + payload (logical bits:
        SHIFT_IN  ., 16             ;  stuffed wire bits auto-extend the
        PUSH_RX   ., 3              ;  shift; dispatch lands the first CRC
        PUSH_RX   ., 2              ;  sample past bit0's transition strobe
        CRC_OP    ., 2              ; verify against the residue
        NOP_DLY   GOOD, 0, CRC_OK
        HALT_IRQ  ., 1              ; bad packet: halt (sticky_crcerr set)
GOOD:   NOP_DLY   RXIDLE, 0, ALWAYS  ; good packet: listen for the next
