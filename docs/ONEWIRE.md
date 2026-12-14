# 1-Wire (Dallas/Maxim) master — what the engine sends, and what it demands

One program, one wire: `programs/onewire_master.asm` (engine 0, 52 of the 64
program words) drives a single open-drain **DATA** line as a 1-Wire master,
finds out whether anything answers, sends a ROM command and a function
command, and reads two bytes back into the host RX FIFO.

| Piece | File |
|---|---|
| Master program | `programs/onewire_master.asm` |
| Independent slave BFM + wire assertions | `verif/top/test_onewire.py` |
| Pin map | DATA `vpin 5` (`uio[0]`), `DIN` 5 back into the engine; CLK/AUX unused |

The wire is open-drain with an **external pull-up** (typ. 4.7 kΩ): the chip
has none, it only releases, and the bench models the pull-up ideally —
`ext_uio` returns `0xFF` the instant the BFM stops pulling, so no rise time,
no RC and no pull-up value appears in any number below. **Released = HIGH**
(this project's convention), driving low is dominant. Everything the engine
sends is a `SET_PINS` with the DATA output enabled, and the 1-Wire slots are
bit-banged — `SHIFT_IN`/`SHIFT_OUT` with a count of 1 read and write one bit
and shift the OSR/ISR, which is what makes an 8-bit loop possible at a slot
rate that is not the engine's bit period.

## The sequence the program runs

1. **Idle** — DATA released.
2. **Reset pulse** — DATA driven low for 8 × `NOP_DLY 240` half-bits.
3. **Presence window** — release, wait 65.9 µs, `SHIFT_IN ., 1` samples the
   line once (`isr[7]` in LSB-first mode), `BR_BIT` reads it. Then the program
   keeps quiet for another 180 µs so the first slot starts after the whole
   60..240 µs window, never on top of the slave's presence pulse. The sample
   is a **single level read**, which is where its limit lives: a legal device
   (t_PDH ≤ 60 µs, t_PDL ≥ 60 µs) is low at 65.9 µs, so the margin against the
   earliest legal pulse is **5.9 µs** — but a device that has not asserted yet
   is reported absent (Risks 3, and `test_onewire_late_presence_is_not_detected`
   runs that case).
4. **Two command bytes, LSB first** — `POP_TX` takes a byte from the engine TX
   FIFO and the loop spends 8 slots on it: `BR_BIT` on `osr[0]` picks the
   write-1 or the write-0 slot, and the `SHIFT_OUT ., 1` that drives the bit
   also shifts the byte. `POP_TX <target>, 1, NEVER` ends the phase when the
   FIFO is empty, so the **host** decides how many command bytes go out. The
   test queues the DS18B20 sequence: `0xCC` (SKIP ROM) then `0xBE` (READ
   SCRATCHPAD).
5. **Two read bytes** — 16 read slots, one bit each: drive low, release, wait,
   `SHIFT_IN ., 1` samples at **10.0 µs**, wait out the rest of the slot. The
   eight single-bit samples land LSB-first in `isr[7:0]`, so `PUSH_RX` hands the
   host the byte the slave sent. The read loop is duplicated once: the LSB-first
   receive funnel keeps only the last 8 bits, so two bytes cannot share one
   16-bit loop.
6. **Halt.** On **no presence** the program samples the idle line as one byte
   (`0xFF` = "no device") and halts, so the host sees a different count *and* a
   different value from the success path.

## Measured slot timings at 60 MHz

`BIT_PERIOD = 32` cycles (533 ns). Every delay is in half-bit units
(`IMM × BIT_PERIOD / 2`, `docs/ISA.md`), i.e. 16 cycles = 0.267 µs. Measured on
the wire by `verif/top/test_onewire.py` (numbers are engine cycles; µs at the
60 MHz ASIC target):

| Window | Cycles | µs @60 MHz | Spec |
|---|---|---|---|
| Reset pulse, DATA low | 30758 | 512.6 | ≥ 480 |
| Presence pulse, slave (BFM) | 3600..9000 after release | 60.0..150.0 | master detects in 60..240 |
| Release → first slot | 14774 | 246.2 | ≥ 240 (window closed) |
| Write-1 slot low | 132 | 2.20 | 1..15 |
| Write-0 slot low | 3832 | 63.9 | ≥ 60 |
| Read slot low | 132 | 2.20 | 1..15 |
| Read sample, after the falling edge | 600 | 10.0 | ≤ 15 |
| Slot period (fall → fall) | 3966..4101 | 66.1..68.4 | 60..120 |
| Recovery (release → next fall) | 138..3969 | 2.3..66.2 | ≥ 1 |

32 slots are emitted: 16 write (6 of them long-low, which is exactly the
number of 0 bits in `0xCC`/`0xBE`) and 16 read.

Two notes that matter when reading these numbers:

* **Which rows are measured.** The pull-down rows (reset, slot lows, periods,
  recoveries) and the presence pulse are read off the wire by the BFM. The two
  **sample instants** are not wire edges, so they are computed from the
  instruction stream and then bounded from both sides:
  `test_onewire_read_slot_sample_window` releases a read 0 at 7 µs, which must
  break every byte, so the read sample is inside **(7, 15] µs**; moving the
  BFM's own `T_READ_PROBE` to 597 cycles breaks the byte and at 600 it does
  not, which places the sample at **598..600 cycles = 10.0 µs**. That is
  **5.0 µs below** the standard's 15 µs limit (a DS18B20 guarantees a read 0
  stays low for ≥ 15 µs) and **3.0 µs above** the 7 µs failure probe.
