# CAN — a 2.0A standard-data-frame transmitter and receiver on one wire

`programs/can_tx.asm` (engine 0, **20 words**) and `programs/can_rx.asm`
(engine 1, **30 words**) of the 64-word store, judged on the wire by
`verif/top/test_can.py`. Everything a frame is, is computed in that test file:
the CRC from the polynomial, the bit stuffing from the five-equal rule, the
frame layout from the field values, and the decode from the pad trace's run
lengths. Nothing asks the firmware, the DUT's registers, `tools/golden.py` or
the RTL what a frame should look like.

The pair is the only place in this repo where the bit grid of one *program*
meets the bit grid of another, and the two-node case
(`test_two_nodes_exchange_a_frame`) is the reason both programs carry timing
explanations below that no single-node test would have caught.

## The wire: one open-drain line, not an emulation shortcut

A CAN controller drives TXD and listens on RXD; a transceiver turns that pair
into the differential bus. This chip has one bidirectional pad per engine
pin, so a node pulls a line dominant (0) and reads it back (1 = released).
Both programs map `DATA` and `DIN` to the *same* vpin and declare it open-drain:

```
.map DATA 5         ; vpin 5 = uio[0], out and in
.map DIN  5
.pin_class 0x0020   ; vpin 5 is open-drain
```

`GLOBAL_PIN_CLASS` (host SPI `+0x0C`) is a 19-bit register with one bit per
vpin and no program instruction can write it. The program states the
requirement (`.pin_class 0x0020` lands in `cfg.json`) and the loader applies
it: `harness_top.load_engine` reads `+0x0C`, ORs the program's mask in and
writes it back, a read-modify-write so two engines declaring different vpins
compose instead of the second clobbering the first. A test that wants to
drive the class itself passes `apply_pin_class=False`, which is what
`test_two_nodes_exchange_a_frame` does when it remaps both programs to
vpins 7/8 (it then reads `+0x0C` back and asserts exactly those two bits;
`test_tx_frame_matches_the_independent_bfm` keeps the programs' default map,
reads the register after the load and asserts it holds `0x0020`, so the
declaration itself is verified somewhere). With that bit set, the chip
top (src/pe_top.v:617-637) reads the pad as `uio_in` when the engine is not
driving it low, so each engine sees the wired-AND of every driver on the line
including its own — dominant wins, which is the whole electrical model of CAN.
Without the class bit the pad becomes push-pull and the two nodes would fight.

## Frame

One frame per pass of the transmitter, all fields MSB first, one
`BIT_PERIOD` per bit:

| Bits | Field |
|---|---|
| 1 | SOF (dominant) |
| 11 | identifier `ID[10:0]` (11-bit, no extended frames) |
| 1 | RTR (always dominant: this program never sends a remote frame) |
| 1 | IDE (always dominant: 11-bit identifier) |
| 1 | r0 (dominant) |
| 4 | DLC — **always 8** (the data loop is counted; see "Limits") |
| 64 | eight data bytes |
| 15 | CRC-15 |
| 1 | CRC delimiter (recessive) |
| 1 | ACK slot — recessive from the transmitter, pulled dominant by a receiver |
| 1 | ACK delimiter (recessive) |
| 7 | EOF (recessive) |
| 3 | intermission (recessive) |

So: 98 logical bits, plus 2 stuff bits for the test's vector (`ID=0x123`,
DLC 8, data `DE AD BE EF 01 23 45 67`) = 100 wire bits up to the CRC field,
113 with the tail, ACK slot at wire bit 101, CRC `0x52F3`. Those numbers are
pinned in `test_can.py` (`TX_FRAME_BITS`, `TX_WIRE_BITS`, `CRC_GOLDEN`,
`len(frame["stuff"])`, `frame["ack_index"]`), so a change in the stuffing
rule or the field order breaks the test rather than the vector.

Bit stuffing applies to SOF..CRC only, and it is the hardware's job:

| Constant | Value | What it selects |
|---|---|---|
| `CODEC_CFG` (`can_tx`) | `0x0018` | `[4]=1` MSB first, `[3:2]=2` CAN 5-equal stuffing |
| `CODEC_CFG` (`can_rx`) | `0x0038` | the above plus `[5]=1`, the DPLL (see "Timing") |
| `CRC_POLY` | `0x4599` | see below |
| `CRC_CTRL` | `0x008F` | `[7]=1` feed enabled, `[6]=0` init 0, `[5:0]=15` width |

