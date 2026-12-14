; crc32_append_chain.asm — CRC-32 reflected append with packet chaining
;
; Same as crc32_append.asm but with CODEC_CFG[9]=1: each SHIFT_IMM hands
; over at the completion tick and the final SHIFT_IMM chains directly into
; CRC_OP append, exercising the chained CRC-32 bit-count path (F69b).

.eng 0
.bit_period 8
.codec 0x00
.chain 1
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
        SHIFT_IMM ., 0x31           ; chained through the 9 message bytes
        SHIFT_IMM ., 0x32
        SHIFT_IMM ., 0x33
        SHIFT_IMM ., 0x34
        SHIFT_IMM ., 0x35
        SHIFT_IMM ., 0x36
        SHIFT_IMM ., 0x37
        SHIFT_IMM ., 0x38
        SHIFT_IMM ., 0x39
        CRC_OP    ., 1              ; chained append of 32-bit state -> 0
        CRC_OP    ., 2              ; verify against 0
        NOP_DLY   GOOD, 0, CRC_OK
        HALT_IRQ  ., 1              ; bad: sticky_crcerr set
GOOD:   HALT_IRQ  ., 1
