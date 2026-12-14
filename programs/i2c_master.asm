; i2c_master.asm — I2C controller: write one byte, then read one byte back
; Engine 1. BIT_PERIOD = 24 @ 60 MHz -> ~2.5 MHz SCL (scaled in the test).
;
; Both lines are open-drain: the engine's "drive high" means release (the
; wire model and the chip-top class guard both interpret it that way).
; At the chip top the host must set PIN_CLASS bits 5 and 6 (value 0x60), as
; programs/i2c_target.asm does: vpins 5..12 are the uio pins, while vpins 0..4
; are read-only decodes of ui_in[] and cannot be pulled down at all
; (src/pe_top.v:609-622). The pin map below therefore names vpins 5 and 6 --
; an earlier revision used 4 and 5, which silently never drove SDA.
; Auto-clock pulses SCL per bit with mode-0 phasing; STRETCH makes the
; engine wait for the synced SCL to read high before sampling, so a peer
; holding SCL low simply pauses the transaction.
;
; Transaction: START, addr 0x50 W, <byte from TX FIFO>, ACKs checked,
; repeated START, addr 0x50 R, one byte in, master-ACK, STOP.

.eng 1
.bit_period 24
.codec 0x150            ; [4]=MSB, [7:6]=auto-clock, [8]=stretch wait
.map DATA 5             ; SDA (open-drain)
.map CLK  6             ; SCL (open-drain)
.map AUX  31
.map DIN  5             ; SDA reads back (its own line)
.map CIN  6             ; SCL reads back (stretch detect)
.map AIN  31

START:  SET_PINS  ., 0x0F            ; both lines released (idle high)
        NOP_DLY   ., 2, TIMER_EXPIRED
        SET_PINS  ., 0x0E            ; START: SDA falls while SCL high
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
        SET_PINS  ., 0x0E            ; repeated START (SDA falls)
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
        SET_PINS  ., 0x0F              ; STOP: SDA rises while SCL high
        NOP_DLY   ., 2, TIMER_EXPIRED
        NOP_DLY   DONE, 0, ALWAYS

NAK:    SET_PINS  ., 0x0F              ; try to STOP even on NAK
        SET_PINS  ., 0x0F
        NOP_DLY   ., 2, TIMER_EXPIRED
DONE:   HALT_IRQ  ., 1