`tx_drive_bit` (src/pe_engine.v:554-619) inserts the complement of the
running value after five identical bits and **drains an owed stuff bit
before the shift completes** (src/pe_engine.v:1308-1312), so a five-run
ending on the last CRC bit still gets its stuff bit. `rx_sample_bit`
(src/pe_engine.v:625-669) drops the bit after five identical decoded bits and
sets `sticky_stuff` if it was not the complement. A dropped sample does not
decrement the shift count (docs/ISA.md F16), so one `SHIFT_IN` covers a
field of any stuffed length and the bit grid is not disturbed.

## CRC-15

`CRC_POLY = 0x4599` is the CAN generator
`x^15 + x^14 + x^10 + x^8 + x^7 + x^4 + x^3 + 1` without its top term: MSB-first,
init 0, no reflection, no final xor. The CRC is the hardware LFSR, not a
firmware sum — every logical bit a shift drives feeds it (src/pe_engine.v:573-574)
and stuffed bits do not; `CRC_OP ., 1` then shifts the register out
MSB-first through the same stuffer with the feed inhibited.

Three independent things agree before any frame is judged
(`test_crc15_is_the_published_can_crc`, which runs first because everything
else is worthless if it is wrong):

1. **the published check value**: `0x059E` over `b"123456789"` (Greg Cook's
   CRC catalogue for CRC-15/CAN, init 0, no reflection, no final xor);
2. **plain polynomial long division**: `poly_remainder` in `test_can.py`
   shifts Python integers and divides by `x^15|0x4599` — it is not a shift
   register at all, so it cannot share a bug with the LFSR model;
3. **the frame vector**: `crc15(SOF..data)` = `0x52F3` for the fields above,
   the value the DUT is asked to put on the wire.

The receiver's check is the CAN residue, and the program makes it cheap:
feeding SOF..CRC[14:0] into the register leaves `0x0000`, so the shift that
collects the CRC takes **one extra bit** — the CRC delimiter, always
recessive — and the expected residue is `crc_step(0,1) = CRC_POLY = 0x4599`
(`.crc_resid 0x4599`). Two things fall out: the shift ends exactly one
`BIT_PERIOD` after the delimiter's own sample whatever the stuffing (a dropped
sample costs no bit period), so the ACK slot's position never depends on it —
with the DPLL on, that instant is the slot's centre, which is where the ACK
discussion below starts; and `isr[0]` is then the delimiter itself, so its
level is checked too. A single flipped bit anywhere in the sequence cannot
reach that residue; the test proves it by flipping each of the 98 bits in turn.

## Timing: two grids, and why the receiver needs the DPLL

`BIT_PERIOD` is in clock cycles and is the only knob; the rate follows the
clock. The shipped images are `1200`:

| Clock | `BP=1200` | `BP=480` (tests) |
|---|---|---|
| 60 MHz (ASIC target) | 50 kbit/s | 125 kbit/s |
| 50 MHz (FPGA) | 41.7 kbit/s | 104 kbit/s |
| 100 MHz (sim bench) | 83.3 kbit/s | 208 kbit/s |

What the suite runs: `test_tx_frame_matches_the_independent_bfm` uses the
shipped `1200` (that is the image's own `.bit_period`, overridable with
`CAN_BP` for a fast iteration); the receiver tests and the two-node pair use
`BP_FAST = 480` because two engines at 1200 cycles/bit is a lot of simulation
and the framing does not depend on the period — only the timing claims do.
`CAN_BP=1200` runs the two-node case at the shipped period too, and the
numbers below were measured at both.

`SHIFT_IN` takes its **first sample at the issue** and every later one exactly
`BIT_PERIOD` after it (docs/ISA.md). A transmitting program's grid, on the
other hand, gains a dispatch gap at every instruction boundary inside the
frame: the header is three `SHIFT_OUT`s, the payload eight more. Against a
bench BFM that drives exact bit periods the two grids never touch. Against
`can_tx.asm` they do, and this was measured, not guessed — `CAN_DEBUG` prints
the sample grid against the wire. Without the DPLL (`CODEC_CFG = 0x18`):

```
sample 16 cyc=11357 (=16.02 bits) line=1 model[16]=0 isr=00002463  <-- WRONG BIT
```

With it (`CODEC_CFG = 0x38`), the same two rows around that boundary:

```
sample 15 cyc=11117 (=15.52 bits) line=1 model[15]=1 isr=00001231
sample 16 cyc=11603 (=16.53 bits) line=0 model[16]=0 isr=00002462
```

