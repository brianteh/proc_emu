# PS/2 device — both directions, bit-banged by two programs

Two programs, one open-drain two-wire bus:

| Role | Program | Words | Test |
|---|---|---|---|
| Device → host (keyboard to a 8042) | `programs/ps2_device_tx.asm` | 24 / 64 | `test_device_to_host_frames`, `test_device_idles_with_an_empty_tx_fifo` |
| Host → device (8042 to keyboard, incl. ACK) | `programs/ps2_device_rx.asm` | 35 / 64 | `test_host_frame_acknowledged`, `test_host_frame_with_bad_parity_is_not_acknowledged` |

Both run on engine 0 and are judged by `verif/top/test_ps2.py`, an
independent host BFM. The BFM reads `build/<stem>.cfg.json` through
`harness_top.load_program`, so the pin map, the bit period and the identity
of the program come from the assembled image, not from a constant in the test.

| Wire | vpin | Top pin | Engine slot | Open-drain |
|---|---|---|---|---|
| DATA | 5 | `uio[0]` | `DATA` output / `DIN` input | yes |
| CLK | 6 | `uio[1]` | `CLK` output / `CIN` input | yes |
| AUX | 31 | none | unbound | n/a |

`BIT_PERIOD = 600` core clocks for both. At the 60 MHz ASIC target that is
10.0 µs / ~99 kHz; the simulation bench runs 100 MHz, so the same bytes
measure 6.05 µs / ~166 kHz there. A real PS/2 device runs 10–16 kHz;
`BIT_PERIOD` is the one knob, chosen at 600 because the I2C and UART programs
already use it and every number in this repo then lines up.

## The bus model — the bit value is the line level

Both lines are **open-drain with an external pull-up**. The chip has none: it
can pull a line low or release it. `PIN_CLASS` is host configuration
(register `0x0C`, one bit per vpin). `tools/asm.py` has no directive that
writes it, but it does record `.pin_class 0x060` in `cfg.json`, and the bench
writes `0x0C = 0x60` (vpins 5 and 6) and reads it back **before** it starts
the engine. Without it the pins are push-pull: a released line would be driven
high into the peer, which is electrically wrong and also invisible to a wire
decode that expects "released = high". A push-pull line that fights the peer
is the classic "idle passes, every frame fails" cause; the bench pins the
class so it cannot happen quietly.

NRZ on a wired-AND line:

```text
wire high (nobody pulls)  = 1
wire pulled low by anyone = 0
```

That one sentence *is* the SET_PINS encoding for a bit cell (`IMM[0]` = DATA
level, `[1]` = DATA oe, `[2]` = CLK level, `[3]` = CLK oe; on an open-drain
vpin only level 0 with oe 1 reaches the wire and the top masks a release to
`uio_oe = 0` — `src/pe_top.v`, "pin resolution"):

| Cell content | DATA slot | CLK slot | `SET_PINS` IMM |
|---|---|---|---|
| bit 0 | pull low | pull low | `0x02 \| 0x08` = `0x0A` |
| bit 1 | release | pull low | `0x03 \| 0x08` = `0x0B` |
| idle / between frames | release | release | `0x0F` |

## Frame format

```text
cell #   0     1  2  3  4  5  6  7  8    9       10
        start  b0 b1 b2 b3 b4 b5 b6 b7  parity  stop
value     0    LSB-first byte bits        ODD      1
```

11 clock cells, no more and no less. In the device→host direction the device
owns CLK and generates it; the host samples DATA on each rising edge. In the
host→device direction the host owns CLK and the device samples DATA on each
rising edge; the device answers a good frame with an ACK clock.

## Device → host: `ps2_device_tx.asm`

One byte from the engine TX FIFO per frame, then `POP_TX` waits for the next
byte with both lines released.

1. **Inhibit / request-to-send.** `SET_PINS 0x0A` pulls CLK (and DATA, the
   start bit) low for `NOP_DLY 20` = 10 bit periods. A host reads a clock held
   low that long as "this device wants to send". The inhibit *is* cell 0: the
   start bit is already on DATA when the clock is released, so the host
   samples start = 0 on the inhibit's rising edge.
2. **Release.** `NOP_DLY 1, TIMER_EXPIRED, [CLK=HIGH]` — the side-set releases
   CLK at the issue cycle; the host samples the start bit here.
3. **Eight data bits, LSB first.** Each cell is
   `SHIFT_OUT ., 1, ALWAYS, [CLK=LOW]` (the bit leaves the OSR and DATA changes
   in the same instruction that pulls CLK low, i.e. *at* the falling edge),
   `NOP_DLY 1` (the half-bit CLK-low phase), then
   `NOP_DLY 1, [CLK=HIGH]` (the half-bit high phase the host samples in).
   `DEC_JNZ` loops eight times. "Data valid on the falling edge" therefore
   holds by construction, with a full high phase of margin either side of the
   host's rising-edge sample.
