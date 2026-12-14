; i2c_target.asm — I2C target (slave), 7-bit address 0x52, 100 kHz.
;
; Engine 0.  BIT_PERIOD = 600 = 60 MHz / 100 kHz, so the nominal bit is 600
; cycles and the watchdog IMM units are half-bits (IMM*300 cycles).
;
; The engine is the CLOCK TAKER here: SCL and SDA are inputs (CIN, DIN) and
; every bit is taken off the master's own clock, exactly as spi_slave.asm
; does.  Both lines are open-drain (the test sets PIN_CLASS bit 5/6), so
; "drive high" is a release and SET_PINS 0x0F is the idle bus.
;
; WHAT IT IMPLEMENTS
;   * START  = SDA falls while SCL is high     -> address phase
;   * STOP   = SDA rises while SCL is high     -> back to the bus monitor
;   * repeated START = same detector, no STOP  -> a fresh address phase
;   * 7-bit address decode (0x52) with ACK on a match and NACK on a miss
;   * master-writer: every byte is sampled at the SCL rising edge, ACKed on
;     the 9th clock and pushed to the RX FIFO
;   * master-reader: bytes come from the TX FIFO, are driven while SCL is
;     low, and the master's ACK/NACK on the 9th clock decides "next byte"
;     or "done"
;   * clock stretching: on entering the read direction the target pulls SCL
;     low, fetches a byte and only then releases it.  If the host has queued
;     nothing, POP_TX takes its branch to RESYNC instead of stalling inside
;     the stretch (an empty FIFO with SCL held low would park the bus until
;     a host write arrives); the master sees its read abandoned, not stretched
;     for ever.  The write direction never stretches.
;
; WHY THE PER-BIT CODE READS SDA TWICE
; The ISA has no "wait for any of two events", so the target cannot watch the
; SCL falling edge and an SDA edge at the same time.  It reads SDA at the SCL
; rising edge (the data bit) and again a few cycles after the SCL falling
; edge: if the level changed, SDA moved while SCL was high, which on I2C is
; exactly START (high->low) or STOP (low->high).  The second read lands a
; few cycles after the SCL fall, which is a hold-time requirement on the
; master: SDA must survive >= 6 engine cycles (100 ns at 60 MHz) past the
; falling edge.  Measured, not guessed: the bench's HD_DAT sweep passes at 6
; and breaks the received byte at 5.  See docs/I2C_ROLES.md.
;
; WATCHDOGS.  Every per-bit wait carries one (IMM=32 -> 32*300 = 9600 cycles
; = 16 bit periods, and 32*600 fits the 16-bit half-bit multiplier) whose
; target releases both lines and re-arms the bus monitor: a master that stops
; mid-byte is abandoned instead of parked.
;
; The write-byte loop's wait for the SCL fall (WBSTOP, IMM=2 -> 2*300 = 600
; cycles = one bit period) is the STOP escape, and it is a *timeout*, not a
; decode: the target examines nothing there.  A STOP leaves SCL high, so the
; fall this instruction waits for never comes and the timeout hands control
; back to the bus monitor, which then sees the STOP's SDA rise.  The budget
; has two bounds: it must exceed the SCL-high phase (HALF = 300 cycles), and
; it must have expired by the next START's SDA fall -- t_BUF is only 4.7 us =
; 470 cycles at 100 kHz.  A 4-bit-period budget (IMM=8, 2400 cycles) meets
; neither: the monitor re-armed only after the next address phase had gone by,
; so STOP->START lost the whole next transaction.
;
; NOT IMPLEMENTED (see docs/I2C_ROLES.md): 10-bit addresses, general call,
; clock synchronisation / multi-master arbitration, SMBus PEC, bus recovery.
;
; Wiring (vpins): SDA on 5 (uio[0], DATA out + DIN in), SCL on 6 (uio[1],
; CLK out + CIN in).  Both must be open-drain: PIN_CLASS = 0x60.