* **Cycles are the unit, and the program is written on the 60 MHz grid.** The
  cocotb bench clocks this chip at 100 MHz (`verif/top/tb_top.v`), so a
  simulated microsecond is not a wire microsecond; the test converts the
  standard's windows at 60 MHz, the same convention `test_i2c_target.py` uses
  when it reads `BIT_PERIOD = 600` as a 100 kHz bus. On real silicon at 60 MHz
  the µs column is the wire.
* The one **68.4 µs** slot period is the byte boundary: the write loop adds a
  2.1 µs inter-byte gap after the 8th bit. Still inside 60..120 µs.

## PIN_CLASS is host configuration, not a program field

1-Wire DATA must be open-drain. The class lives in the chip register
`PIN_CLASS` (`0x0C`, one bit per vpin), which **no program can set** — the
`.pin_class 0x20` directive in the program only records the requirement in
`build/onewire_master.cfg.json`. The host must write

```
0x0C = 0x20        # bit 5 = vpin 5 open-drain
```

**before the engine runs.** Without it the line is push-pull: the engine's
"drive high" is a real high, the chip top routes its own level back to `DIN`
(`src/pe_top.v`, the non-open-drain branch), the slave's presence pulse never
reaches it, and the master correctly reports "no device" — which looks exactly
like a 1-Wire protocol bug. `test_onewire_pushpull_class_reports_no_device`
runs that case on purpose: 4356 cycles of push-pull high, presence emitted by
the slave, no device reported.

vpins 5..12 are the `uio` pins; 0..4 are read-only decodes of `ui_in[]` and
cannot be driven, so a DATA map below 5 is a silent dead bus.

## What is NOT implemented

* **SEARCH ROM (0xF0)** and the ROM search state machine (bit-triplet
  reads + discrepancy tracking). Only SKIP ROM is meaningful here.
* **Multi-drop addressing**: `MATCH ROM (0x55)` and multiple devices. The
  bench bus has exactly one slave; there is no collision/discrepancy handling.
* **Parasitic power** (strong pull-up after a CONVERT command, 2-wire vs
  3-wire). The program never drives a strong pull-up; it only releases.
* **Overdrive speed** (a 1-Wire rate selected by an overdrive reset pulse).
  One speed only: the standard-rate slots above.
* **CRC-8** over the 64-bit ROM code or the 9-byte scratchpad. The program
  reads 2 bytes and stops; `CRC_OP` exists in the ISA but is not wired in here,
  so a bad read is not detected by the *program*.
* **CONVERT T (0x44)** and its conversion time wait. The host can queue 0x44
  instead of 0xBE (the master is command-agnostic), but then the scratchpad
  read would need a ≥ 750 ms delay for a 12-bit conversion, which the half-bit
  delay unit (max 255 × 16 = 68 µs per instruction) can only reach with a
  loop. Not implemented.
* **Alarm search (0xEC)**, **READ POWER SUPPLY (0xB4)**, **WRITE/COPY/RECALL
  SCRATCHPAD**. Any command that is not "write bytes, then read bytes" needs a
  new state machine.
* **Bit-level bus-abuse recovery**: a slave that holds the line low for ever
  (e.g. a stuck device) is not detected. Every delay in the program is a fixed
  `NOP_DLY` (no `WAIT_COND`), so the master cannot stall — but it also cannot
  tell a stuck line from a busy one. The bench's bounded wait
  (`run_until_halted`) turns a stalled engine into a failure, not a spin.

## How to run

```bash
# the assembler is the only build step the test needs (~1 s)
nix develop -c python3 tools/asm.py programs/onewire_master.asm -o build/onewire_master
#   (or `make asm`, which also assembles every other program and the selftests)

# the module, through the suite's lock like every other top-level run
nix develop -c bash tools/with_lock.sh verif-top sh -c \
  'cd verif/top && make SIM=icarus COCOTB_TEST_MODULES=test_onewire'
```

The test loads the *assembled* image (`build/onewire_master.bin`), so
re-running it after editing the program without reassembling tests the old
bytes.

Five cases:

| Test | What it pins |
|---|---|
| `test_onewire_rom_and_scratchpad_read` | (a) reset ≥ 480 µs and the presence window; (b) a device is found; (c) every slot's low/period/recovery windows; (d) the two bytes read; (e) LSB-first both ways |
| `test_onewire_silent_bus_reports_no_device` | (b) negative case: no presence pulse → one `0xFF` byte, no command sent |
| `test_onewire_late_presence_is_not_detected` | (a)+(b) a present slave whose pulse starts at 90 µs, past the master's sample: it must be reported absent (`0xFF`, no slots) — the executable form of Risks 3 |
| `test_onewire_read_slot_sample_window` | (c) the slave releases a read-0 at 7 µs, so every 0 bit reads as 1 (`0x8E/0x31` → `0xFF/0xFF`) unless the master samples inside the standard's 15 µs |
| `test_onewire_pushpull_class_reports_no_device` | the PIN_CLASS requirement above |

Five cases. The simulated time is **not** the same for all of them: the
no-device paths halt as soon as the sample says nobody is there, so they never
emit a slot. Measured (engine cycles are the 60 MHz grid; the bench itself
clocks the chip at 100 MHz, so a simulated microsecond is not a wire
microsecond):

| Case | Engine cycles to halt | @60 MHz | Bench sim time @100 MHz | Icarus wall time |
|---|---|---|---|---|
| full transaction (reset + 32 slots) | 172 900 (logged 173 280) | 2.88 ms (logged 2.89) | ~1.73 ms | 13–16 s |
| silent bus / late presence / push-pull | 35 116 (logged 38 988) | 0.585 ms (logged 0.65) | ~0.35 ms | 5–6 s |

The true halt is the wire's last activity plus the final `NOP_DLY`/`HALT_IRQ`;
`run_until_halted` polls the status register every 4 000 cycles, so the figure
it logs is an upper bound up to 4 000 cycles (~67 µs on the 60 MHz grid) later
than the real one — hence the two numbers per cell. The whole module is
~45 s with Icarus in this five-case configuration, before lock queueing.

The BFM is independent of the program: it is a DS18B20-shaped state machine
(wired-AND bus, 480 µs reset detect, presence at 60 µs for 90 µs — both a
per-test knob — write bits sampled 20 µs into the slot, read bits driven from
the falling edge) that decodes the command bytes off the wire itself. It reads
only `BIT_PERIOD` and the pin map out of `build/onewire_master.cfg.json`; the
PB/slot numbers the program is written on are never restated in the test. The
one exception is the PIN_CLASS mask, which it takes from the program's own
`.pin_class` directive **with no fallback** and then asserts it equals
`1 << 5`: a deleted directive assembles to `pin_class: 0` and fails that
assert, and a directive that names another pin fails it too (the assembler
rejects vpins 0..4 and 13..18 outright), so the bench cannot silently
substitute the right mask for a wrong program.

## Risks, in order

1. **The 10.0 µs read sample has 5.0 µs of margin** against the standard's 15 µs
   sampling limit (a DS18B20 guarantees a read 0 stays low for at least 15 µs
   after the falling edge). It is measured, not assumed: the sample instant is
   bracketed to 598..600 cycles, and `test_onewire_read_slot_sample_window`
   fails if it moves *earlier* than 7 µs (the slow-slave probe); the success
   case, whose slave holds a read 0 for the full 15 µs, fails if it moves past
   15 µs. The remaining exposure is the other side — a
   slave that releases a read 0 *earlier* than the standard allows, which no
   legal device does, and the BFM's own 15 µs hold, which is 5 µs away.
2. **The command bytes come from the host TX FIFO.** The master is therefore
   "SKIP ROM, then whatever the host queued" rather than a program that names
   0xCC itself; a host that queues one byte, or three, changes the wire traffic
   (see step 4). The register-level consequence: this is a host-driven master,
   not a self-contained one.
3. **Presence is one level sample, not a pulse-width measurement.** The program
   samples once at 65.9 µs, which is 5.9 µs inside the earliest legal pulse
   (t_PDH ≤ 60 µs, t_PDL ≥ 60 µs → low from [60, 120] µs at the earliest). A
   device that asserts *later* than 65.9 µs — outside t_PDH, or a long RC edge —
   is therefore reported as absent, and `test_onewire_late_presence_is_not_detected`
   runs exactly that case (pulse at 90 µs, present, reported `0xFF`) and passes
   today. The skip-ROM sequence itself is robust to the miss; the "device found"
   flag is not. Detection could be made pulse-based instead of single-sample
   with `WAIT_COND NODEV, <IMM>, DATA_IN_0`, but the watchdog is
   `IMM × BIT_PERIOD / 2` with an 8-bit `IMM` — 255 × 16 = 4 080 cycles = 68 µs
   at BP=32 — so a single instruction cannot cover 240 µs (`IMM = 900` is not
   encodable); it would take ~4 chained `WAIT_COND`s (225 × 4 = 240 µs), and
   this program has 12 of its 64 words free. Not implemented.
