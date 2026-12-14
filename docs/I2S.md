# I2S — a 16-bit stereo transmitter in microcode, from one engine slice

`programs/i2s_tx.asm`, engine 0, **22 words** of the 64-word store.
Judged on the wire by `verif/top/test_i2s.py`, which decodes it with a
bit-level I2S receiver that recovers BCLK from the clock pin's own edges,
frames on WS, samples SD on the BCLK rising edges and reconstructs the 16-bit
words. The **word values** are independent of the program: the host queues
bytes and the decode must return them. Its **structural** expectations are
derived from the program's declared `BIT_PERIOD` (32 cells per channel, the
one-cycle delay, the `BP`-length delay cell), so a structural mistake and a
data mistake cannot be confused with each other — but a wrong `BIT_PERIOD`
would move both.

Configuration quoted everywhere below: **3-engine SRAM tree, engine 0, one
slice, `BIT_PERIOD` (BP) = 32 cycles, `CODEC_CFG = 0x250`** (bit 4 MSB-first,
bits [7:6] `01` auto-clock, bit 9 packet chain). The bench is 100 MHz, the
ASIC target 60 MHz; **every number here is in cycles**, so both see the same
verdict, and the ns/MHz/Hz columns are computed from the clock, not measured.

Two wires are engine-generated and one carries data:

| Wire | vpin | Role |
|---|---|---|
| SD (`DATA`) | 8 | serial data, MSB first, changes on the BCLK falling edge |
| BCLK (`CLK`) | 9 | the engine's auto-clock output, one `BIT_PERIOD` per bit cell |
| WS / LRCLK (`AUX`) | 10 | channel select: **low = left, high = right** |

All three are push-pull and driven; nothing is released, so no pull-up or
open-drain register (`PIN_CLASS`) is involved.

## The question this lane had to answer: does one slice suffice?

**Yes, for the frame stream; no, for a textbook-continuous BCLK.** One slice
drives BCLK, WS and SD at once and keeps them running forever — the frames
follow each other back to back with no gap, WS is a clean 50 % square wave,
and 32 BCLK edges per channel fall at a uniform period *inside* a channel.
What one slice cannot do is clock the one-bit-delay cell: WS can only move at
a non-chained instruction's issue tick (`apply_sideset` is called from
`S_EXEC` only, `src/pe_engine.v`, and `ac_chain_handover` never calls it), so
the delay is the *pause* of a timed `NOP_DLY`, and during that pause no
instruction drives BCLK. Hence a **73-cycle hole in BCLK at every WS edge**.
That is a clock-stretch, not a data error: a codec that samples on BCLK edges
in slave mode never sees it, a PLL locking to BCLK or a device that expects a
free-running MCLK-locked bit clock does.

## Frame format

Two channels per frame, 32 BCLK cells per channel, 16 data cells + 16 pad
cells (the classic 32-bit slot with a 16-bit word):

```
WS  ‾‾‾‾\____________________________/‾‾‾‾‾‾‾‾‾‾‾‾‾‾‾‾‾‾‾‾‾‾‾‾
         |      left = WS low       |    right = WS high     |
cell    0 ... 15 | 16 ... 31          0 ... 15 | 16 ... 31
         data    | pad                data     | pad
```

* The **one-bit delay** is implemented exactly as the standard defines it:
  WS moves at some tick, the data line does **not** move for a full BCLK
  period, the MSB is then launched at **BP = 32 cycles** after the WS
  transition, and the peer samples it half a period later at **1.5 BP =
  48 cycles**. The launch shows up as an SD level change only when the new
  MSB differs from the bit already on the wire; the test measures both
  (the level held through the delay cell, and the level at the launch tick)
  and separately requires at least two windows in which the launch is
  visible as an edge, so the check cannot pass vacuously.
* 16 data cells, **MSB first**, then 16 pad cells.
* SD changes on the BCLK **falling** edge, is sampled on the **rising** edge.
  (BP=32 with `CPOL=0`, `CPHA=0` on the auto-clock path gives exactly that.)
* The pad cells **drive nothing new**: `SHIFT_IN 16` holds the last driven
  level, so cells 16..31 repeat the LSB of the word. That is inside the I2S
  slot's "don't care" region and a 16-bit peer ignores it; driving zeros there
  would cost two more instruction words per channel (`SHIFT_IMM` does not
  chain to 16 bits).