Byte B's first wire bit starts 12 cycles after `16*BIT_PERIOD` (the two
`SHIFT_OUT` boundaries), so the free-running 16th sample landed 3 cycles
*before* that boundary and read bit 15 again. `isr` then had `DLC[2]=1`, the
`BR_BIT BAD, 0x62` at `can_rx` PC 9 rejected a well-formed frame, and the
receiver resynchronised — with `RX_STATUS` count 0, which is how the failure
presented (`the receiver lost the frame`, not a payload mismatch).

The fix is `CODEC_CFG[5] = 1` in `can_rx.asm`: the hardware DPLL re-anchors
`bit_dly` to half a bit period on every observed edge (src/pe_engine.v:1263-1264
and 1381-1383), so a sample lands at the **centre** of each bit and the grid
follows the transmitter instead of free-running against it. With it, 0 of 101
samples in the two-node frame read a bit other than the one the transmitter
was on — and that number is **asserted on both simulators against the engine's
own tick, not against a wire model**: `RXClock` reads `bit_dly`, `bit_cnt`,
`isr`, `pc` and `state` from the engine instance (`dut.dut.u_top.u_e1`, whose
names both Icarus 13.0 and Verilator 5.054 keep) every cycle and derives the
receiver's actual sample instants. It is built on every run, not behind an env
var. The classifier separates the three ways a sample happens — a `bit_dly==1`
tick that an edge re-anchored, the same tick when the grid is free-running, and
the `SHIFT_IN` issue — and excludes the per-shift completion tick
(`bit_dly==1` with `bit_cnt==0`).

The assertion is exact where it can be: 101 ticks for 101 wire bits, 10
`SHIFT_IN` issues, and each tick compared with the wire-derived instant
`edge + 2 + bp//2` to within **2 cycles** (edge-anchored ticks measure 0..1
cycles deviation; 44 of the 91 non-issue ticks are edge-anchored, 47 are
free-running and land exactly `bp` apart). A DPLL re-anchored to a **full**
bit, or to `half+3`, is outside that bound: the `half_per + 3` mutant moves 44
of the 91 ticks out and fails the test, while the *old* assertion
(`0 <= off < bp`) absorbed the same 4-cycle shift and passed — which is why it
was replaced. An edge-independent free-running model could not tell either
truth or a law error apart; this one cannot pass with the law wrong. This is what a CAN receiver's bit timing is for,
and `docs/DATA_PATH.md` already states the rule: "with DPLL
enabled, an observed edge re-anchors `bit_dly` to half a bit".

A receiver still only sees edges; a run of identical bits carries the grid
forward from the last edge. CAN's stuffing guarantees at most five identical
bits, so the free-running stretch between anchors is short, and the test
measures it rather than estimating it: at both BP=480 and BP=1200 the
edge-anchored ticks sit 0..1 cycles from `edge + 2 + bp//2` and the 47
free-running ticks land exactly `bp` apart (bound 2 cycles), with no drift
accumulating across five identical bits. Earlier text here quoted "~92 cycles
by the last sample at BP=480"; that figure came from the `CAN_DEBUG` table, which
was measured at BP=1200 and mislabelled — the asserted quantity is the tick
error above, and it does not grow with the bit period.

## The ACK slot: a window, not a point

The transmitter releases the ACK slot and reads it; a receiver that accepted
the frame pulls it dominant. Both programs cannot use the same instant,
because the engine's mid-bit sampling and one-bit shift completion put a
receiver's drive half a bit later than a bench BFM's:

- a receiver samples each bit at its centre; it only knows the CRC delimiter
  is good half way through it, and `SHIFT_IN` **completes one `BIT_PERIOD`
  after its last sample** — so `can_rx`'s drive cannot start before the ACK
  slot's centre, plus ~100 cycles of dispatch;
- `can_tx` therefore reads the slot as a **window**: `WAIT_COND NAK, 1,
  DATA_IN_0` waits up to half a bit period for a dominant level after the
  slot's centre and calls it acknowledged if one arrives; a slot nobody pulls
  stays recessive for the whole half bit and times out into `NAK`
  (`HALT_IRQ`, host IRQ `STATUS[0]`). A point sample at the centre missed
  `can_rx`'s own drive by a few cycles and reported a NACK for an
  acknowledged frame — that is the second defect the two-node case found.

