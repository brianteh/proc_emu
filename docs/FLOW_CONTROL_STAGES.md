# Flow-control options for bridged protocols

> 2026-12-13. Alternatives to absorb rate mismatch between two bridged
> engines (or an engine and the host), ordered by cost. The shipped ASIC
> sits at **Stage 0 / depth 8**; everything else is optional.
>
> Context: the bridge is **buffer-then-drop**. There is no ready/valid toward
> the wire; when a destination TX FIFO is full the bridge stops moving
> bytes, the source RX FIFO fills, and the next received byte sets
> `sticky_rxovr` and is lost (F51, F53). Only program-level flow control or
> matched rates avoid that.

## The options

| Stage | What | RTL change | Cost | Risk | Status |
|---|---|---|---|---|---|
| **0** | Flow control in the **programs**: pace the producer, honour a ready pin, or XON/XOFF | none | program work | peer must cooperate; no silicon change | template `programs/spi_master_paced.asm` assembles; co-sim gate **green** |
| **1** | Parameterise `FIFO_DEPTH`/`HOST_DEPTH`, add sticky host-TX-overflow flag | small, bench-only for the depth | days | low; ASIC config unchanged | not started |
| **2** | ASIC FIFO **16** | config/parameter | one re-harden | moderate: ~68 % of core, placer handled 68 % before | not started |
| **3** | **SRAM** program store per engine (256×32) | large: fetch pipeline + chain-prefetch redesign (W3 F27) | weeks | high: macro PDN, new DRC/LVS/precheck | not started |
| **4** | **Third engine** as a flow-control shim | needs Stage 3 | weeks | high | not started |
| — | **Do nothing**: keep rates matched | none | — | drops on mismatch | current ASIC |

## Stage 0 — program-level flow control (no RTL)

Three expressible mechanisms with the current ISA (`TX_EMPTY`,
`TX_NOT_EMPTY`, `RX_FULL`, `RX_NOT_FULL`, `WAIT_COND`):

1. **Producer pacing.** The producing engine waits while its own RX FIFO is
   full before starting another transaction:
   `WAIT_COND ., 0, RX_NOT_FULL` at the top of the loop. This is what
   `programs/spi_master_paced.asm` does — the peer sees longer CS gaps
   instead of lost bytes.
2. **Consumer ready line.** The slow side drives a vpin (AUX/DATA slot) high
   while it can accept data; the producer samples it with `WAIT_COND`/
   `DATA_IN_1`. Requires a wire and a peer/driver that honours it.
3. **XON/XOFF.** The slow side transmits `0x11`/`0x13` and the peer's driver
   pauses. Works over an existing byte stream (e.g. a UART link), costs
   program states, and only helps if the far end implements it.

Rate arithmetic (why Stage 0 is mandatory before Stage 1/2 help):
UART 115200 = 11.5 kB/s, SPI 1 MHz = 125 kB/s, ~11×; matching needs
SCLK ≈ 92 kHz or pacing.

**Status of the artefact:** `programs/spi_master_paced.asm` assembles
(7 words) and is part of the `w1_build.sh` program set. Its engine-level
co-sim test **passes**: 16 transactions fill the bench RX FIFO
(`FIFO_DEPTH=16`), and with a 17th byte offered the program stalls on
`WAIT_COND RX_NOT_FULL` — no 17th transaction, `sticky_rxovr` clear — while
the RTL and the golden model agree cycle for cycle.

The earlier divergence at the FIFO boundary turned out **not** to be a
golden-model ordering bug: the bench had two clock drivers (the
`always #5` generator plus a cocotb `Clock`) and `await ReadOnly()` could
fire a whole timestep late, so one loop iteration occasionally spanned
20 ns instead of 10 and the RTL advanced an extra clock without the model.
The bench now has a single clock driver and the harness advances on
absolute timers aligned 1 ps after each edge, so an edge cannot be missed.
`golden.py` needed no change (F56).

### Worked case: sync → sync at a mismatched rate (S5 6 → S5 16)

Two attempts were made to measure this end to end; the first (a host-fed S5
master into an S5 sink through the bridge) was withdrawn, the second
produced a clean, golden-exact result at the engine level.

