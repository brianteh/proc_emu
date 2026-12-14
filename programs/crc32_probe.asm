; crc32_probe.asm — CRC-32/ISO-HDLC (reflected) over "123456789"
;
; The LFSR is 32 bits wide and right-shifting (CRC_CTRL[8]); the reflected
; polynomial 0xEDB88320 is supplied through CFG_CRC_POLY/_HI and the data is
; shifted LSB-first (CODEC_CFG[4] = 0). After feeding the 9 message bytes
; the state must equal crc32("123456789") ^ 0xFFFFFFFF = 0x340BC6D9, which
; is the residue the program verifies against.
;
; Result: CRC_OK -> HALT (good); CRC error -> HALT_IRQ sets sticky_crcerr.

.eng 0
.bit_period 8
.codec 0x00                  ; NRZ, LSB-first, no stuffing, no auto-clock
.crc_poly 0xEDB88320         ; reflected CRC-32 polynomial
.crc_ctrl 0x1E0              ; width 32 | init ones | feed | reflected
.crc_resid 0x340BC6D9        ; crc32("123456789") ^ 0xFFFFFFFF
.map DATA 8
.map CLK  31
.map AUX  31
.map DIN  31
.map CIN  31
.map AIN  31

START:  CRC_OP    ., 0              ; LFSR <- all ones
        SHIFT_IMM ., 0x31           ; '1' ... '9', LSB-first
        SHIFT_IMM ., 0x32
        SHIFT_IMM ., 0x33
        SHIFT_IMM ., 0x34
        SHIFT_IMM ., 0x35
        SHIFT_IMM ., 0x36
        SHIFT_IMM ., 0x37
        SHIFT_IMM ., 0x38
        SHIFT_IMM ., 0x39
        CRC_OP    ., 2              ; verify against CRC_RESID
        NOP_DLY   GOOD, 0, CRC_OK
        HALT_IRQ  ., 1              ; bad: halt, sticky_crcerr set
GOOD:   HALT_IRQ  ., 1