Measured, on the two-node trace (`CAN_DEBUG` prints the windows), with `a` =
the ACK slot's first cycle:

| `BIT_PERIOD` | slot | `can_rx` drive | `can_tx` read window | drive vs slot |
|---|---|---|---|---|
| 480 (tests) | `[a, a+480)` | `[a+348, a+591]` | `[a+240, a+480)` | starts 0.73 bit in, ends 0.23 bit into the ACK delimiter |
| 1200 (shipped) | `[a, a+1200)` | `[a+708, a+1311]` | `[a+600, a+1200)` | starts 0.59 bit in, ends 0.09 bit into the ACK delimiter |

The ~100-cycle dispatch latency is cycles, not a fraction of a bit, so it is
*smaller* at the shipped `1200` than at the fast test period: `BP=480` is the
worst case in this suite and the two-node test asserts on it directly — one
dominant window ever, starting after the slot (the CRC delimiter stays
recessive), ending before the ACK delimiter's middle, and overlapping the
half-bit window the transmitter reads. A receiver that drove the delimiter,
or an ACK a bit late, fails those assertions rather than passing on the
payload alone. The `1200` row above is a `CAN_DEBUG` run, not a suite case: no
test loads the shipped bit period, so those numbers are measurements, not
assertions.

`can_rx` drives the ACK for **half** a bit period, not one: starting at the
slot's centre, a full bit period would run half a bit into the ACK delimiter.
The second half of the slot is enough for any transmitter that samples inside
the slot, which is what `can_tx` now does; a real CAN controller samples at
~87.5% and is covered with margin.

## What the host supplies, and why it must

This engine has no ALU: it can shift a byte, compare bits and branch, but it
cannot compose a field that straddles a byte boundary. SOF+ID+RTR+IDE+r0+DLC
is 19 bits (19 mod 8 = 3), `SHIFT_IMM` is fixed at 8 bits, and `POP_TX`
overwrites the OSR instead of concatenating into it. So the 19-bit header
must arrive pre-packed on its own 8+8+3 boundary:

```
byte A = ID >> 4                     {SOF=0, ID10..ID4}
byte B = (ID & 0xF) << 4 | DLC>>3    {ID3..ID0, RTR=0, IDE=0, r0=0, DLC3}
byte C = (DLC & 7) << 5              {DLC2..DLC0, five bits discarded}
then eight data bytes
```

A byte leaves MSB first, so byte B's *low* bit is the last of its eight wire
bits and is therefore the DLC's top bit — 1 only for DLC=8, which is the only
DLC either program accepts. C's low five bits stay in the OSR and the next
`POP_TX` overwrites them, so they never reach the wire.
`test_can.py:header_bytes()` builds those three bytes and asserts the split
the comment describes, so the contract is checked, not just documented.

The TX FIFO is 8 bytes deep at the chip top (src/pe_top.v:62) and this frame
is 11 bytes, so the host must keep feeding while the frame runs. The
transmitter's data loop is *counted* (`LOAD_CNT 8`, `DEC_JNZ`) and its
`POP_TX` stalls until a byte arrives, so an underfeeding host stretches the
frame — a form error on the wire, and a visible one — instead of silently
truncating it at whatever the FIFO happened to hold. `test_can.py:feed()`
polls `TX_STATUS` (`+0xB`) so a push is never dropped by a full FIFO, and
bounds that poll so a FIFO that never drains fails there rather than hanging.

## How it is judged

`verif/top/test_can.py`, fifteen tests: fourteen on the chip top through the
host SPI, plus a model self-test that needs no simulation at all
(`test_crc15_is_the_published_can_crc` never calls `bring_up`).