**Why the original "8 of 40" is meaningless.** That test pushed all N words
into the source's host TX FIFO before starting it, so `N-16` were dropped
silently by the FIFO (F53, the top's `FIFO_DEPTH` is 8, so `N-8`), and the
sink also pushed its unused RX FIFO. Three loss mechanisms were mixed.

**The bridge stops after one FIFO fill (F64).** With the source fed
honestly (on-demand from `TX_STATUS`) the bridge delivers exactly 12 frames
and then freezes with the source RX full, the sink TX empty, `br_en = 1`,
`route0 = 0x81` and every pop condition satisfied — yet `b_rx_pop0 = 0`.
The combinational bridge block is not re-evaluated when the destination
`tx_count` changes, because that count is only read inside the `dst_ok`
function. Writing `BRIDGE_EN` off/on resumes delivery at exactly the stall
point (12 → 24). That is either an Icarus `always @*` sensitivity
limitation or a real sensitivity bug in `pe_top.v`; it needs a lint /
synthesis check before any sustained bridge traffic is claimed. It is not
fixed here (RTL change out of scope), and it does not affect the engine
co-simulation.

**The measured matrix (engine level, golden-exact).** Producer:
`madeup_sync5_gen[_paced]` — a free-running S5 receiver (`SHIFT_IN 5` +
`PUSH_RX`) at 6 cycles/bit. Consumer: the test pops the RX FIFO every
`drain` cycles, which is the rate-mismatch knob. Bench FIFO depth 16.

| Case | Drain | Result |
|---|---|---|
| unpaced, 3× slow consumer | 120 cycles | FIFO fills to 16, **`sticky_rxovr = 1`** (bytes lost) |
| paced, 3× slow consumer | 120 cycles | FIFO fills to 16, **`sticky_rxovr = 0`** for the whole run; program parks and resumes on each pop |
| unpaced, consumer keeps up | 20 cycles | no overflow (~300 pops in 6000 cycles) |
| paced, consumer keeps up | 20 cycles | no overflow, no measurable cost |

So `WAIT_COND ., 0, RX_NOT_FULL` before the frame is sufficient: the
mismatch is paid in time, not bytes, with no RTL, pin or config change.

**The flow-control ladder for this case**, cheapest first:

| Option | Mechanism | Cost | Effect |
|---|---|---|---|
| **A. Match the rates** | source `BIT_PERIOD` = sink `BIT_PERIOD` | none | zero loss, throughput = slow side |
| **B. Producer pacing** | `WAIT_COND ., 0, RX_NOT_FULL` before each frame | program only | drops become stalls; measured, see table |
| **C. Shared-vpin ready line** | sink drives a vpin high while it can consume; source `WAIT_COND` on `DIN`/`AIN` | one pin, two program states | direct visibility; no 2×depth blind spot; suits multiple producers |
| **D. In-band credit** | S5 full duplex: reserve a returned bit/code as credit | protocol change + a vpin loopback | no extra pin, but the peer must cooperate |
| **E. More depth** | Stage 1/2 | bench free; ASIC re-harden | burst tolerance only (2×depth bytes) |
| **F. Third-engine shim** | Stage 4 | needs Stage 3 | not useful: no RX→RX path, 16 bytes |

**Recommendation:** B, then A when throughput matters. B is `RX_NOT_FULL`
pacing exactly as `spi_master_paced` already proves; the producer stops
clocking and the peer sees a longer CS gap, which is legal for any
CS-framed sync protocol (not for a protocol that requires a continuous
clock — that needs C, i.e. clock stretching/ready).

**Before this can be claimed end to end through the chip**, F64 must be
resolved (or the bench must kick `BRIDGE_EN` after every stall, which is a
workaround, not a fix). The engine-level matrix above is the part that is
cycle-exact verified today.

## Stage 1 — depth parameter + overflow visibility (bench-first)

- Replace the hard-coded `5'd8` comparisons in `pe_top.v` (bridge `dst_ok`,
  status words, full/empty) with parameters. The status fields are 5 bits;
  depths above 31 need wider fields.
- Add the missing **sticky host-TX-overflow** flag: today a direct host push
  into a full host FIFO is dropped silently (documented gap).
- Bench build (`z7010_top`) may pass `FIFO_DEPTH = 32`, which is nearly free
  on the FPGA (the whole design uses 300 LUTs of LUTRAM); the ASIC config
  stays at 8, so no re-harden is implied.
- Evidence to produce: top suite green at both depth values, plus a test
  that the new sticky bit latches on overflow.

## Stage 2 — ASIC depth 16 (one re-harden)

| Depth | Area (est.) | vs core |
|---|---|---|
| 8 (shipped) | 712,741 µm² (measured) | 58.99 % |
| 16 | ~820,000 µm² | ~68 % |
| 32 | ~927,000 µm² | ~77 % (the 81 % case already failed placement) |

Depth 16 buys 1.39 ms at 115200 (vs 0.70 ms) and 128 µs at 1 Mbit/s — host
USB jitter and short protocol turnarounds, **not** a sustained mismatch.
Cost is a full harden + DRC/LVS/precheck re-run for a bench-grade benefit;
only do it if the host path is measurably jittery.

## Stage 3 — SRAM program store (the capacity path)

- 256 × 32 per engine instead of 64 × 32 flops; core-only estimate
  ~275 k µm² and a three-engine SRAM top ~500 k µm² (~41 % of core).
- But packet chaining reads `prog[pc+1]` **combinationally**; a synchronous
  SRAM forces a fetch pipeline and a chain-prefetch redesign (W3 F27).
- Adds macro integration: TT SRAM PDN recipe (`ExtendPowerStripes`), halo,
  Metal4 power, new DRC/LVS/precheck, and the golden model/mutation harness
  must be re-verified.
- Buys: 256-word programs, a third engine, and area headroom for deep FIFOs.

## Stage 4 — third engine as a flow-control shim

- Only meaningful after Stage 3 (area/complexity).
- The bridge has no RX→RX or TX→TX path, so a shim engine must either be a
  real endpoint on its own pins or use an external **pin loopback**
  (`E0.RX → E2.TX`, wire, `E2.RX → E0.TX`).
- Its value is **programmable flow control** (credit counters, XON/XOFF,
  per-protocol turnaround), not buffer capacity: an engine holds only
  8 + 8 bytes of FIFO.
- Engine 2 in the shipped build has **no logic** — do not route to
  destination 2; it silently eats source bytes.

## Decision guide

- **Matched or bursty rates, current hardware** → Stage 0 only (pacing or a
  ready line). No silicon change.
- **Host-driven traffic with USB jitter** → Stage 1 on the FPGA bench, and
  consider Stage 2 if it must be an ASIC claim.
- **Sustained SPI↔UART mismatch** → Stage 0 is the fix; depth does not help.
- **Need 256-word programs or a third engine** → Stage 3, then Stage 4.
