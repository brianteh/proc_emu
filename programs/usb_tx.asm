; usb_tx.asm — NRZI + USB bit-stuffing + CRC-16/CCITT append (MSB-first)
; Engine 0. Week-3 chained packet: SYNC, PID, payload and the CRC append
; hand over at each completion tick, so the bit grid has NO inter-
; instruction stretch (F19). The OSR is loaded before the packet and the
; immediate shifts use a separate register, so SYNC/PID do not clobber it.
;
; Packet: SYNC (0x01 edge-first), PID, one payload byte from the TX FIFO,
; then 16 CRC bits appended through the same codec+stuffer. In this style
; the LFSR is reset before SYNC, so it covers SYNC+PID+payload (the real
; USB CRC excludes SYNC; that is a later framing increment).

.eng 0
.bit_period 8                ; scaled for the sim; 40 at 60 MHz = USB-LS
.codec 0x15                  ; NRZI(01) | stuff=USB(01) | MSB-first
.chain 1                     ; CODEC_CFG[9]: packet chaining
.crc_poly 0x1021             ; CRC-16/CCITT
.crc_ctrl 0xD0               ; width 16, init all-ones, feed on
.map DATA 8                  ; the NRZI line
.map CLK  31
.map AUX  31
.map DIN  31
.map CIN  31
.map AIN  31

START:  SET_PINS  ., 0x03            ; idle J (line driven high)
        POP_TX    ., 0               ; payload to the OSR (stall until ready)
        CRC_OP    ., 0               ; reset LFSR (covers SYNC+PID+payload)
        SHIFT_IMM ., 0x01           ; SYNC (edge-first)      -- chain
        SHIFT_IMM ., 0x03           ; "PID"                  -- chain
        SHIFT_OUT ., 8              ; payload from the OSR   -- chain
        CRC_OP    ., 1              ; append 16 CRC bits     -- chain end
        NOP_DLY   ., 2, TIMER_EXPIRED, [DATA=HIGH]   ; back to J
        NOP_DLY   IDLE, 0, ALWAYS
IDLE:   HALT_IRQ  ., 1