| Test | What it pins |
|---|---|
| `test_crc15_is_the_published_can_crc` | the model (no DUT): published check value, long division, the frame's CRC, the residue and every single-bit corruption |
| `test_tx_frame_matches_the_independent_bfm` | the transmitter's frame at the shipped `BIT_PERIOD`: SOF..CRC decodes to the identifier, DLC and payload the host queued; stuffing sits after exactly five identical bits and nowhere else; every wire bit is one `BIT_PERIOD` wide; the ACK is read as dominant (no IRQ); and the loader applied `.pin_class 0x0020` to `+0x0C` (read back) |
| `test_tx_drains_the_trailing_stuff_bit` | a frame whose five-run ends on the CRC's last bit: the owed stuff bit is driven before the shift completes, so the CRC field ends one wire bit before the delimiter, not two |
| `test_tx_nack_raises_irq` | the same frame with nobody pulling the slot raises `STATUS[0]`, and `IRQ_CLEAR` drops it — so a transmitter that ignored the slot cannot pass both tests. Also that the frame was *abandoned*, not retried: `STATUS[4]` is still set and no dominant run appears on the line after the slot |
| `test_rx_accepts_and_acks` | a BFM frame is accepted: ACK driven inside the slot and nowhere else, eight payload bytes in order, no IRQ |
| `test_rx_rejects_a_corrupted_crc` | one flipped CRC bit: no ACK, IRQ, and the next good frame is still accepted (no wedge after a reject) |
| `test_rx_rejects_a_corrupted_stuff_bit` | a stuff bit collapsed into its run: the destuffed stream and the CRC are unchanged, so only the destuffer can see it — the program acts on the hardware `STUFF_ERR` flag |
| `test_rx_rejects_a_remote_frame` | RTR recessive: no ACK, IRQ, nothing in the FIFO — only the RTR `BR_BIT` can refuse this otherwise-legal DLC-8 frame |
| `test_rx_rejects_an_extended_identifier` | IDE recessive (29-bit): the IDE `BR_BIT` |
| `test_rx_rejects_a_recessive_r0` | a reserved bit that is not dominant: the r0 `BR_BIT` |
| `test_rx_rejects_dlc_below_eight` | DLC 4: `BR_BIT BAD, 0x23` (the "at least eight" half of the length test) |
| `test_rx_rejects_dlc_above_eight` | DLC 9, 10 and 12 on one receiver: `0x62/0x61/0x60`, the "at most eight" half, one vector per bit |
| `test_rx_rejects_a_dominant_crc_delimiter` | the delimiter dominant instead of recessive: no ACK, IRQ, and the eight bytes it had already pushed (deliver-then-judge) are all it gets |
| `test_rx_rejects_a_recessive_sof` | a frame whose SOF is recessive — illegal CAN, reachable only through a 6-cycle dominant spike that wakes `WAIT_COND` but is gone before `SHIFT_IN`'s first sample: the rest of the header is legal (DLC 8, CRC over the frame's own bits), so the SOF `BR_BIT` is the only check that can refuse it. The stimulus is aligned to the receiver's sample grid, not to a frame |
| `test_two_nodes_exchange_a_frame` | both programs on one wire, on two different pads: the ACK the transmitter reads is `can_rx`'s own drive, the payload the receiver delivers is the one the host queued, neither node reports an error, 0 of 101 receiver samples read the wrong wire bit (asserted, not just printed), and `+0x0C` reads back as exactly the two remapped vpins |

Each refusal test asserts five things a happy path cannot: **no ACK drive**
on the line, **`STATUS[0]`** raised, the **exact number of bytes** that
reached the RX FIFO (0 for a refusal inside the header, 8 where the frame was
judged after its data), **which bytes** those are when the count is 8 (read
back through `+0xA` in order), and that **the FIFO is empty after the host
drains them** — a refused frame that left a residue would prefix the next
frame the host reads. The count and byte checks are what make a deleted
`BR_BIT` fail: a program missing one header check does not decode the same
frame, it accepts it, ACKs it and pushes eight bytes.

The recovery half is asserted in one place only: after `IRQ_CLEAR`, a
corrupted-CRC refusal is followed by a good frame carrying a **different**
payload, which must arrive intact (`test_rx_rejects_a_corrupted_crc`). The
other refusal cases prove the refusal contract, not recovery. Two further
known gaps in these cases: `test_rx_rejects_dlc_above_eight` reuses one IRQ
read across its three vectors, and a dominant CRC delimiter is also a residue
miss, so that case cannot attribute its refusal to the delimiter check alone.
No refusal asserts that the receiver drives the line *nowhere else* — a spurious
pull in the ACK delimiter or EOF would pass every refusal case.

`CAN_DEBUG=1` prints the instrumentation: per-cycle rows for the receiver's
`bit_dly`/`bit_cnt`/`isr`, a sample-grid table (each sample against the wire
bit the transmitter was actually driving), the frame decode against the model,
and both ACK windows. The recording itself is **not** gated: the sample-grid
assertions above run in every configuration, and the variables behind them
resolve on both simulators (`dut.dut.u_top.u_e1` is kept by Icarus 13.0 and
Verilator 5.054 — verified byte-identical tick statistics). Looking them up is
not wrapped in `try/except`: in a build that flattened that hierarchy the
lookup raises, which is the honest outcome for a test whose central assertion
needs those signals — it cannot silently assert nothing. The variable only
changes what is *printed*, never the timeline (it rides the same tick as the
wire peer).