Host byte order per frame, as the program pops it: **left high, left low,
right high, right low**, MSB first. Four bytes per stereo frame.

## Measured numbers (BP = 32)

Measured by `test_i2s_stereo_stream`, and each of them is also asserted:

| Quantity | Measured | At 60 MHz target |
|---|---|---|
| BCLK period inside a channel | **32 cycles** (all 31 gaps in a window are 32) | 1.875 MHz |
| BCLK half period | 16 cycles | 267 ns |
| BCLK rising edges per channel | **32**, uniform | — |
| Gap across a WS edge (last rise to first rise) | **73 cycles** = BP + 41 | 1.217 µs |
| Channel window (WS edge to WS edge) | **1065 cycles** = 32 × 32 + 41 | 17.75 µs |
| WS low span / WS high span | **1065 / 1065** → **50.0 % duty** | — |
| Stereo frame | **2130 cycles** = 2 × 1065 | 35.5 µs |
| WS transition → MSB launched | **32 cycles** = 1 BP | 533 ns |
| WS transition → MSB sampled | **48 cycles** = 1.5 BP | 800 ns |

The 41 non-BCLK cycles are `32 + 9`: the **delay cell** is `NOP_DLY IMM=31`,
which waits `IMM+1 = 32` **cycles** (`S_WAIT_DLY` counts `dly_cnt`, not bit
periods), and **9** cycles are the issue/fetch pipeline around the `POP_TX`
and the loop-back `NOP_DLY` (a non-chained instruction costs 3 fetch cycles).

That arithmetic is *per bit period* + *fixed cycles*, not "2×BP + 9". At
BP = 32 the two formulas coincide (73); probe the same program at BP = 16 and
the boundary gap is **57 = BP + 41**, not 2 × 16 + 9 = 41. This matters for
retuning, below.

**Consequence for the standard:** a receiver that expects the 32 clock edges
*of the delay cell* needs 33 rising edges per slot set and sees only 32, so it
cannot frame at all — `test_i2s_stereo_stream` asserts
`windows(delay_cells=1) == []` for exactly that reason. The hole is the
measured cost of the delay cell, not a tolerance.

## Sample rate

fs = f_clk / 2130 = **28,169 Hz at 60 MHz** (46,948 Hz on the 100 MHz bench,
23,474 Hz on the 50 MHz FPGA wrapper). The slot rate is BCLK/64 nominally =
29,297 Hz if the frame were exactly 64 × 32 = 2048 cycles; the 41 no-clock
cycles per channel make the frame 4 % longer, so the plain arithmetic is
fs = f_clk / (64 × BP + 82), and the "64 slots" shortcut is wrong by exactly
those 82 cycles per frame.

### Retuning (and the trap)

`NOP_DLY IMM` counts **cycles**, so the delay cell is one bit period only
while `IMM = BIT_PERIOD − 1`. **To change `BIT_PERIOD` you must change both
`.bit_period` and the four delay cells' IMM**, which the assembler does not
tie together. `test_delay_cell_is_one_bit_period` reads the assembled image
and asserts `IMM = BP − 1` for all four delay cells, so a half-done retune
fails the suite instead of shipping. (Measured: BP = 16 with IMM still 31 puts
the delay at 40 = 2.5 × 16 cycles after the WS edge, and a real peer reads
every word one bit late.)

| BP | delay IMM | BCLK at 60 MHz | frame (cycles) | fs at 60 MHz | vs 48 kHz / 44.1 kHz |
|---|---|---|---|---|---|
| 32 (this program) | 31 | 1.875 MHz | 2130 | 28,169 Hz | — |
| 24 | 23 | 2.5 MHz | 1618 | 37,083 Hz | — |
| 20 | 19 | 3 MHz | 1362 | **44,053 Hz** | 44.1 kHz −0.1 % |
| 18 | 17 | 3.33 MHz | 1234 | **48,622 Hz** | 48 kHz +1.3 % |
| 19 | 18 | 3.16 MHz | 1298 | 46,225 Hz | 48 kHz −3.7 % |
| 16 | 15 | 3.75 MHz | 1106 | 54,250 Hz | — |
| 8 | 7 | 7.5 MHz | 594 | 101,010 Hz | — |

