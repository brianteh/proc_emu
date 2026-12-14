# MIDI — a byte-level 31250-baud lane, with the DIN electrical layer outside

`programs/midi_tx.asm` (engine 0, **5 words** of the 64-word store) and
`programs/midi_rx.asm` (engine 1, **10 words**) are the MIDI serial lane.
`verif/top/test_midi.py` judges them on the wire and at the host FIFO.

MIDI 1.0 does not add a line code to UART. Every message is a stream of 8N1
characters — start low, eight data bits LSB first, stop high, no parity — at
31250 baud. So the lane is the stock `uart_tx`/`uart_rx` framing with
`BIT_PERIOD = 1920`. What this chip does **not** contain is the MIDI
electrical layer: the 5 mA current-loop driver, the DIN connectors and the
opto-isolator are external (see "Electrical reality and what it is not",
below). The pin is a TTL-level UART, not a MIDI DIN port.

## Baud and configuration

`baud = clock / BIT_PERIOD`, exactly. At the 60 MHz ASIC target
60e6 / 31250 = **1920 cycles/bit exactly** (zero quantization error). At the
50 MHz FPGA target it is 1600; at the 100 MHz simulation bench the same
`BIT_PERIOD = 1920` is 52.08 kbaud in wall-clock time, which is why every
timing assertion in the test is in **cycles**, not nanoseconds. The lane is
built and measured at the 60 MHz configuration:

| Item | Value |
|---|---|
| Data rate | 31250 baud |
| Framing | 8N1: start 0, 8 data LSB first, stop 1, no parity |
| Bit period | 1920 clock cycles at 60 MHz |
| `BIT_PERIOD` register (engine +0x3) | 1920 |
| Mid-bit delay | `(2 * 1920) >> 1` = 1920 cycles (`NOP_DLY ..., 2, TIMER_EXPIRED`) |
| TX pin | `DATA` vpin 8 = `uio[3]`, push-pull |
| RX pin | `DIN` vpin 3 = `ui_in[6]`, input |
| Pin class | none: MIDI TX is push-pull; MIDI RX is an input |
| TX engine | 0 |
| RX engine | 1 |
| CODEC_CFG | 0 on both engines (NRZ, no DPLL, no chaining) |

## Messages: byte stream here, message layer in the host

MIDI messages are 1–3 bytes for the channel-voice and short system-realtime
messages: a status byte in `0x80..0xFF` followed by 0, 1 or 2 data bytes in
`0x00..0x7F`. The engine has no message parser and no message-boundary
detector: `POP_TX` takes the next queued byte and frames it, `PUSH_RX`
delivers each received character unchanged. A host reconstructs messages
from the status byte's implied data length (and running status, if used).

The lane is verified with these message shapes:

| Message | Bytes | Wire characters queued / received |
|---|---|---|
| Note On | 3 | `0x90`, note (0x00..0x7F), velocity (0x00..0x7F) |
| Note Off | 3 | `0x80`, note, velocity |
| Control Change | 3 | `0xB0`, controller, value |
| Program Change | 2 | `0xC0`, program |
| Timing Clock | 1 | `0xF8` |
| Any 1-byte system realtime | 1 | `0xF8`/`0xFA`/`0xFB`/`0xFC`/`0xFE`/`0xFF` |

`0xF0..0xF7` system messages (SysEx, song position, song select, tune
request) are variable-length streams; the lane transmits/receives their bytes
like any other bytes, but nothing in the microcode counts a SysEx length or
recognises its terminator.

## Transmit: the stock frame, and what it costs on the wire

The program is the `uart_tx` shape, unchanged:

```
START:  SET_PINS  IDLE, 0x03          ; DATA=1, oe=1, idle high
IDLE:   POP_TX    ., 0                ; stall until the host queues a byte
        NOP_DLY   ., 2, TIMER_EXPIRED, [DATA=LOW, REBASE]   ; start bit
        SHIFT_OUT ., 8                ; 8 data bits, LSB first
        NOP_DLY   IDLE, 2, TIMER_EXPIRED, [DATA=HIGH]      ; stop bit, loop
```

`SHIFT_OUT` drives its last data bit (d7) at `8 * BIT_PERIOD`, and the stop
instruction issues three fetch cycles after the shift completes, so the stop
edge lands at `9 * BIT_PERIOD + 4` (`17284` cycles) instead of `9 * 1920`.
The measured frame on byte `0x55` (a level change at every slot boundary, so
all nine intra-frame edges are observable):

