; i2c_master.asm — I2C controller: write one byte, then read one byte back
; Engine 1. BIT_PERIOD = 24 @ 60 MHz -> ~2.5 MHz SCL (scaled in the test).
;
; Both lines are open-drain: the engine's "drive high" means release (the
; wire model and the chip-top class guard both interpret it that way).
; Auto-clock pulses SCL per bit with mode-0 phasing; STRETCH makes the
; engine wait for the synced SCL to read high before sampling, so a peer
; holding SCL low simply pauses the transaction.
;
; Transaction: START, addr 0x50 W, <byte from TX FIFO>, ACKs checked,
; repeated START, addr 0x50 R, one byte in, master-ACK, STOP.

.eng 1
.bit_period 24
.codec 0x150            ; [4]=MSB, [7:6]=auto-clock, [8]=stretch wait
.map DATA 4             ; SDA (open-drain)
.map CLK  5             ; SCL (open-drain)
.map AUX  31
.map DIN  4             ; SDA reads back (its own line)
.map CIN  5             ; SCL reads back (stretch detect)
.map AIN  31

START:  SET_PINS  ., 0x0F            ; both lines released (idle high)
        NOP_DLY   ., 2, TIMER_EXPIRED
        LINE_SPEC ., 0               ; START: SDA falls while SCL high
        NOP_DLY   ., 2, TIMER_EXPIRED
        SET_PINS  ., 0x0B            ; SCL low, SDA released
        SHIFT_IMM ., 0xA0            ; address 0x50, write
        SET_PINS  ., 0x0B            ; release SDA for the ACK clock
        SHIFT_IN  ., 1               ; 9th clock: sample the ACK
        BR_BIT    NAK, 0x60          ; MSB-mode 1-bit sample lands in isr[0]; 1 == NAK
        POP_TX    ., 0               ; data byte to write
        SHIFT_OUT ., 8
        SET_PINS  ., 0x0B
        SHIFT_IN  ., 1               ; ACK
        BR_BIT    NAK, 0x60
        ; --- repeated START, read direction
        SET_PINS  ., 0x0D            ; SCL high, SDA released
        LINE_SPEC ., 0               ; repeated START (SDA falls)
        NOP_DLY   ., 2, TIMER_EXPIRED
        SET_PINS  ., 0x0B
        SHIFT_IMM ., 0xA1            ; address 0x50, read
        SET_PINS  ., 0x0B
        SHIFT_IN  ., 1
        BR_BIT    NAK, 0x60
        SET_PINS  ., 0x0B            ; SDA released: the target drives it
        SHIFT_IN  ., 8               ; read one byte
        PUSH_RX   .                   ; save it
        ; --- master ACK (SDA low during the 9th clock), then STOP
        SET_PINS  ., 0x09             ; SDA low, SCL low
        SHIFT_IN  ., 1                ; 9th clock (sample ignored)
        SET_PINS  ., 0x0D             ; SCL high, SDA still low
        LINE_SPEC ., 1                 ; STOP: SDA rises while SCL high
        NOP_DLY   ., 2, TIMER_EXPIRED
        NOP_DLY   DONE, 0, ALWAYS

NAK:    LINE_SPEC ., 1                 ; try to STOP even on NAK
        SET_PINS  ., 0x0F
        NOP_DLY   ., 2, TIMER_EXPIRED
DONE:   HALT_IRQ  ., 1
