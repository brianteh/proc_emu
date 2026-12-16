; usb_tx_pair.asm — USB low-speed D+/D- pair-mode packet transmitter
;
; Engine 0. Same SYNC/PID/payload/CRC-16 packet as usb_tx.asm, but
; CODEC_CFG[14] (PAIR_EN, codec 0x4015; .chain adds bit 9 -> 0x4215) makes
; the CLK slot drive the complement of the DATA slot on every shifted bit:
;   J  (idle) = D+ 0, D- 1  (SET_PINS 0x0E; D- released into the 1.5k pull-up)
;   K         = D+ 1, D- 0
;   SE0 (EOP) = D+ 0, D- 0  (SET_PINS 0x0A)
; Map DATA to D+ (push-pull) and CLK to D- (classify D- open-drain with
; PIN_CLASS).  SET_PINS owns the static pair; the codec takes over while a
; shift is running.  The single-line usb_tx.asm is kept as the PAIR_EN=0
; regression fixture.

.eng 0
.bit_period 8                ; scaled for the sim; 40 at 60 MHz = USB-LS
.codec 0x4015                ; PAIR_EN | NRZI(01) | stuff=USB(01) | MSB-first
.chain 1                     ; CODEC_CFG[9]: packet chaining (codec=0x4215)
.crc_poly 0x1021             ; CRC-16/CCITT
.crc_ctrl 0xD0               ; width 16, init all-ones, feed on
.map DATA 8                  ; D+  (push-pull)
.map CLK  9                  ; D-  (open-drain, external pull-up)
.map AUX  31
.map DIN  31
.map CIN  31
.map AIN  31

START:  SET_PINS  ., 0x0E            ; idle J: D+ driven low, D- released
        POP_TX    ., 0               ; payload to the OSR (stall until ready)
        CRC_OP    ., 0               ; reset LFSR (covers SYNC+PID+payload)
        SHIFT_IMM ., 0x01            ; SYNC (edge-first)      -- chain
        SHIFT_IMM ., 0x03            ; "PID"                  -- chain
        SHIFT_OUT ., 8               ; payload from the OSR   -- chain
        CRC_OP    ., 1               ; append 16 CRC bits     -- chain end
        SET_PINS  ., 0x0A            ; EOP: SE0 (D+ low, D- driven low)
        NOP_DLY   ., 4, TIMER_EXPIRED ; hold SE0 >= 2 bit periods
        SET_PINS  ., 0x0E            ; back to idle J
        NOP_DLY   ., 2, TIMER_EXPIRED ; hold J >= 1 bit period
IDLE:   HALT_IRQ  ., 1