.eng 0
.bit_period 600
.codec 0x10             ; [4]=MSB-first, no auto-clock (the master owns SCL)
.map DATA 5             ; SDA (open-drain)
.map CLK  6             ; SCL (open-drain, driven only to stretch)
.map AUX  31
.map DIN  5             ; SDA reads back on its own line
.map CIN  6             ; SCL reads back (the master's clock + our stretch)
.map AIN  31

BOOT:   SET_PINS  ., 0x0F              ; 00 both lines released (idle high)
; ---------------- bus monitor: START, and nothing else, moves us
IDLE:   WAIT_COND ., 0, DATA_IN_1      ; 01 SDA released at rest
        WAIT_COND ., 0, DATA_FALL      ; 02
        NOP_DLY   IDLER, 0, CLK_IN_0   ; 03 SCL low: data, not a START
        NOP_DLY   ADDR, 0, ALWAYS      ; 04 SDA fell while SCL high: START
IDLER:  WAIT_COND ., 0, DATA_RISE      ; 05
        NOP_DLY   IDLE, 0, ALWAYS      ; 06 next edge is a fall
; ---------------- address phase: 8 bits, MSB first, at the SCL rises
ADDR:   LOAD_CNT  ., 8                 ; 07
ABIT:   WAIT_COND RESYNC, 32, CLK_IN_0 ; 08 bit setup (master holds SCL low)
        WAIT_COND RESYNC, 32, CLK_IN_1 ; 09 the bit clock
        SHIFT_IN  ., 1                 ; 0A MSB mode: the bit lands in isr[0]
        DEC_JNZ   ABIT, 0, ALWAYS      ; 0B
; isr[7:0] = {A6..A0, R/W}.  One BR_BIT per address bit: imm[5]=1 selects
; isr, imm[6] is the level that ABORTS, imm[4:0] is the isr bit (pe_engine.v
; OP_BR_BIT).  So each line reads "abort if this bit is not what 0x52 wants"
; and a match falls through to the next instruction.
        BR_BIT    RESYNC, 0xA7         ; 0C abort if A6==0   (0x52 = 1010010)
        BR_BIT    RESYNC, 0xE6         ; 0D abort if A5==1
        BR_BIT    RESYNC, 0xA5         ; 0E abort if A4==0
        BR_BIT    RESYNC, 0xE4         ; 0F abort if A3==1
        BR_BIT    RESYNC, 0xE3         ; 10 abort if A2==1
        BR_BIT    RESYNC, 0xA2         ; 11 abort if A1==0
        BR_BIT    RESYNC, 0xE1         ; 12 abort if A0==1
; ---------------- ACK the address, then dispatch on R/W
        WAIT_COND RESYNC, 32, CLK_IN_0  ; 13 the 8th clock's fall
        NOP_DLY   ., 0, ALWAYS, [DATA=LOW]   ; 14 ACK: pull SDA low
        WAIT_COND RESYNC, 32, CLK_IN_1  ; 15 9th clock: master samples ACK
        BR_BIT    RD9, 0xE0             ; 16 R/W = 1 -> the target transmits
        WAIT_COND RESYNC, 32, CLK_IN_0  ; 17 9th fall
        NOP_DLY   ., 0, ALWAYS, [DATA=HIGH]  ; 18 release SDA
; ---------------- master-writer: receive bytes
WBYTE:  LOAD_CNT  ., 8                 ; 19
WB:     WAIT_COND RESYNC, 32, CLK_IN_1 ; 1A the bit clock
        SHIFT_IN  ., 1                 ; 1B
WBSTOP: WAIT_COND IDLE, 2, CLK_IN_0    ; 1C no fall within 1 bit = STOP
        BR_BIT    WB1, 0xE0            ; 1D was this bit 1?
        NOP_DLY   WBN, 0, DATA_IN_0    ; 1E still 0: an ordinary 0 bit
        NOP_DLY   IDLE, 0, ALWAYS      ; 1F SDA rose while SCL high: STOP
WB1:    NOP_DLY   WBN, 0, DATA_IN_1    ; 20 still 1: an ordinary 1 bit
        NOP_DLY   ADDR, 0, ALWAYS      ; 21 SDA fell while SCL high: START
WBN:    DEC_JNZ   WB, 0, ALWAYS        ; 22
; ---------------- ACK the data byte and take the next one
        NOP_DLY   ., 0, ALWAYS, [DATA=LOW]   ; 23
        WAIT_COND RESYNC, 32, CLK_IN_1 ; 24
        WAIT_COND RESYNC, 32, CLK_IN_0 ; 25
        NOP_DLY   ., 0, ALWAYS, [DATA=HIGH]  ; 26 release SDA
        PUSH_RX   WBYTE, 0             ; 27 isr[7:0] -> RX FIFO, next byte
; ---------------- master-reader: transmit bytes
RD9:    WAIT_COND RESYNC, 32, CLK_IN_0 ; 28 the ACK clock's fall
        NOP_DLY   ., 0, ALWAYS, [CLK=LOW]    ; 29 STRETCH: hold SCL low
        POP_TX    RESYNC, 1, NEVER     ; 2A byte ready: fall through; empty:
                                       ;    abandon the read (SCL is held low
                                       ;    here, so a stall would park the
                                       ;    bus until a host write)
        NOP_DLY   ., 2, TIMER_EXPIRED  ; 2B one full bit period of visible
                                       ;    stretch (2*600/2 = 600 cycles)
RDBYTE: LOAD_CNT  ., 8                 ; 2C
RDB:    SHIFT_OUT ., 1                 ; 2D drive the next bit (SCL is low)
        NOP_DLY   ., 0, ALWAYS, [CLK=HIGH]   ; 2E release SCL
        WAIT_COND RESYNC, 32, CLK_IN_1 ; 2F the master samples the bit
        WAIT_COND RESYNC, 32, CLK_IN_0 ; 30
        DEC_JNZ   RDB, 0, ALWAYS       ; 31
        NOP_DLY   ., 0, ALWAYS, [DATA=HIGH]  ; 32 hand SDA to the master
        WAIT_COND RESYNC, 32, CLK_IN_1 ; 33 9th clock
        SHIFT_IN  ., 1                 ; 34 sample the master's ACK
        BR_BIT    RDN, 0xE0            ; 35 1 = NACK: the master is done
        WAIT_COND RESYNC, 32, CLK_IN_0 ; 36
        NOP_DLY   RD9, 0, ALWAYS       ; 37 next byte (stretch, POP_TX)
RDN:    NOP_DLY   IDLE, 0, ALWAYS      ; 38 NACK: back to the bus monitor
; ---------------- abort: release the bus, wait for it to be released
RESYNC: SET_PINS  IDLE, 0x0F           ; 39 both lines released
