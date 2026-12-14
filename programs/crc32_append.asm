; crc32_append.asm — CRC-32 reflected append path
;
; Feeds "123456789" (state becomes 0x340BC6D9), then CRC_OP append shifts the
; 32-bit LFSR out LSB-first through the codec. Appending a reflected LFSR's
; own state zeroes it, so the following CRC_OP verify against residue 0 must
; succeed. Exercises the 32-bit CRC_OP append bit-count and crc_top/crc_shift.

.eng 0
.bit_period 8
.codec 0x00
.crc_poly 0xEDB88320
.crc_ctrl 0x1E0
.crc_resid 0x00000000
.map DATA 8
.map CLK  31
.map AUX  31
.map DIN  31
.map CIN  31
.map AIN  31

START:  CRC_OP    ., 0              ; LFSR <- all ones
        SHIFT_IMM ., 0x31           ; "123456789", LSB-first
        SHIFT_IMM ., 0x32
        SHIFT_IMM ., 0x33
        SHIFT_IMM ., 0x34
        SHIFT_IMM ., 0x35
        SHIFT_IMM ., 0x36
        SHIFT_IMM ., 0x37
        SHIFT_IMM ., 0x38
        SHIFT_IMM ., 0x39
        CRC_OP    ., 1              ; append state LSB-first -> 0
        CRC_OP    ., 2              ; verify against 0
        NOP_DLY   GOOD, 0, CRC_OK
        HALT_IRQ  ., 1              ; bad: sticky_crcerr set
GOOD:   HALT_IRQ  ., 1
