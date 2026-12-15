; crc_io_probe.asm — SHIFT_IO full-duplex CRC feed rule
;
; Loads OSR from the host TX FIFO, then runs one 8-bit SHIFT_IO with the CRC
; feeder enabled (CRC-16/CCITT, width 16, init ones). In full duplex the RX
; sample is the single CRC feed (TX feed is suppressed in RTL/golden); the
; test overrides the residue with the serial CRC of the externally driven
; DIN byte and expects CRC_OK.

.eng 0
.bit_period 32
.codec 0x00
.crc_poly 0x1021
.crc_ctrl 0xD0
.crc_resid 0x0000
.map DATA 8
.map CLK  31
.map AUX  31
.map DIN  3
.map CIN  31
.map AIN  31

START:  POP_TX    ., 0
        CRC_OP    ., 0
        WAIT_COND ., 0, DATA_RISE
        SHIFT_IO  ., 8
        CRC_OP    ., 2
        NOP_DLY   GOOD, 0, CRC_OK
        HALT_IRQ  ., 1
GOOD:   HALT_IRQ  ., 1