Every wait in the suite is bounded and asserts on the bound: a bench that
never drives the ACK makes the transmitter fail its IRQ assertion rather than
hang, and a receiver that never answers fails on the cycle budget with the
trace attached.

## Limits — what these two programs do not do

Stated as limits, not as "not yet tested":

- **DLC is 8, always.** `LOAD_CNT` takes an immediate only and no instruction
  compares a loop count against received bits, so a receiver cannot take the
  DLC from the wire: anything other than DLC=8 is **rejected** (the four
  `BR_BIT` tests on `isr[3:0]`) rather than received. A transmitter cannot
  send a shorter frame at all. Each of those refusals has a vector: the four
  length bits by `test_rx_rejects_dlc_below_eight` and
  `test_rx_rejects_dlc_above_eight`.
- **No identifier filtering, and no second mailbox.** `can_rx` never executes
  `MATCH` at all — it uses 30 of the 64-word store, so room is not the limit.
  `MATCH` is one *masked 8-bit* compare, `(OSR|ISR)[7:0] & MASK` against
  `PATTERN & MASK` from config `+0x2`, so an 11-bit acceptance filter is not
  expressible in one instruction: it would take a mask-and-shift chain, and
  one `MATCH` slot is one pattern. Every well-formed identifier is accepted,
  and there is no second receive object (no mailbox, no FIFO split by ID).
- **CAN FD, bit-rate switching and multiple mailboxes are not implemented, and
  not claimed.** There is one frame format (CAN 2.0A standard data frame), one
  bit rate per image, no FDF/BRS/ESI bits, no 64-byte payload, and one TX and
  one RX FIFO per engine with no ID-based routing. `BIT_PERIOD` is a
  compile-time constant: nothing changes rate mid-frame or per node.
- **What was exercised is one two-node pair.** The two-node case is
  `can_tx` + `can_rx` on two pads of one chip; no third node, no second
  transmitter, and no two-transmitter collision (so arbitration — which the
  programs do not implement — is neither tested nor claimed). The BFM cases
  drive the receiver from the bench, which is a *peer model*, not a second
  CAN controller.
- **Deliver then judge.** The eight data bytes are pushed to the host RX FIFO
  as they arrive, before the CRC has been seen, because the engine has one
  32-bit ISR and 64 payload bits do not fit across the CRC shift. A frame is
  "accepted" iff it ends with no host IRQ and the receiver drove the ACK slot
  dominant. A host that needs "no bytes on a bad frame" must discard the last
  eight bytes when it sees the IRQ.
- **No arbitration, no error frames, no error counters, no active/passive
  states, no retransmission, no overload frames.** The transmitter does not
  monitor the bus during the identifier, so a losing arbitration would be a
  collision, not a back-off. Bit errors other than a stuff violation or a
  CRC residue are not detected (`sticky_*` flags beyond those two are not
  read), and form errors other than the checked delimiter are not.
- **11-bit identifiers only, no remote frames.** RTR is always dominant;
  IDE is always dominant.
- **No bit-rate prescaler beyond `BIT_PERIOD`.**
- **The ACK slot is driven for its second half** (see above), and the
  transmitter reads the slot as a window rather than a point.
- **One hazard worth knowing.** The destuffer's run counter is only cleared by
  `ENG_CTRL[0]` (src/pe_engine.v:776-782), so it carries over from the
  previous frame. If a frame's CRC sequence ends with exactly five recessive
  bits, the *next* frame's SOF is taken for a stuff bit and discarded; that
  frame then fails the residue check and is rejected — fail-closed, never
  silently accepted, but it is lost.
- **Two CAN program mutants exist and are killed by this suite.**
  `tools/w3_mutants.sh` plants "CAN RX DPLL re-anchor lost" in
  `programs/can_rx.asm` and "CAN TX samples NACK for ACK" in
  `programs/can_tx.asm`, and requires `test_can` to fail for each (`make mutants`).
  The remaining coverage claim is separate: the *wire* is the oracle
  (independent frame model + run-length decode), which is why a program bug
  shows up as a decode mismatch and not as an agreement with the DUT.

The RTL is the source of truth for timing and pin semantics. Where this
document and `src/` disagree, the document is stale.
