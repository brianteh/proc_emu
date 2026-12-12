; usb_rx_chain.asm — chained NRZI receive with DPLL OFF.
; Engine 1. Same packet as usb_rx, but the codec has no DPLL re-anchor:
; the 24+16 shifts must stay on the wire's bit grid by chaining alone.
; This is the strict proof that packet chaining removes the F19 stretch.

.eng 1
.bit_period 8
.codec 0x15                  ; NRZI(01) | stuff=USB(01) | MSB-first
.chain 1
.crc_poly 0x1021
.crc_ctrl 0xD0
.crc_resid 0x0000            ; overwritten by the test with the residue
.map DATA 31
.map CLK  31
.map AUX  31
.map DIN  3                  ; the NRZI line in
.map CIN  31
.map AIN  31

RXIDLE: SET_PINS  ., 0x00
WAIT_K: WAIT_COND ., 0, DATA_FALL
        CRC_OP    ., 0
        SHIFT_IN  ., 24
        SHIFT_IN  ., 16
        PUSH_RX   ., 3
        PUSH_RX   ., 2
        CRC_OP    ., 2
        NOP_DLY   GOOD, 0, CRC_OK
        HALT_IRQ  ., 1
GOOD:   NOP_DLY   RXIDLE, 0, ALWAYS