4. **Parity, odd.** The ISA has no XOR, so the parity bit comes out of the CRC
   datapath used as a 1-bit LFSR: `.crc_poly 1`, `.crc_ctrl 0x081` (width 1,
   feed on drive) makes `crc_step == crc ^ bit`, so feeding the eight data
   bits leaves residue == XOR(byte) == "the byte has an odd number of ones".
   `CRC_OP ., 2` verifies against `.crc_resid 0`, so `CRC_OK` = even weight =
   the odd parity bit must be **1**. Two branch paths, both of which put a
   full parity cell on the wire:

   | Byte weight | `CRC_OK` | Path | Parity cell `SET_PINS` | Wire bit |
   |---|---|---|---|---|
   | odd (1, 3, 5, 7 ones) | 0 | fall through | `0x0A` (DATA low + CLK low) | 0 |
   | even (0, 2, 4, 6, 8 ones) | 1 | `PONE` | `0x0B` (DATA released + CLK low) | 1 |

5. **Stop.** `SET_PINS 0x0B` (DATA released, CLK low), a `NOP_DLY 1` low half,
   `NOP_DLY 1, [CLK=HIGH]` rise. Then `SET_PINS 0x0F` releases both lines,
   one bit period of idle, and back to `FRAME`.

Measured on the wire by the bench, six-byte list `0x00 0x01 0x55 0xAA 0x1C
0xE3`:

```text
cell period 605..614 core cycles over 54 in-frame boundaries
            = 10.08..10.23 us at 60 MHz (97.7..99.2 kHz)
            =  6.05..6.14 us in the 100 MHz simulation
inhibit / start cell low phase: 6004 cycles (10.0 bit periods)
inter-frame idle high: 914 cycles (>= half a bit period)
```

The per-cell stretch above 600 is instruction dispatch (fetch/decode between
the two half-bit delays), not a clocking error; the test asserts
±BIT_PERIOD/8 and measures only the nine data/parity/stop boundaries inside a
frame. The start cell is deliberately *not* a nominal cell — its low phase is
the inhibit — so it is bounded separately (>= 10 bit periods) instead of being
fed into the period average.

## Host → device: `ps2_device_rx.asm`

The host owns CLK, so every sample is taken off the peer's own clock, never a
timer: `WAIT_COND CLK_FALL`, `WAIT_COND CLK_RISE`, `SHIFT_IN ., 1` samples the
DATA line at the instruction's issue tick — the same construction as
`programs/spi_slave.asm` and `programs/i2c_target.asm`.

1. **Frame start = the inhibit, not a plain edge.** After any CLK falling edge
   the program waits one bit period (`NOP_DLY 2, TIMER_EXPIRED`) and checks
   that CLK is still low (`CLK_IN_1` false). A data bit's low phase is only
   half a period, so only a long low (the host's inhibit) survives; any
   ordinary pulse sends the monitor back to `MON` with a
   `WAIT_COND MON, 64, CLK_RISE` watchdog. That keeps a stray edge — including
   the pulses this program makes for its own ACK — from desynchronising the
   receiver, and it is why a refused frame can be drained instead of being
   re-parsed as garbage. Once the inhibit is confirmed, the start bit is
   checked too: `NOP_DLY MON, 0, DATA_IN_1` refuses a frame whose start bit
   reads 1. DATA is stable from the inhibit until the first data cell's
   falling edge, so that sample is race-free. Such a frame is aborted before
   any data cell is parsed, not drained: the rest of the host's pulses reach
   the monitor and it re-arms on its watchdog, but no ACK is made and nothing
   is pushed.
2. **Eight data bits.** `LOAD_CNT 8`; per bit `WAIT_COND CLK_FALL`,
   `WAIT_COND CLK_RISE`, `SHIFT_IN ., 1`, `DEC_JNZ`. In LSB-first mode the
   funnel is `isr <= {isr[31:8], bit_i, isr[7:1]}`, so the byte ends at
   `isr[7:0]` with the first wire bit at `isr[0]`.
3. **Parity is judged on the wire, not shifted into the ISR.** The eight data
   bits also feed the 1-bit CRC; `CRC_OP ., 2` against `.crc_resid 1` leaves
   `CRC_OK` = "the byte has an odd number of ones". On the parity cell's
   rising edge the required bit is compared with the actual level using the
   `DATA_IN_0`/`DATA_IN_1` condition codes (odd-weight byte → the parity bit
   must be 0, even-weight → 1). A wrong parity takes `PBAD`, which drains the
   stop cell and returns to the monitor: **no ACK, nothing pushed**.
4. **Stop bit.** `WAIT_COND` for the stop cell's fall and rise, then
   `NOP_DLY MON, 0, DATA_IN_0`: a stop bit of 0 is a framing error, refused.
5. **ACK.** Half a bit period after the stop bit's rising edge (so the host
   reads the stop at 1 before the ACK starts): `[DATA=LOW]` pulls DATA low,
   `[CLK=LOW]` one instruction later takes the clock, `NOP_DLY 2` holds the ACK
   cell for one bit period, `[CLK=HIGH]` releases the clock — the host reads
   DATA = 0 on that rising edge — then `NOP_DLY 2`, `[DATA=HIGH]`, and
   `PUSH_RX ., 0` hands `isr[7:0]` to the RX FIFO. Back to `MON`.