48 kHz is **not reachable exactly** at 60 MHz: it needs 1250 cycles/frame and
64 × BP + 82 = 1250 has no integer solution. 44.1 kHz is reachable to 0.1 %
with BP = 20. The 32-slot structure, the 16-bit word and the delay cell shape
do not change with BP; only IMM and `.bit_period` do.

## Staying alive when the host stops feeding

A real transmitter must never stop its clock: a codec that loses BCLK/WS
mid-frame resynchronises (or worse) and the host has no way to restart it in
phase. The program therefore does **not** park on an empty FIFO, even though
that is what `POP_TX ..., 0` does (`S_POP_WAIT`, measured: WS froze mid-frame
and the clock died — that was this lane's original fault).

Each channel starts with `POP_TX SIL_L/SIL_R, 1, NEVER`. `POP_TX` uses both
of its fields on opposite paths (see `docs/ISA.md`): with a byte queued COND
= NEVER keeps the PC sequential, and when the FIFO is **empty** `IMM ≠ 0`
jumps to the channel's silence block. The silence block is
instruction-for-instruction the data block with `SHIFT_IMM 0x00` ×2 in place
of the two `SHIFT_OUT`s, so a starved channel is **exactly 1065 cycles too**
(measured), WS keeps its 50 % duty, BCLK keeps 32 edges, and out go 16 zero
bits. `test_starved_transmitter_keeps_clocking` proves it: with a dry FIFO the
engine's PC visits the 12 addresses the starved loop can reach
(`FRAME` -> `SIL_L`..`SIL_R`, never the `SHIFT_OUT` path) and never enters
`S_POP_WAIT`/`S_HALTED`
(states sampled are `FETCH/EXEC/WAIT_DLY/SHIFT/FETCH2` only), and every
starved window decodes `0x0000` at 32 rises and 1065 cycles.

### What the host must do, and the one hazard that remains

* The chip-top TX FIFO is **8 bytes** (`src/pe_top.v` `FIFO_DEPTH = 8` = two
  stereo frames), and a push into a full FIFO is **dropped silently**. Read
  `BASE + 0xB` (`{26'd0, count[4:0], full}`) and push only what fits; the
  count can only fall while bytes go out, so "8 − count at read time" is a
  safe bound. The streaming test reads `BASE + 0xB` before every push and
  tops up 2 bytes per channel, never writing while the FIFO reports full, and
  never assumes a depth. It asserts only "never full at a push" — the byte
  count at each refill is not pinned by any assertion.
* A frame needs 4 bytes per 2130 cycles (~532 cycles per byte); a host SPI
  byte costs 332 cycles, so a host that tops up 2 bytes per channel keeps up
  with 62 % duty — measured in `test_i2s_stereo_stream` (three frames,
  12 bytes, FIFO empty at the end).
* **The ISA has no "at least 2 bytes queued" test** (only `TX_EMPTY`), so the
  two bytes of a sample are atomic only if the FIFO is *non-empty* at the
  channel's `POP_TX`. A host that lets the FIFO go empty and then pushes the
  high byte *after* that pop but before the chained `SHIFT_OUT` can shift the
  sample-to-channel mapping by one 16-bit word **permanently** (the byte
  pairing never re-aligns). Silence is safe because it pops nothing; a refill
  must therefore start just after a **rising** WS edge (the right channel's
  start), which makes the next `POP_TX` a left channel. The starvation test
  does exactly that and asserts the recovered left/right words, which is what
  makes the resumption provable rather than lucky. A 32-bit-FIFO "pop a pair"
  instruction, or a `TX_COUNT ≥ N` condition, would remove the constraint.

## How it is judged

`verif/top/test_i2s.py`, five tests, all bounded by an explicit cycle cap that
fails with the observed WS-transition count (a wait with no bound is a hung
test):

| Test | What it proves |
|---|---|
| `test_i2s_stereo_stream` | three continuous frames decode to the queued samples; 32 rises/window at a 32-cycle period; 1065-cycle windows and a 50 % WS duty; 73-cycle boundary gap; the one-bit delay measured two ways (SD holds the previous LSB through the delay cell, and the first *observable* level change is at exactly BP after the WS edge — at least two windows are chosen so that the launch is visible as a change, otherwise the check would not bite); a continuous-clock receiver cannot frame |
| `test_starved_transmitter_keeps_clocking` | the transmitter never parks: dry FIFO → zero samples, clock and WS unchanged in rate; resumption lands the right sample on the right channel |
| `test_channels_do_not_swap` | one frame with `0x1234` (left) and `0xEDCB` (right): WS low must carry `0x1234` |
| `test_delay_cell_is_one_bit_period` | the assembled image carries `IMM = BP − 1` in all four delay cells (the retune trap above) |
| `test_bit_order_would_be_caught` | the stimulus itself: no sample equals its own bit reversal or its partner's |

**Bit order is only proven by a non-palindromic value.** `0x8001` is its own
bit reversal (asserted in `test_bit_order_would_be_caught`), so a transmitter
that shifted LSB-first would reproduce it byte-identically and prove nothing;
`0x1234` (reversal `0x2C48`), `0xA5C3` (`0xC3A5`), `0x0F87` (`0xE1F0`) and
`0x5A19` (`0x985A`) all differ from their reversals *and* from each other's,
so MSB-first, LSB-first, a half-word swap and a channel swap each decode a
different number. None of these values collides with any reversal, which is
asserted rather than assumed.

## What is not implemented

| Not implemented | Why / what the boundary is |
|---|---|
| **MCLK** (256 × fs master clock) | One slice has three driven wires and they are used by BCLK, WS and SD. MCLK is a *continuous* output (256 × fs ≈ 7.2 MHz at this frame rate, 12.288 MHz for 48 kHz); the auto-clock path generates a clock only while a shift is running, so MCLK would be a fourth wire plus a program that never stops. Not available on this slice. |
| **Continuous BCLK** | The 73-cycle hole at every WS edge (above). WS cannot move at a chained hand-over, so the delay cell cannot carry a clock edge without leaving the engine's instruction model. |
| **TDM / more than two channels** | 32 cells per channel with 16 data + 16 pad is hard-coded by the shift counts. A 4-slot TDM frame would need WS encoded as a slot marker (a short pulse) and 2× the cells; not attempted (no slot-marker primitive, and it would change the delay arithmetic). |
| **Word widths other than 16 bits** | The 16 comes from two 8-bit `SHIFT_OUT`s (the OSR is fed a byte at a time from the FIFO). 8-bit is reachable (`SHIFT_OUT ., 8` + pad), 24/32-bit needs the chained successor count and extra instruction words; only 16 is tested. |
| **Clock-role negotiation / slave mode** | The engine is **always the BCLK/WS master** (auto-clock). There is no path to take BCLK from a pin and drive WS from it: `SHIFT_IN` with `CIN` could sample a peer clock, but WS would then have to be a *sample* rather than a driven side-set, and the format's edge relation would have to be re-derived per program. Codecs configured as I2S slaves are the intended peer. |
| **WS duty other than 50 %, or a "justified" left/right format** | WS is symmetric by construction (both halves are the same instruction sequence). Left-justified / right-justified formats differ exactly in WS phase and delay; only standard I2S (one-bit delay, left = WS low) is produced. |
| **Silence-detection, mute pin, volume** | Nothing beyond the 16 data bits: no MCLK/LRCK/DATA triad extras, no mute. |
| **Exact 48 kHz / 44.1 kHz at 60 MHz** | See the retune table: 44.1 kHz is within 0.1 % at BP = 20, 48 kHz has no exact `BP` because the frame is `64 × BP + 82` and the 82 is a fixed pipeline cost. |
| **Byte-pair atomicity in the FIFO** | See "the one hazard that remains": no `TX_COUNT ≥ 2` test exists, so a mid-channel refill can slip the pairing; silence (pop-free) is the only safe pause. |
| **Sign extension / formatting of the 16 bits** | They are transmitted verbatim as two's complement; nothing in the program interprets them. |

## Files

* `programs/i2s_tx.asm` — 22 words, engine 0.
* `verif/top/test_i2s.py` — the receiver, the five tests above.
* `docs/INDEX.md` lists this document among the demonstrated protocols; the
  "clock-role choices" it points at are the row above ("Clock-role
  negotiation / slave mode").
