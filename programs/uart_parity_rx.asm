; uart_parity_rx.asm — UART receiver with a parity bit (8E1 / 8O1), LSB first
; Engine 1. BIT_PERIOD = 521 @ 60 MHz -> 115200 baud.
;
; Frame: start + 8 data LSB-first + PARITY + stop. x+1 is the parity
; polynomial, so a width-1 CRC fed one bit per received sample accumulates
; XOR of everything it sees. The shift below samples the START bit and the
; eight data bits, so the register ends at XOR(data) (the start bit is 0, and
; a 0 XOR is a no-op), while the ISR keeps the data byte: the 8-bit funnel at
; isr[7:0] is exactly the last eight samples, so the dropped first sample is
; the start bit, not data0.
;
; That leaves the parity bit to be read as a level, not as a sample — which
; is what protects the receive buffer: a 9th SHIFT_IN would satisfy the
; parity check but would shift the received byte out of the ISR before
; PUSH_RX could push a byte that has not been validated.
;
; Accept rule, both modes, one program:
;   CRC_OP 2 verify sets CRC_OK := (CRC == CRC_RESID) with a width-1 mask, so
;     CRC_RESID=0 -> CRC_OK means "even number of ones in the data"
;     CRC_RESID=1 -> CRC_OK means "odd number of ones in the data"
;   then the parity-bit level is sampled at its centre and must be the
;   complement when CRC_OK is clear, i.e. parity bit == XOR(data) for 8E1 and
;   parity bit == ~XOR(data) for 8O1.
;
; The timing is the stock 8N1 receiver's, one sample earlier: SHIFT_IN issues
; at the MIDDLE of the start bit (0.5T) and takes 9 samples, which ends on the
; parity bit's centre (9.5T); the parity level and the stop bit are then read
; by branching on DATA_IN, not by shifting.
;
; Measured, not assumed (verif/engine/test_parity_cosim.py, RTL vs
; tools/golden.py cycle by cycle):
;   - a valid frame is accepted from BIT_PERIOD 39; at 38 whether a byte
;     arrives depends on its parity bit (parity-1 bytes do, parity-0 do not),
;     because the decision chain no longer fits inside the bit.
;   - a low stop bit is only caught from BP 47. At 46 the stop-bit check
;     lands past the bit and reads the idle level, so a corrupt frame is
;     pushed. That is the floor for a link that must reject anything.
; Below both, the frame is not readable at all.
;
; What this receiver does NOT handle: a line that is held low. Resync is
; WAIT_COND ..., 0, DATA_FALL only (see the WAIT_S label), and a break or a
; short produces no falling edge, so the program sits in its wait until the
; line returns to idle and a NEW start edge arrives. Same shape as the stock
; programs/uart_rx.asm; no test drives a held-low line, and the receive FIFO
; carries no break indication.

.eng 1
.bit_period 521
.map DATA 31       ; receive-only: nothing is driven
.map CLK  31
.map AUX  31
.map DIN  3        ; RX reads vpin 3 (ui_in[6] at the chip top)
.map CIN  31
.map AIN  31

.crc_poly 0x0001   ; x+1
.crc_ctrl 0x0081   ; width 1, feed enable, init 0 (the residue compares
                   ; against a zero-initialised register in both modes)
.crc_resid 0x0000  ; 8E1 default; 0x0001 selects 8O1 at run time

RXIDLE: SET_PINS  ., 0x00              ; release every slot (pure input)
WAIT_S: WAIT_COND ., 0, DATA_FALL      ; wait for the start edge, no watchdog
        NOP_DLY   ., 1, TIMER_EXPIRED   ; advance half a bit -> mid start
        NOP_DLY   RXIDLE, 0, DATA_IN_1  ; still high? false start, restart
        CRC_OP    ., 0                  ; LFSR := 0 (CRC_CTRL[6]=0)
        SHIFT_IN  ., 9                  ; start(=0) + 8 data, centres
        CRC_OP    ., 2                  ; CRC_OK := (XOR(data) == CRC_RESID)
        NOP_DLY   PZERO, 0, CRC_OK      ; residue matches -> parity bit is 0
        NOP_DLY   PERR, 0, DATA_IN_0    ; residue differs  -> parity bit is 1
        NOP_DLY   STOP, 0, ALWAYS
PZERO:  NOP_DLY   PERR, 0, DATA_IN_1    ; residue matches but parity bit is 1
STOP:   NOP_DLY   ., 2, TIMER_EXPIRED   ; walk to the stop bit's centre
        NOP_DLY   FRERR, 0, DATA_IN_0   ; stop must be high
        PUSH_RX   .                     ; validated: ISR[7:0] -> RX FIFO
        NOP_DLY   WAIT_S, 0, ALWAYS
PERR:   NOP_DLY   RXIDLE, 0, ALWAYS     ; parity error: byte dropped
FRERR:  NOP_DLY   RXIDLE, 0, ALWAYS     ; framing error: resync from scratch
