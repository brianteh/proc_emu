# I2C roles — what the engine is, and what it demands of the peer

Two directions exist, and they are separate programs because the engine's
relationship to SCL is opposite in each.

| Role | Program | Who owns SCL |
|---|---|---|
| **Target** (slave/peripheral) | `programs/i2c_target.asm`, engine 0 | the master. The engine only *reads* SCL (`CIN`) and pulls it low to stretch. |
| **Controller** (master) | `programs/i2c_master.asm`, engine 1 | the engine: `CODEC` auto-clock (0x150) pulses SCL per bit, one-shot transaction. |

Both are open-drain on both lines: at the chip top the host must set
`PIN_CLASS` bits 5 and 6 (`0x60`), and "drive high" is a release, never a
pull-up. vpins 5..12 are the uio pins; vpins 0..4 are read-only decodes of
`ui_in[]` and cannot be driven, so a `DATA`/`CLK` map below 5 is a silent dead
bus (`src/pe_top.v:609-622`).

## Target: the wire contract

* 7-bit address `0x52`, MSB first, `isr[7:0] = {A6..A0, R/W}`. ACK on the 9th
  clock for that address, NACK (release) for anything else.
* Every bit is taken off the master's clock: sample SDA at the SCL **rise**,
  ACK/release at the SCL **fall**. The write direction never holds SCL.
* Read direction: after the address ACK the target holds SCL low, fetches the
  byte and releases. Stretch measured in the last run: 618 cycles against a
  nominal 300-cycle low phase (`BIT_PERIOD` 600 = 100 kHz at 60 MHz). That
  number is a **log line, not an assertion** — the test asserts
  `low > HALF + QUARTER` (>450 cycles) and, for the empty-FIFO case
  `held <= BP`; a peer BFM that stretched differently would change the logged
  value without failing.
* Bus state lives in the bus monitor, which needs the bus idle-high (SDA
  released) and then an SDA fall to re-arm; the monitor waits for ever on
  purpose, an unaddressed target is allowed to sit idle.

## Measured SDA hold time — a demand on the master

The per-bit loop has no "wait for two events", so it reads SDA twice: at the
SCL rise (the bit) and again a few cycles after the fall, to tell a data bit
from a START/STOP. The second read is the constraint:

* **`HD_DAT` = 6 engine cycles = 100 ns at 60 MHz works; 5 cycles breaks the
  byte** (the target parses the post-fall SDA change as START or STOP, so the
  data byte is never ACKed). Measured on this bench, `BIT_PERIOD` 600, by
  sweeping the master BFM's hold; `verif/top/test_i2c_target.py::
  test_target_sda_hold_zero` pins the losing end of it.
* The I2C standard allows `t_HD;DAT` = 0 ns (standard/fast mode) or 900 ns
  (fast-mode plus): **a master that changes SDA exactly on the falling edge
  will lose its byte.** The target recovers by itself (releases both lines,
  re-arms), so it is a lost transaction, not a stuck bus.
* **Demand:** hold SDA at least 100 ns (≥ 6 cycles) after an SCL fall; the
  fast-mode-plus minimum of 900 ns is 9x margin. The controller role
  (`programs/i2c_master.asm`) has *not* been measured against this on the
  wire -- `verif/engine/test_engine.py` judges it against the golden model
  and a behavioural peer only -- so treat that direction as unproven.

## Watchdog budget

`WAIT_COND`/`NOP_DLY` IMM is in *half* bit periods: `IMM * BIT_PERIOD / 2`
cycles, so IMM=2 is one full bit (600 cycles = 10 us at 100 kHz).

* Per-bit waits: IMM=32 → 16 bit periods (9600 cycles, 160 us). Exceeding that
  in a single SCL-low stall abandons the transaction (`RESYNC`).
* The receive loop's escape from a STOP (no SCL fall ever comes): IMM=2, one
  full bit period. It must exceed the SCL-high phase (300 cycles) and expire
  before the next START — `t_BUF` is only 4.7 us at 100 kHz. With the previous
  4-bit-period budget the monitor re-armed after the next address phase had
  gone by and the whole transaction was lost
  (`test_target_stop_then_start_after_half_a_bit`).
* Bus monitor: no watchdog, by design.

**Master-speed window.** The program's `.bit_period` must equal the master's
SCL period in engine cycles (600 = 100 kHz at 60 MHz, 150 = 400 kHz); every
budget above is in those units. At the matching period the target tolerates a
standard-compliant master: `t_SU;STO + t_BUF + t_HD;STA` = 12.7 us at fast
mode, longer than the one-bit-period escape, and it leaves the bus quiet for
well under 16 bit periods at a time. A master clocked faster than the
programmed period, or one that stalls SCL low for more than 160 us mid-byte,
is abandoned rather than mis-sampled.

## NOT IMPLEMENTED

* 10-bit addresses, general call (`0x00`), device ID; only `0x52` is decoded.
* Multi-master: no clock synchronisation, no SDA arbitration, no arbitration
  lost detection. The stretch is a plain pull-down, not `t_LOW:MEXT`.
* SMBus: no PEC, no block transfers, no SMBus timeout.
* Bus recovery: a line held low by another device is not clocked free.
* Spikes: no deglitching — SDA is read from the synchroniser, so a spike
  shorter than a bit can still be sampled as an edge by the bus monitor.
* No clock stretching in the write direction, and an abandoned RX byte (FIFO
  full) is dropped with a sticky overflow bit rather than NACKed.
* A read with an empty host TX FIFO is **abandoned** (both lines released
  within a few cycles -- the last run logged 18 from the ACK fall, 8 of which
  are its own debounce; that number is a log line, the assertion is
  `held <= BP`), not stretched: the host must queue the byte before the read
  address that consumes it.