| Quantity | Measured (cycles) | Nominal |
|---|---|---|
| Edge offsets from the start edge | 1921, 3841, 5761, 7681, 9601, 11521, 13441, 15361, 17284 | `k*1920` (+1 pipeline slot) |
| Slot widths start→d0, d0→d1, … d6→d7, d7→stop | 1921, 1920, 1920, 1920, 1920, 1920, 1920, 1920, 1923 | 1920 |
| Stop edge | 17284 = 9\*1920 + 4 | `9*1920` |

The +1 on every edge is the `SHIFT_OUT` pipeline slot, not drift; the d7
slot is 1923 because the stop instruction's 3-cycle fetch gap adds to it.
Both are small: 1 cycle is 0.05% of a bit period and 3 cycles is 0.16%.
**MIDI 1.0 allows a transmitter ±1% of the bit period (19.2 cycles at
`BIT_PERIOD = 1920`)**, so the stock shape is inside the standard with 15
cycles to spare on the worst slot. The test asserts exactly that bound —
`MIDI_TOL = 19` cycles — and logs the measured widths; it does **not** assert
a ±1-cycle grid, because nothing on a MIDI wire needs one.

That is also why the transmit program is now the stock `uart_tx` shape and
not the earlier variant that ended the frame with a chained width-1 CRC
append (`.chain 1`, `CRC_OP` used purely as a one-bit level source) to make
the stop edge land at `9*BIT_PERIOD + 1`. That append existed only to satisfy
a ±1-cycle assertion; the assertion was the thing that was wrong (it was
~20× tighter than the standard the lane is supposed to meet), so the append
was removed together with `CODEC_CFG[9]`, `CRC_POLY` and `CRC_CTRL` writes,
and the check moved to the standard's ±1%.

For every queued byte the test also asserts the **transition count** equals
the number implied by the ten bits, with every change inside ±19 cycles of
`k*BIT_PERIOD`. A wrong stop edge, a missing edge or an extra pulse inside a
slot fails that check. The next falling edge is asserted to be at least
`10*BIT_PERIOD` after the previous start edge, so the stop bit is never cut
short; the program may idle longer, which MIDI permits between messages.

## Receive: framing check, no autobaud, and a measured rate window

```
RXIDLE: SET_PINS  ., 0x00              ; release every slot (pure input)
WAIT_S: WAIT_COND ., 0, DATA_FALL      ; start edge (no watchdog: waits forever)
        NOP_DLY   ., 1, TIMER_EXPIRED   ; half a bit -> mid start
        NOP_DLY   RXIDLE, 0, DATA_IN_1  ; still high? false start, restart
        NOP_DLY   ., 2, TIMER_EXPIRED   ; one bit -> 1.5T
        SHIFT_IN  ., 8                  ; d0..d7 at their centres
        NOP_DLY   FRERR, 0, DATA_IN_0   ; stop must be high
        PUSH_RX   .                     ; byte -> engine RX FIFO
        NOP_DLY   WAIT_S, 0, ALWAYS
FRERR:  NOP_DLY   RXIDLE, 0, ALWAYS     ; drop, resync from the next edge
```

The receiver is fixed at `BIT_PERIOD = 1920`: every delay is a multiple of
half a bit period measured from the detected start edge, and the samples land
at `1.5T + k*T` — the centres of d0…d7 for a nominal peer. There is no
autobaud, no DPLL (`CODEC_CFG[5] = 0`) and no parity.

The stop check is the instruction after `SHIFT_IN`, so it samples **9.5
nominal bit periods** after the start edge, which is the centre of a nominal
peer's stop bit.

### What the rate tolerance actually is

Two different numbers were previously conflated here. They are separate
capabilities and both are measured (Icarus and Verilator agree; the byte set
is `0x5A, 0x90, 0xFF, 0x00, 0x55, 0x3C`, six characters per case):