### Why the byte is *not* shifted a ninth time

The obvious implementation shifts the parity bit too and pushes lane 1
(`PUSH_RX ., 1` = `isr[15:8]`). That does not work with this funnel, and it
is the defect the first revision shipped: a 9th LSB-first sample writes
`bit_i` to `isr[7]` and shifts the byte *down* into `isr[7:1]` — it loses bit
0 and `isr[15:8]` stays zero. So the FIFO received `0x00` for every ACKed
frame while the CRC (fed independently in `rx_sample_bit`) still said the
parity was good. The run that found it printed

```text
AssertionError: the engine RX FIFO holds ['0x0', '0x0'], want ['0x1c', '0x41']
```

There is no XOR and no lane join in the ISA, so a byte that has been shifted
down cannot be re-assembled; the fix is to keep the byte in `isr[7:0]` and
compare the parity *level* with a condition code instead of shifting it.

## Defects found by this bench, and what each looked like

All three were in the *programs* (`ps2_device_tx.asm`,
`ps2_device_rx.asm`). No RTL or harness change was needed, and none of the
fixes weakens an assertion.

1. **TX: the parity-0 cell had no falling edge.**
   `SET_PINS 0x0E` is DATA level 0 + CLK level **1** — it drove a parity 0 as
   DATA low *and left CLK high*. For odd-weight bytes (0x01, 0x1C, 0xE3) the
   parity cell therefore vanished: 10 cells instead of 11, plus DATA moving
   inside the previous cell's clock-high phase. The bench said
   `only 63 CLK falling edges ... want 66`.
2. **TX: a parity 1 came out as DATA low.** Both branches wrote the same
   `SET_PINS 0x0E`, which pulls DATA low and leaves CLK high. So the parity-1
   path drove a wire 0 (it should have been a release), and the parity-0 path
   had the right DATA level but no falling edge — defect 1 above. The bench
   said `frame 0 (0x00, 0 ones) carries parity 0, want 1`. The level of a
   bit *is* the line level; the correct constants are `0x0A` (bit 0: pull
   low) and `0x0B` (bit 1: release), both with CLK low.
3. **RX: `PUSH_RX ., 1` pushed a zero**, as described above.

The test had defects too, and they are worth recording because this is the
kind that hides a bug:

- The "bus stays released after a refused frame" window used to start at
  `mark + 12*BP`, an offset that still lands inside the frame's own tail. It
  now starts where `send_host_frame` returned (both lines already released).
  A window that watches the peer's drive instead of the chip's pull-down is
  how a green-looking check misses the thing it was written for.
- `data_from_chip` was only sampled on the ACK's falling edge, so on a refused
  frame it stayed at its default `False` and that assertion could not fail.
  It now accumulates the chip's DATA pull-down on every capture.
- The "no clock edge after a refused frame" check compared two *cumulative*
  counters; a device ACK adds one fall and one rise, so `rises == falls` was
  satisfied by the very thing it meant to exclude. It now snapshots both
  counts at the end of the frame and asserts neither moved.
- The negative list only held two even-weight parity errors, so both refusal
  instructions at `0x11` (even weight) and `0x13` (odd weight) could be muted
  invisibly, and the stop (`0x19`) and start (`0x05`) checks were never fed a
  bad frame at all. Those four cases now exist; muting any one of the checks
  fails the suite.

## What the tests assert, and what would kill each assertion

