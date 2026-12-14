; can_tx.asm — CAN 2.0A standard data frame transmitter (bit-banged, single wire)
; Engine 0. BIT_PERIOD = 1200 @ 60 MHz -> 50 kbit/s (a standard CAN rate).
; At the FPGA's 50 MHz that same image is 41.7 kbit/s; the sim bench runs at
; 100 MHz, so the *cycles* are the contract and the rate follows the clock.
;
; A CAN node drives TXD and listens on RXD; a transceiver turns that pair into
; the differential bus. With nothing but a wire, the same node is a single
; open-drain line: DOMINANT = 0 (pulled down), RECESSIVE = 1 (released). The
; engine models exactly that: vpin 5 is declared open-drain (`.pin_class`), so
; driving DATA high *releases* it and the pin reads back the wired-AND of every
; driver on the wire (src/pe_top.v:617-643). One vpin serves as both the
; transmitter output and the receiver input: `.map DATA 5` and `.map DIN 5`.
;
; The frame this program emits, in order, all on one BIT_PERIOD per bit:
;
;   SOF(dom) 11-bit ID (MSB first) RTR(dom) IDE(dom) r0(dom) DLC[3:0]
;   0..8 data bytes (MSB first) 15-bit CRC  CRC delim(rec) ACK slot(rec, read)
;   ACK delim(rec) EOF(7 rec) intermission(3 rec)
;
; SOF..CRC is bit-stuffed by hardware: CODEC_CFG[3:2]=2 is the CAN rule and
; CODEC_CFG[4]=1 makes the shifts MSB-first, so `.codec 0x18`. src/pe_engine.v
; tx_drive_bit (src/pe_engine.v:465-505) inserts the complement of the running
; value after five identical bits, and *drains an owed stuff bit before the
; shift completes* (src/pe_engine.v:1213), so a five-run that ends on the last
; CRC bit still gets its stuff bit — which is the standard rule and the reason
; the tail of the frame is one bit later than the CRC field's nominal length.
;
; The 15-bit CRC is the hardware LFSR, not a firmware sum: CRC_CTRL = width 15,
; feed enable, init 0; CRC_POLY = 0x4599 = x^14+x^10+x^8+x^7+x^4+x^3+1, i.e.
; x^15+x^14+x^10+x^8+x^7+x^4+x^3+1 without its top term. Every logical bit the
; shift drives feeds it (src/pe_engine.v:484) and stuffed bits do not; `CRC_OP
; ., 1` then shifts the register out MSB-first through the same stuffer with
; the feed inhibited (crc_app, src/pe_engine.v:908-925). Bit_stuffed CRC -
; correct.
;
; WHAT THE HOST SUPPLIES, AND WHY. This engine has no ALU: the opcode set
; (docs/ISA.md) can shift a byte, compare bits, and branch — it cannot compose
; a field that straddles a byte boundary. SOF+ID+RTR+IDE+r0+DLC is 19 bits
; (3 mod 8) and SHIFT_IMM is fixed at 8 bits, while the OSR can only be loaded
; a whole byte at a time by POP_TX, which overwrites the OSR instead of
; concatenating. So the 19-bit header must arrive pre-packed, and the natural
; cut is at its own 8+8+3 boundary:
;
;   byte A = ID >> 4                    {SOF=0, ID10..ID4}
;   byte B = (ID & 0xF) << 4 | DLC3     {ID3..ID0, RTR=0, IDE=0, r0=0, DLC3}
;   byte C = DLC << 5                   {DLC2..DLC0, five bits discarded}
;   then eight data bytes.
;
; A byte's bits leave MSB first, so byte B's bit 0 is the *last* of its eight
; wire bits: that is the DLC's top bit, and for a legal DLC of 0..8 it is 1
; only for DLC=8. C's low five bits stay in the OSR and the next POP_TX
; overwrites them, so they never reach the wire. The 8+8+3 split is not a
; choice: 19 mod 8 = 3, SHIFT_IMM is fixed at 8 bits, and POP_TX overwrites
; the OSR rather than concatenating into it, so a field that straddles a byte
; boundary cannot be assembled here at all (docs/CAN.md).
;
; The data loop is COUNTED (LOAD_CNT 8, DEC_JNZ) and its POP_TX stalls until
; a byte arrives, so an underfeeding host stretches the frame (a form error
; on the wire, and a visible one) instead of silently truncating it at
; whatever the FIFO happened to hold. DLC must therefore be 8, and the count
; is baked in for the same reason the receive side bakes it: LOAD_CNT takes
; an immediate only (docs/ISA.md), and no instruction compares a loop count
; against received or configured data.
;
; The TX FIFO is 8 bytes deep at the chip top (src/pe_top.v:62), three
; shorter than this frame's 11 bytes, so the host has to keep feeding while
; the frame runs (frame time here is ~90 bit periods; a host SPI byte is ~1300
; cycles, less than one bit period at any BIT_PERIOD the engine can run).
; verif/top/test_can.py does it by polling TX_STATUS (+0xB) so a push is never
; dropped by a full FIFO.
;
; ACK: the transmitter releases the ACK slot and *reads a window* over its
; second half, not one instant. `WAIT_COND NAK, 1, DATA_IN_0` waits up to
; half a bit period for a dominant level after the slot's centre and calls it
; acknowledged if one arrives; a slot nobody pulls stays recessive for the
; whole half bit and times out into NAK. The window (rather than a point) is
; what lets a real peer acknowledge: a receiver that samples each bit at its
; centre (can_rx.asm enables the DPLL) can only know the CRC delimiter was
; good half way through it, and the engine completes a shift one BIT_PERIOD
; after its last sample, so its ACK drive cannot start before the slot's
; centre. A point sample at the centre would race that drive by a few cycles;
; the window removes the race without accepting a recessive slot. Dominant
; anywhere in the slot = acknowledged: the frame runs to EOF and the program
; returns to IDLE. Nobody driving = not acknowledged: HALT_IRQ raises the
; host IRQ (STATUS[0] at pe_top 0x01) and the frame still gets its ACK
; delimiter, EOF and intermission — a truncated tail would look like a form
; error on the wire.
;
; NOT IMPLEMENTED (see docs/CAN.md): arbitration (no bus monitoring during the
; identifier), error frames, error counters / active-passive states, automatic
; retransmission, extended 29-bit identifiers, remote frames (RTR is always
; dominant), overloading, and any bit-rate prescaler beyond BIT_PERIOD.

