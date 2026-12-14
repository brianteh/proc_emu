; uart_parity_tx.asm — UART transmitter with a parity bit (8E1 / 8O1), LSB first
; Engine 0. BIT_PERIOD = 521 @ 60 MHz -> 115163 baud (-0.032% of 115200).
;
; Frame: start (low) + 8 data bits (LSB first) + PARITY + stop (high), one
; BIT_PERIOD per bit. x+1 IS the parity polynomial, so a width-1 serial LFSR
; fed one bit per transmitted data bit ends holding
;
;   CRC_CTRL[6]=0 (init 0)    -> crc = XOR(data)      -> 8E1 parity bit
;   CRC_CTRL[6]=1 (init ones) -> crc = XOR(data) ^ 1  -> 8O1 parity bit
;
; and that register bit is exactly what CRC_OP 1 (append) shifts out through
; the codec onto DATA. So the parity bit is *emitted by the CRC*, not
; recomputed by a branch:
;
;   CRC_OP ., 1                    ; parity bit lands on DATA at the issue
;   NOP_DLY ., 2, TIMER_EXPIRED    ; no side-set -> DATA holds for one bit
;
; The hold line is not decoration, and it is measured, not argued
; (verif/engine/test_parity_cosim.py::test_append_needs_the_hold): at width 1
; the append consumes its only bit at its own issue cycle (tools/golden.py:
; bit_cnt = width-1 when the first bit is consumed, so 0), so the append alone
; drives the level for three cycles only — the next instruction's side-set
; replaces it at +3. Without the hold, BIT_PERIOD=64, byte 0xAA: the parity
; level is driven at 580 = 9*64+4 and undone at 583 = 9*64+7, and the frame
; stays ELEVEN slots because the stop level starts seven cycles into the
; parity slot. A peer sampling slot centres then reads parity = 1 for every
; byte: half of all bytes are silently accepted with the wrong parity, half
; are silently dropped. Worse for testing, bytes whose parity bit already
; equals d7 (0x01, 0xFE) are bit-identical in both constructions, so a test
; that only checked those would pass on the broken one. A wait with no
; side-set (SIDE_SET says "hold") writes nothing (src/pe_engine.v
; apply_sideset, and S_WAIT_DLY touches only the counter), so the appended
; level survives the whole slot.
;
; Why not CRC_OP 2 (verify) plus a branch? That works too — it keeps the
; parity decision in a flag — but a failed verify latches sticky_crcerr, so
; half the bytes would raise a CRC error. Nothing at the chip top exposes
; that flag, but an engine co-simulation compares it, and
; test_parity_tx_grid_at_the_shipped_bit_period asserts this program leaves
; it clear after three whole frames. (The other half of the comparison — the
; branch chain costing ~11 cycles of grid offset instead of ~8, and a floor
; of BP>=22 instead of 16 — is argued from instruction slots, not measured:
; no such program exists in this tree.)
;
; The mode is ONE configuration register: CRC_CTRL[6]. CRC_RESID is not read
; at all (there is no CRC_OP 2 here), so writing it selects nothing — a host
; that sets init *and* residue would only invert the decision in the
; verify+branch alternative, not this program.
; test_the_residue_is_not_a_mode_selector asserts both residues send the same
; 8E1 frame.
;
; Measured grid (verif/engine/test_parity_cosim.py, exact offsets, no
; tolerance): level changes at k*BIT_PERIOD + 1 for the data bits, +4 for the
; parity slot, +8 for the stop bit. At BP=521, byte 0xAA: 4693 = 9*521+4 and
; 5218 = 10*521+8. At BP=64: 580 and 648. The offsets are instruction cycles,
; so they do not scale with BIT_PERIOD; the frame needs BP >= 16 for a
; centre-sampling peer to read every byte (at 15 four of eight test bytes
; misread).

.eng 0
.bit_period 521
.map DATA 8        ; TX drives vpin 8 (uio[3] at the chip top)
.map CLK  31
.map AUX  31
.map DIN  31
.map CIN  31
.map AIN  31

.crc_poly 0x0001   ; x+1: the only term that survives a width-1 LFSR
.crc_ctrl 0x0081   ; width 1, feed enable, init 0 (8E1 default)
.crc_resid 0x0000  ; NOT a mode selector: this program never verifies, so the
                   ; register is not read. Mode = CRC_CTRL[6] only.

START:  SET_PINS  IDLE, 0x03          ; DATA=1, oe=1 (line idle high)
IDLE:   POP_TX    ., 0                ; stall until the host queues a byte
        CRC_OP    ., 0                ; LFSR := init (CRC_CTRL[6] picks E/O)
        NOP_DLY   ., 2, TIMER_EXPIRED, [DATA=LOW, REBASE]   ; start bit
        SHIFT_OUT ., 8                ; 8 data bits LSB first, fed to the LFSR
        CRC_OP    ., 1                ; append: parity bit onto DATA
        NOP_DLY   ., 2, TIMER_EXPIRED ; hold it for the rest of its slot
        NOP_DLY   IDLE, 2, TIMER_EXPIRED, [DATA=HIGH]       ; stop bit, loop