| Check | Kills |
|---|---|
| 11 cells per frame, cell 0 = 0, cell 10 = 1, LSB-first byte assembly | missing inhibit/start, stop bit low, MSB-first codec |
| Odd parity, judged by a hand-written `popcount8` shift-and-add oracle (not `int.bit_count()`, nothing from the DUT), over bytes of both parities | either parity branch inverted, or a parity branch made unconditional |
| DATA constant from a cell's falling edge to the next falling edge (low phase *and* high phase) | moving the `[CLK=LOW]` side-set off the `SHIFT_OUT`, or a `SET_PINS` that changes DATA while CLK is high |
| The decoded byte sequence equals the six bytes queued through `0x19`, TX FIFO drained, RX FIFO empty | replacing `POP_TX` with a literal, a wrong bit order |
| Host frame ACKed: the chip pulls CLK low, DATA is 0 at the ACK fall *and* at the rise, and the pull-down is the chip's not the host's; both lines released after | a missed ACK, an ACK from the wrong level, an ACK that never lets go |
| The ACKed byte is read back out of the RX FIFO (`0x1C`, `0x41`) | a byte lane that is not `isr[7:0]` |
| An inverted parity bit of **either** byte weight, a data-bit flip, a stop bit of 0 and a start bit of 1 get **no** ACK, **no** DATA pull, **no** FIFO byte; the next good frame after the complete-frame refusals is still accepted | either parity branch unconditional, the stop or start check dropped, `PUSH_RX` before the check, a refusal path that does not resynchronise |
| No new CLK edge in the ACK window after a refused frame (both cumulative counters snapshotted at frame end) | an ACK that is counted as a matched fall+rise and therefore cancels out |
| Every device→host CLK falling edge in the transcript is the chip's `uio_oe` pull-down | a host drive leaking into the wire log and fabricating the decoded clock |
| The bus is released (both wires high, no chip pull-down) before the first frame, between frames, after a refused frame | a program that parks CLK low |
| Start cell's CLK-low phase >= 10 bit periods; in-frame cell period within `BIT_PERIOD/8` of 600 | a cell that is not two half-bit delays, an inhibit that is not an inhibit |

`test_device_idles_with_an_empty_tx_fifo` is the separate idle case: with an
empty TX FIFO the device must not clock at all, or it would inhibit every
other device on the bus. That case passing while every frame case failed was
the first hint that the failure was in the clock/ACK path, not in the pin
model.

## Limits and gaps (not implemented, on purpose)

- **Odd parity only.** Even-parity and no-parity device variants are not
  implemented; parity is one branch and one `CRC_RESID`.
- **No host-to-device commands.** `0xFF` reset, `0xF4` enable, `0xF3` sample
  rate, `0xED` LED, `0xFE` resend — none are decoded. The RX program accepts a
  frame and ACKs it; it does not act on the command byte.
- **No extended (E0-prefixed) scan codes**, no keyboard byte-set framing, no
  break codes: the TX program sends whatever byte the host queued.
- **No two-device bus.** A keyboard asking for the channel while another
  device owns it (the extra inhibit phases of the arbitration protocol), and
  the host-initiated inhibit/reset handshake, are not modelled.
- **The device generates the ACK clock.** A real 8042 supplies the 11th
  clock and the device only pulls DATA low and releases it. Here
  `ps2_device_rx.asm` also takes CLK low (`[CLK=LOW]`), holds it for a bit
  period and releases it, so the acknowledge is read on a *device-owned*
  rising edge. The bench requires that edge to be the chip's own pull-down,
  so this is a deliberate deviation from the 8042, not an accident. A host
  that clocks the ACK itself would need a different ACK path.
- **Ideal pull-up.** The bench models the wire as
  `host_drive AND NOT chip_pulldown`, with no rise time, no RC and no pull-up
  value. Every number here is edge-to-edge logic time; none of it is an
  electrical budget.
- **Host BFM, not a real 8042.** `send_host_frame` drives the inhibit, then
  DATA inside each CLK-low phase; it checks the ACK level and the FIFO byte.
  Clock stretching and host timing tolerances are out of scope.
- **`BIT_PERIOD` is a knob, not a spec constant.** 600 (10 µs at 60 MHz) was
  chosen to match the other protocols in this repo. The programs only depend
  on "two half-bit delays".
- **The bench is a simulation.** 100 MHz here, 60 MHz ASIC target, 50 MHz
  FPGA. Quote a number together with its configuration and clock, or do not
  quote it.

## Running it

```bash
direnv allow                       # or: nix develop
nix develop -c make asm            # the tests load build/*.bin, so asm first
nix develop -c bash tools/with_lock.sh verif-top \
    sh -c 'cd verif/top && make SIM=icarus COCOTB_TEST_MODULES=test_ps2'
```

While iterating on one case add `COCOTB_TEST_FILTER=<test name>`; for a test
`.py` change only, `make retest MODULE=test_ps2 TEST=<name>` reuses the
compiled design. The whole module takes ~30 s on Icarus here; the last
measured run was `TESTS=4 PASS=4 FAIL=0` after `make asm` rebuilt both
programs (TX 24 words, RX 35).