.eng 0
.bit_period 1200          ; 50 kbit/s at the 60 MHz ASIC target
.map DATA 5               ; vpin 5 = uio[0]: the CAN line, out and in
.map CLK  31
.map AUX  31
.map DIN  5               ; read the same wire back (wired-AND, see pe_top.v)
.map CIN  31
.map AIN  31

.codec     0x0018         ; [4]=MSB first, [3:2]=2 CAN 5x stuffing
.crc_poly  0x4599         ; x^15+x^14+x^10+x^8+x^7+x^4+x^3+1 (x^15 implied)
.crc_ctrl  0x008F         ; [7]=feed enable, [5:0]=15, [6]=0 -> init 0
.crc_resid 0x0000         ; not read: this program never runs CRC_OP 2
.pin_class 0x0020         ; vpin 5 open-drain: dominant pulls low, high releases

START:  SET_PINS  IDLE, 0x00      ; release the line: recessive idle
IDLE:   CRC_OP    ., 0            ; LFSR := 0
        POP_TX    ., 0            ; byte A: SOF + ID[10:4], stall until queued
        SHIFT_OUT ., 8            ; stuffed, CRC-fed
        POP_TX    ., 0            ; byte B: ID[3:0], RTR, IDE, r0, DLC[3]
        SHIFT_OUT ., 8
        POP_TX    ., 0            ; byte C: DLC[2:0] (5 bits left in the OSR)
        SHIFT_OUT ., 3
        LOAD_CNT  ., 8            ; DLC = 8 -> eight data bytes
DATA:   POP_TX    ., 0            ; stall for the next byte (never truncate)
        SHIFT_OUT ., 8            ; one data byte, MSB first, CRC-fed
        DEC_JNZ   DATA, 0, ALWAYS
SENT:   CRC_OP    ., 1            ; 15 CRC bits out MSB-first, still stuffed
        NOP_DLY   ., 2, TIMER_EXPIRED, [DATA=HIGH]        ; CRC delimiter
        NOP_DLY   ., 1, TIMER_EXPIRED, [DATA=HIGH]       ; to the slot's centre
        WAIT_COND NAK, 1, DATA_IN_0, [DATA=HIGH]          ; centre..end: window
ACKED:  NOP_DLY   TAIL, 2, TIMER_EXPIRED, [DATA=HIGH]     ; + rest, ACK delim
NAK:    HALT_IRQ  TAIL, 0         ; host IRQ (STATUS[0]) then finish the frame
TAIL:   NOP_DLY   ., 22, TIMER_EXPIRED, [DATA=HIGH]       ; EOF(7) + IFS(3)
        NOP_DLY   IDLE, 0, ALWAYS