| Peer bit period | Error | ≥ 1 idle bit after the stop | Contiguous (one stop bit, no idle) |
|---|---|---|---|
| 1901 | +1.0% (MIDI's transmitter bound) | 6/6 | 6/6 |
| 1920 | nominal | 6/6 | 6/6 |
| 1939 | −1.0% (MIDI's transmitter bound) | 6/6 | 6/6 |
| 2016 | −5.0% | 6/6 | 6/6 |
| 1828 | +4.8% | — | 6/6 |
| 1824 | +5.0% | 6/6 | 0/6 — two garbage bytes (`0xF6`, then a straggler `0xFE` at the end of a 6*BP drain); none of the six sent characters survives |

Only the rows above are driven by `test_midi`; the two rows that used to sit
between 2016 and 1828 (2030 and 1826) came from an ad-hoc probe that is no
longer in the tree, so they were deleted rather than kept as unasserted
numbers. The boundary *between* a passing and a failing contiguous rate is not
asserted either, so a receiver that tolerated slightly more or less contiguous
error would pass this suite.

**What this lane supports:** contiguous characters (exactly one stop bit,
which is how a MIDI transmitter sends a message) decode unchanged for peer
bit periods from **1828 cycles (−4.8%)** up to **2016 cycles (+5.0%)**, and
that range includes MIDI 1.0's own ±1% transmitter tolerance with ample
room. A peer that leaves at least one idle bit after each stop bit is decoded
for the full **±5%**.

**What it does not support:** a blanket "±5% receiver" claim for *contiguous*
traffic. At exactly −5% (1824 cycles/bit) the receiver corrupts or drops
characters. The reason is structural, not a tuning miss:

* the stop check samples at `9.5 * 1920 = 18240…18244` cycles from the start
  edge, and a −5% peer's stop bit is `9*1824 = 16416` → `18240`, so the check
  lands on the *next character's start bit*;
* the receiver must also be back in `WAIT_S` before that next start edge
  arrives at `10*1824 = 18240`, because `WAIT_COND DATA_FALL` latches an edge
  only while it is waiting — an edge that happens during `S_SHIFT` is missed.
  Re-entry is a few cycles after the stop check, so it is late by design at
  −5%: the measured fast boundary is `10*1828 = 18280 ≥` re-entry.

The data samples themselves have more room (`d7` is sampled at `16320` and a
−5% peer's d7 ends at `16416`, ~96 cycles of margin), and the slow side is
limited by the stop check having to stay inside the peer's stop bit
(`9*bp ≤ 18244`, i.e. `bp ≤ 2027`), which is why +5% works and +5.7% does not.
An upper-bound-only receiver could not close the last 96 cycles without
either sampling the stop bit as a ninth bit (the ISR funnel only exposes the
last eight samples, so that would corrupt the byte) or moving the check into
the 96-cycle window that both ±5% peers leave — a window narrower than the
standard's own transmitter tolerance, i.e. not a real capability. So the limit
is stated instead of papered over, and `test_rx_contiguous_rate_window`
asserts it in both directions: contiguous `1828` must decode exactly, and
contiguous `1824` must *not* — a program change that fixes −5% has to come
back to this file and to this table.

A frame with the stop bit held low pushes **nothing** and the next valid frame
is received. That is the refusal path the test deliberately makes falsifiable:
if the `DATA_IN_0` stop check were removed, the low slot would be pushed and
the count assertion fails. `tools/w3_mutants.sh` plants exactly the inverse
(`DATA_IN_0` → `DATA_IN_1`) and requires `test_midi` to go red.

### Wrong baud: content-dependent, and not a claim of refusal

The receiver has no autobaud, so a 28800-baud peer (2083 cycles/bit, 8.3%
slow) is sampled on the wrong slots. The measured outcome is **per byte**,
because whether a mis-sampled frame happens to find a high slot at the stop
check depends on its data:

| Sent at 28800 baud | Received | What it is |
|---|---|---|
| `0x5A` | — | framing rejection, no byte |
| `0x90` | `0x30` | a byte arrives, and it is the *wrong* byte |
| `0xFF` | `0xFF` | every sampled slot is high, so it survives by content |
| `0x00` | — | framing rejection |
| `0x55` | — | framing rejection |
| `0x3C` | — | framing rejection |

`0xFF` arriving intact at 8.3% error is **not** evidence of autobaud, and
`0x30` is not a decoded `0x90`: both are the receiver sampling a fixed grid
on the wrong slots. The lane therefore claims no wrong-baud behaviour beyond
"no autobaud", and the test asserts this table rather than one friendly byte.

## How it is judged

`verif/top/test_midi.py`, six tests, run at the shipped `BIT_PERIOD = 1920`:

| Test | What it proves |
|---|---|
| `test_tx_midi_messages_on_the_wire` | An independent peer decodes 15 characters from the pad (the five message shapes above plus a Note On with two `0x55` data bytes), asserts start 0, stop 1, LSB-first data, the exact queued bytes, the per-frame transition count and slot widths inside MIDI 1.0's ±1% (19 cycles) |
| `test_rx_midi_messages_into_the_fifo` | The same peer drives the message bytes **contiguously** at 1920 cycles/bit; the host reads them back in order from the engine RX FIFO, including a multi-byte status+data message |
| `test_rx_refuses_missing_stop_bit` | A low stop slot is dropped with no push; a valid frame afterwards is received (the mutant above is aimed at this check) |
| `test_rx_five_percent_rate_error_with_one_idle_bit` | 1824 and 2016 cycles/bit, each character followed by one idle bit, decode to the sent bytes |
| `test_rx_contiguous_rate_window` | Contiguous characters decode exactly at ±1% (1901/1939), at +5% (2016) and at the measured fast boundary 1828; contiguous −5% (1824) does not decode, and the receiver takes the next nominal frame |
| `test_rx_wrong_baud_is_not_autodetected` | The 28800-baud table above, byte by byte, then a 31250 frame received (no autobaud, no silent refusal claim) |

Both simulators were run with the module selected, in a lane-private build
directory (several agents share this tree, so the shared `results.xml` is
not used):

```
nix develop -c bash -c 'cd verif/top && \
  SIM_BUILD=sim_build/midi COCOTB_RESULTS_FILE=results_midi.xml \
  timeout 900 make SIM=icarus COCOTB_TEST_MODULES=test_midi'
nix develop -c bash -c 'cd verif/top && \
  SIM_BUILD=sim_build/midi COCOTB_RESULTS_FILE=results_midi.xml \
  timeout 900 make -B SIM=verilator COCOTB_TEST_MODULES=test_midi'
```

The numbers in this file come from those runs. The mutation check for this
lane is the MIDI entry in `tools/w3_mutants.sh` (`make mutants` runs it as
part of the suite).

## Electrical reality and what it is not

**This is not a MIDI DIN port and nothing here claims MIDI electrical
compliance.** The chip pin is a TTL-level UART: idle high, start low, 8 data
bits, stop high. MIDI's electrical layer is a 5-pin DIN **current loop** at
5 mA with an **opto-isolator on every receiver**. That layer must be built
externally:

### Transmit side (chip `DATA` = vpin 8, push-pull)

The chip drives a TTL level; the standard MIDI-out current-loop driver is two
220 Ω resistors around a 5 V source:

```
+5 V ---- 220 Ω ---- DIN pin 4
chip DATA -- 220 Ω -- DIN pin 5
GND ---------------- DIN pin 2
```

When `DATA` is low, current flows through the loop (logic 0); when high, no
current flows (logic 1). DIN pins 1 and 3 are not connected. A real MIDI
transmitter also has the receiver's opto input in the loop, so the actual
current is set by the two 220 Ω resistors and the opto's forward drop; the
chip only supplies the TTL waveform that switches it. **Do not connect a DIN
plug directly to the pin**: the pin is push-pull and has no current limiting,
and a mis-wire can destroy it.

### Receive side (chip `DIN` = vpin 3, input)

The receiver must be opto-isolated; the chip has no opto. A 6N138-class
optocoupler (or an H11L1/PC900-class part with a logic output) is the usual
circuit:

```
DIN pin 4 -- 220 Ω -- 6N138 anode (pin 2)
DIN pin 5 ---------- 6N138 cathode (pin 3)
6N138 output (pin 6, open collector) -- pull-up (4.7 kΩ) -- chip I/O rail
6N138 output -------------------------- chip DIN (vpin 3)
6N138 Vcc/GND to the isolated side's supply; pin 7 (base) left open or
a small capacitor to ground per the datasheet
```

The opto's output is low when loop current flows (logic 0) and pulled high
when it does not (logic 1), which is the same polarity the UART expects. The
pull-up must go to the chip's I/O voltage (3.3 V on the TT demo board), not
to 5 V, unless the board level-shifts. The isolation barrier is between the
DIN side and the chip side; the chip's ground is on the receiving side.

### What the simulation models, and what it does not

The bench is an **ideal wire**: zero rise/fall time, no cable capacitance,
no opto propagation delay or skew, no common-mode voltage, no ground offset,
no current-loop nonlinearity. Therefore:

* **Modelled:** exact 8N1 framing, 1920-cycle bit period, LSB-first order,
  start/stop levels, the 10-bit transition grid, a low stop bit rejected,
  contiguous-character framing, and the peer-rate sweeps in the table above
  (contiguous and with one idle bit).
* **Not modelled:** MIDI 1.0's **30 µs maximum bit rise/fall time** (the
  simulated edges are instantaneous), the opto's rise/fall and delay
  asymmetry, the 5 mA loop's actual current and forward drops, the DIN
  connector, cable reflections, and any galvanic isolation. Compliance with
  the MIDI 1.0 *electrical* specification is therefore **not claimed**, only
  the serial framing and the cycle-domain timing.
* The **100 MHz bench clock** means `BIT_PERIOD = 1920` is 52.08 kbaud in
  wall-clock time. The claim "31250 baud" is the 60 MHz target's arithmetic
  (60e6 / 1920), not a measurement of a 100 MHz simulation in real time.

## Limitations

1. **No DIN electrical layer.** The pin is TTL UART, not a 5 mA current loop;
   no opto-isolation, no DIN connector, no MIDI 1.0 electrical compliance.
   The external 220 Ω / 6N138 circuit above is mandatory for a real port.
2. **No message parser or running status.** Bytes are framed one at a time;
   the host must reconstruct messages, track the status byte's implied data
   count and handle running status. The engine cannot tell a status byte from
   a data byte, and every 8-bit value is a legal character on the wire.
3. **No SysEx length/terminator handling.** `0xF0..0xF7` streams through like
   any other bytes; a long SysEx message is limited by FIFO draining, not by
   microcode.
4. **FIFO depth is 8 at the chip top.** A burst of more than eight queued
   transmit or receive characters is truncated: pushes into a full FIFO are
   dropped silently (`tx_push && !tx_full`, no sticky overflow flag). Measured
   while writing this test: a ten-character receive burst delivered the first
   eight (`0x90 0x3C 0x64 0x80 0x3C 0x40 0xB0 0x07`) and dropped the last two.
   The test therefore drives and reads in batches of at most eight. The host
   must poll/drain between bursts.
5. **No break detection.** A line held low is not a break; the receiver waits
   for a falling edge and stays parked in `WAIT_COND` until the line returns
   high and a new start edge arrives. A missing stop bit is dropped (no push,
   no error flag), so the host observes an absent byte, not a rejected-frame
   count.
6. **No autobaud and no parity.** `BIT_PERIOD` is fixed by configuration, so a
   peer outside the measured window is not recovered, and the outcome outside
   it is content-dependent (see the 28800-baud table: some bytes are refused,
   some arrive as garbage). MIDI has no parity, so no parity slot exists;
   9-bit modes and 8E1/8O1 framing are other programs' lanes, not this one.
7. **Contiguous rate window is asymmetric and narrower than ±5% on the fast
   side.** Contiguous characters decode from 1828 cycles/bit (−4.8%) to 2016
   (+5.0%); −5% contiguous is outside it, +5% needs one idle bit. A system
   that must survive a −5% transmitter sending characters back to back needs a
   receiver that is not this program's fixed-grid one (see the receive section
   for why the last 96 cycles are not closeable with an 8-sample ISR window).
8. **No merge/thru/timestamping.** Nothing routes a received message back out
   or schedules messages by time; that is host or bridge work, not this
   microcode.
9. **Push-pull transmit.** The `DATA` pin is push-pull; it cannot be
   wire-ORed with another transmitter, and it must go through the external
   current-loop driver. No `.pin_class` is declared because no pin is
   genuinely open-drain.
10. **No 30 µs edge model.** The simulated wire is ideal; the MIDI rise/fall
    limit and opto dynamics are unverified by this bench (see above).
11. **Cycle-domain only.** All timing claims are in 60 MHz-referenced clock
    cycles. At 50 MHz the same framing needs `BIT_PERIOD = 1600`; at 100 MHz
    it would need 3200 for a real 31250 baud. The bench deliberately runs
    `BIT_PERIOD = 1920` to assert the 60 MHz configuration's cycle numbers.
