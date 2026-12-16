# Flow-control options for bridged protocols

> **Status:** current analysis + flow-control design options (updated
> 2026-12-17). Alternatives to absorb rate mismatch between two bridged engines
> (or an engine and the host), ordered by cost.
>
> **Configuration note:** originally written (2026-12-13) against the
> **2-engine flop** Week-4 record (Stage 0 / depth 8). The current tree is the
> **3-engine SRAM configuration, signed off as `sram_g38` (2026-12-16)**
> (`docs/SRAM_VARIANT.md`, `docs/EDGE_CAPTURE.md`): the 64×32 SRAM program
> store, the third engine and edge capture are implemented and signed off,
> while FIFO depth remains 8 with the same **buffer-then-drop** bridge
> contract. Program-level flow control / matched rates therefore remain the
> only drop-free mechanisms.
>
> The rate contract is now pinned by explicit top and Rust tests:
> `test_bridge_rate_matched_sustained` (S5 producer 16 vs sink 10 bp: 45
> produced, 44 delivered, 0 lost) and
> `test_bridge_rate_unmatched_sustained_drops` (producer 6 vs sink 24 bp: 102
> produced, 22 delivered, delivered words intact); Rust mirrors these in
> `verif/rustdv_tb/src/items.rs`.
>
> Context: the bridge is **buffer-then-drop**. There is no ready/valid toward
> the wire; when a destination TX FIFO is full the bridge stops moving
> bytes, the source RX FIFO fills, and the next received byte sets
> `sticky_rxovr` and is lost (F51, F53). Only program-level flow control or
> matched rates avoid that.
>
> **Short version, and who must be master/slave:**
> [`docs/TRANSLATION_TOPOLOGY.md`](TRANSLATION_TOPOLOGY.md).

## The options

| Stage | What | RTL change | Cost | Risk | Status |
|---|---|---|---|---|---|
| **0** | Flow control in the **programs**: pace the producer, honour a ready pin, or XON/XOFF | none | program work | peer must cooperate; no silicon change | template `programs/spi_master_paced.asm` assembles; co-sim gate **green** |
| **1** | Parameterise `FIFO_DEPTH`/`HOST_DEPTH`, add sticky host-TX-overflow flag | small, bench-only for the depth | days | low; ASIC config unchanged | not started |
| **2** | ASIC FIFO **16** | config/parameter | one re-harden | moderate: ~68 % of core, placer handled 68 % before | not started |
| **3** | **SRAM** program store per engine (64×32 two-port macro) | large: fetch pipeline + chain-prefetch redesign (W3 F27) | weeks | high: macro PDN, new DRC/LVS/precheck | **implemented and signed off** in the current tree (`sram_g38`, 2026-12-16; `docs/SRAM_VARIANT.md`, `docs/DRT_CONVERGENCE.md` §18.28) |
| **4** | **Third engine** as a flow-control shim | needs Stage 3 | weeks | high | **third engine (`u_e2`) exists and is signed off** in the current tree (also capture and bridge tests); a dedicated shim program is still design work |
| — | **Do nothing**: keep rates matched | none | — | drops on mismatch | current bridge contract (both configurations) |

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
| **C. Shared-vpin ready line** | sink drives a vpin high while it can consume; source `WAIT_COND` on its third input slot | one pin, two program states | direct visibility; no 2×depth blind spot; stop-and-wait; **implemented and tested** |
| **D. In-band credit** | S5 full duplex: reserve a returned bit/code as credit | protocol change + a vpin loopback | no extra pin, but the peer must cooperate |
| **E. More depth** | Stage 1/2 | bench free; ASIC re-harden | burst tolerance only (2×depth bytes) |
| **F. Third-engine shim** | Stage 4 | needs Stage 3 | not useful: no RX→RX path, 16 bytes |

**Recommendation:** B, then A when throughput matters. B is `RX_NOT_FULL`
pacing exactly as `spi_master_paced` already proves; the producer stops
clocking and the peer sees a longer CS gap, which is legal for any
CS-framed sync protocol (not for a protocol that requires a continuous
clock — that needs the ready line below).

### Variant 2 — the ready line (implemented, no RTL)

Direct consumer visibility, for when the producer cannot observe its own RX
FIFO or the FIFOs must stay empty:

- **Consumer** (`programs/madeup_sync5_tx_rdy.asm`) drives `AUX` as READY,
  high before the stalling `POP_TX` and low on the instruction that claims
  the byte. The ordering matters: the program is parked *inside* `POP_TX`
  when the FIFO is empty, so a pin change after it could never run.
- **Producer** (`programs/madeup_sync5_gen_rdy.asm`) waits on its third
  input slot before each frame. Note the COND name follows the **input
  slot**, not the map name: a pin mapped through `AIN` is read with
  `AUX_IN_1` (the maps are `DIN→DATA`, `CIN→CLK`, `AIN→AUX`).
- **Slot budget:** the consumer needs a free drive slot. A UART transmitter
  has two spare; an SPI master uses all three (`DATA`/`CLK`/`AUX`), so its
  S5 variant drops CS and uses `AUX` for READY.
- **Trade-off:** one ready bit is stop-and-wait — one byte in flight,
  throughput = the round trip (producer frame + consumer frame + ~4 cycles
  of `pe_sync`/`WAIT_COND` latency). RX pacing keeps 16 in flight for free.
  A credit of K needs more pins or a time-encoded protocol.

Measured: engine suite `test_madeup_sync5_tx_rdy_handshake` (READY high when
empty, low during the frame, high after) and
`test_madeup_sync5_gen_rdy_waits` (no frame while READY is low, resumes
when high), both cycle-exact against `golden.py`; top-level
`test_translate_ready_line_handshake` runs producer → bridge → consumer with
the handshake on a shared vpin and delivers **88 words** in one run.

| | Ready line | RX pacing |
|---|---|---|
| Pins | 1 free drive slot | 0 |
| In flight | 1 (stop-and-wait) | 16 |
| Latency | low (FIFOs stay empty) | up to 16 byte times |
| Works without the bridge | yes | no |

### Verified on the stock protocols

The framing is untouched; only a gate between frames is added.

| Check | What is proven |
|---|---|
| `test_uart_tx_rdy_keeps_8n1` | `uart_tx_rdy.asm` still decodes as standard **UART 8N1** at `BIT_PERIOD` (stock decoder), READY high when idle, low while a frame is on the line |
| `test_spi_master_rdy_keeps_mode0` | `spi_master_rdy.asm` still produces **SPI mode 0** frames (stock `SpiResponder` decodes them), and no clock is generated while READY is low |
| `test_flow_spi_to_uart_paced` (top) | stock-SPI producer, paced on `RX_NOT_FULL`, → bridge → stock **UART 8N1**; 8/8 bytes, decoded by the unchanged UART decoder |
| `test_flow_spi_to_uart_ready` (top) | `spi_master_rdy` waits on `uart_tx_rdy`'s READY pin across two engines; 4/4 bytes, same decoder |

**I2C is not covered by a flow-control test yet, and the reason is
structural:** the stock `i2c_master.asm` performs one transaction and then
`HALT`s, so it cannot sustain a stream and there is nothing to pace. The
recipe is the same as SPI — gate between transactions, never inside one
(a stall may sit between `STOP` and the next `START`, or use the existing
clock-stretch path `cd_stretch` for a mid-frame pause) — but it needs a
looping I2C program (write address, read byte, `PUSH_RX`, repeat) before
either variant can be measured. What *is* verified for I2C is the protocol
itself (`test_i2c_master_matches_golden`).

One asymmetry worth knowing: **RX pacing only works for a master.** A
UART/I2C *receiver* cannot stop the far-end sender by refusing to sample —
the bytes are simply lost on the wire. A receiver-side producer (e.g. UART
RX feeding the bridge) therefore needs the ready line driven *toward the
peer* (an RTS-like signal), or the sender must pace itself. `WAIT_COND
RX_NOT_FULL` is protection for engines that generate the clock.

### CS-framed SPI on a stock MCU

CS framing is SPI's native framing — there is no start/stop bit, so the chip
select is the only delimiter, and an idle bus is SCLK stopped with CS high.
Arbitrary gaps between frames are therefore not a protocol change; pacing
(and the ready line) only makes that gap longer.

Checks on the MCU side:

| Concern | Reality |
|---|---|
| Idle gap | Unlimited for practically all slaves; CS high parks the peripheral |
| CS setup/hold | Usually 0–20 ns; this master gives a full `BIT_PERIOD` of CS setup |
| Minimum CS-high time | A few ns to one SCLK on some parts; a deliberate gap meets it |
| Hardware NSS modes | Fine, except *NSS pulse* (one pulse per word) and *NSS ignored / 3-wire* (the slave shifts on any clock, so CS means nothing and framing comes from the clock count) |
| DMA bursts | Many masters keep CS low for a whole burst; then the pacing granularity is the burst, still legal |
| CS-high timeouts | Rare (some ADCs / protocol engines reset on a long CS high); check the datasheet if the gap can reach milliseconds |

Two framing choices, both supported:

1. **One byte per CS** — what every `spi_master*` program here does; most
   compatible, and the inter-byte gap is where pacing acts.
2. **CS held across N bytes** — a small program variant (assert CS, loop
   `SHIFT_IO`, deassert); pacing then acts between those transactions.

Direction decides who can pace:

- **Engine master → MCU slave:** works. The MCU sees ordinary frames with
  longer gaps. This is the pairing the `test_flow_spi_to_uart_*` tests model.
- **MCU master → engine slave:** the data path works within the envelope
  (receive-only ≈5–10 MHz, 10 MHz at 6 cycles/bit demonstrated; full duplex
  ≈2–4 MHz because two edge waits per bit are needed; the reference
  project's SPI target is documented at MISO 1 MHz / MOSI capture 500 kHz).
  Flow control does **not** work: the engine owns neither SCLK nor CS, so it
  cannot insert a gap. Back-pressure must come from the MCU firmware (a
  GPIO it polls, or one byte per CS with the firmware deciding when to start
  the next), or from matched rates.

**F64 is fixed, so this is now end to end.** The bridge's combinational
block was not sensitive to the destination `tx_count` (read only inside
`dst_ok`); `dst_ok` now takes the counts and host-push flags as arguments.
The regression `test_bridge_keeps_moving_past_first_fill` drives the paced
generator into the S5 sink through the bridge and delivers **110 frames**
(previously the bridge froze at 12). With that fixed, pacing is a working
top-level answer as well as an engine-level one.

## Route capacity: why 16 bytes

A byte that the source has received but the destination has not yet started
to transmit sits in one of exactly two places:

1. the source engine's **RX FIFO** (written by `PUSH_RX`, read by the
   bridge), and
2. the destination engine's **TX FIFO** (written by the bridge, read by
   `POP_TX`).

The bridge stores nothing: it is one combinational block that asserts
`b_rx_popN` and calls `do_dst(...)` in the same cycle (`pe_top.v` `dst_ok`/
`do_dst` and the crossbar `always @*` at `src/pe_top.v:550-634`), and both
take effect on the same clock edge. Both FIFOs are 8
deep in the current configuration (`pe_top.v:82-83` `localparam FIFO_DEPTH = 8`,
`HOST_DEPTH = 8`, passed to all three engines at `:188`, `:208`, `:232-233`), so

```
D = 8 (source RX) + 8 (dest TX) = 16 bytes in flight per route.
```

- **Not 8:** the bridge keeps draining RX into TX until TX is full, so a
  burst splits across both. With a stalled consumer: 8 land in RX, move to
  TX; the next 8 fill RX; the **17th** `PUSH_RX` is the first to be lost.
- **Not 17:** `POP_TX` removes a byte at the *first bit* of its frame, i.e.
  popping is the consumption event. A byte already in the OSR no longer
  occupies buffer space and adds no capacity.
- **Where the loss happens:** the bridge tests `dst_ok(dsel)` *before*
  popping (the `always @*` crossbar block in `pe_top.v`; `dst_ok` is at
  `src/pe_top.v:550`), so with a full destination it simply stops. The
  source RX then fills and the loss is the source's own `PUSH_RX` setting
  `sticky_rxovr`. That is why `WAIT_COND ., 0, RX_NOT_FULL` is the correct
  check — it watches the same 8 bytes that overflow.
- **Caveats on the number:** `tb_engine.v` instantiates `FIFO_DEPTH(16)`, so
  the engine bench has `D = 32`; `tb_top`/the ASIC have `D = 16`. Mixing
  them (16-deep engine under an 8-deep `pe_top`) is what corrupted one early
  measurement. If several sources route to one destination, the 8 in its TX
  is shared, so each source's slack is its own 8 RX plus a fair share of
  that 8. The host route is the same arithmetic: host TX FIFO 8 + engine TX
  8 = 16.

## The best achievable on a mismatch

Everything follows from one invariant: for each route,

> **a translation is loss-free exactly while `produced(t) − consumed(t) ≤ D`
> for all `t`.**

| Mode | Guarantee | Throughput | Added latency |
|---|---|---|---|
| **A. Match the byte rate** | `T_B/T_A = bits_A/bits_B` | maximum (slow side's line rate) | one frame |
| **B. Unpaced burst / jitter** | cumulative deficit never exceeds `D`, no sustained excess | peak average = slow side | ≤ `D × T_consumer` |
| **C. Producer pacing** (`WAIT_COND RX_NOT_FULL`) | deficit saturates at `D` and waits | exactly the slow side | ≤ `D × T_consumer` + 1 frame |
| **D. Host-mediated** (A → host → B) | host RAM is the buffer; host paces from counts | host link | host round-trip |

Numbers for UART 115200 ↔ SPI: a UART 8N1 byte is 10 bits = 86.8 µs, an SPI
byte at 1 MHz is 8 µs — a **10.9×** mismatch. Matching needs
SCLK ≈ **92.16 kHz** (10 bits vs 8 per byte). Unpaced slack is **16 bytes**:
1.39 ms of UART time or 128 µs of 1 MHz SPI time. Paced, the pair runs at
**11.5 kB/s** whatever the instantaneous ratio.

So the best the current design can do is **C**: lossless at any ratio,
including 1000×, at the cost of throughput equal to the slow side and up to
`D` bytes of queueing latency. A store-and-forward bridge can only turn rate
into *time* or into *loss*; no FIFO depth changes that.

## Conditions for a trouble-free translation

All of these must hold at once; each is a failure mode observed here.

1. **Byte-granular framing.** The bridge moves bytes. Sub-byte frames must
   be masked or widened (F58). Bit-level recoding (Manchester→NRZ, 8N2→8N1)
   is done by the per-engine program, not by the bridge.
2. **The deficit invariant holds** — one of A/B/C/D. "Rates look similar" is
   not a condition.
3. **The producer can stall.** Pacing stretches CS gaps, so the far end must
   be CS-framed (or support clock stretching). A protocol that demands an
   uninterrupted clock needs a ready line instead (option C of the ladder).
4. **The consumer can always consume.** It must not overflow an undrained
   FIFO of its own, and its TX FIFO must have room for the bridge.
5. **No hidden drop point upstream.** A host push into a full engine TX FIFO
   is silent (F53); feed from `TX_STATUS`, or keep the host out of the path.
6. **Deadlines cover the queueing.** Worst-case added latency is
   `D × T_consumer`; response-timeout protocols must budget for that, not for
   the bit time.
7. **One clock domain.** Both engines share the 60 MHz clock, so there is no
   CDC rate term — the one thing genuinely free here.
8. **Loss degrades, it does not corrupt.** If a byte is lost anyway, a
   CRC/stop-bit check must catch it; the bridge has no packet boundary and
   will splice.

## How the reference project handles the same problem

The vendored reference (`reference_project/protocol-emulator-asic-work-v2-final`)
is a *different architecture* and does not translate on-chip:

- **One** `pe_engine`, five protocol lanes under non-preemptive EDF
  (`README.md`). There is no route table and no engine-to-engine path; every
  byte a lane transmits came from the host, every byte it receives goes back
  to the host. Its "translation" is learn → spec → emulate across two chips
  (the Protocol Inference Tile), which is host-mediated, not live forwarding.
  Lanes coordinate in *time* via `POST`/`WAIT`/`OBSERVE` flags, not in bytes.
- **Rate mismatch is reported, never stalled**: four **2-deep** tagged TX
  queues (`TXD = 2`, `TXN = 4`, `project.v:730`), sticky **TX-full** on a
  refused push, a per-lane **underrun** that sends a zero byte to keep
  framing, and a sticky **RX-drop**. `HOST_INTERFACE.md`: *"the host has no
  back-pressure pin, so a flag in the stream is the only honest answer."*
- What it *does* solve is **time**: non-preemptive EDF with worst-case
  response-time analysis (pyRTA cross-check, Lean-checked scheduler), 2-byte
  staging as the jitter absorber, `ARM`/`REARM` reactive release, protocol
  flow control where it exists (I²C clock stretch is surfaced in the status
  byte), and the host firmware as the byte-level rate matcher.

So: the reference has the same physical mismatch problem, does not absorb it
in silicon, and pushes the policy to the host with flags. Our bridge removes
the host from the byte path — a capability the reference lacks — but we copy
its weakness instead of its strength: there is no host-visible drop/overflow
flag. The two are complements: their model is *observe and let the host
pace*, ours is *forward in silicon and let the program pace*.

## Stage 1 — depth parameter + overflow visibility (bench-first)

- Replace the hard-coded `5'd8` comparisons in `pe_top.v` (bridge `dst_ok`,
  status words, full/empty) with parameters. The status fields are 5 bits;
  depths above 31 need wider fields.
- Add the missing **sticky host-TX-overflow** flag: today a direct host push
  into a full host FIFO is dropped silently (documented gap).
- Add **host-visible engine RX-overflow / bridge-drop** sticky bits. Today
  `sticky_rxovr` is engine-internal and `irq` only pulses on `HALT_IRQ`, so
  the chip top reports a loss only by absence of a byte. The reference
  project's status frame is the model (`tx_full_sticky`, `rx_drop_sticky`,
  per-lane underrun). Without this, "report, never stall" is impossible and
  programs must rely on pacing alone.
- Bench build (`z7010_top`) may pass `FIFO_DEPTH = 32`, which is nearly free
  on the FPGA (the whole design uses 300 LUTs of LUTRAM); the ASIC config
  stays at 8, so no re-harden is implied.
- Evidence to produce: top suite green at both depth values, plus a test
  that the new sticky bit latches on overflow.

## Stage 2 — ASIC depth 16 (one re-harden)

These area estimates date from the **Week-4 two-engine flop** record; the
depth-8 row is that record, not the current three-engine SRAM configuration
(which signed off at 705,284 µm² = 58.38 % in `sram_g38`):

| Depth (2-engine flop study) | Area (est.) | vs core |
|---|---|---|
| 8 (Week-4 record, not current) | 712,741 µm² (measured) | 58.99 % |
| 16 | ~820,000 µm² | ~68 % |
| 32 | ~927,000 µm² | ~77 % (the 81 % case already failed placement) |

Depth 16 buys 1.39 ms at 115200 (vs 0.70 ms) and 128 µs at 1 Mbit/s — host
USB jitter and short protocol turnarounds, **not** a sustained mismatch.
Cost is a full harden + DRC/LVS/precheck re-run for a bench-grade benefit;
only do it if the host path is measurably jittery.

## Measured: both directions at once (2026-12-13)

A byte-level bridge is only *bidirectional* if two routes run together. That
is now built and measured, not inferred from the crossbar.

**The SPI side had to become a transmitter.** `programs/spi_slave.asm` is
receive-only ("MISO is not driven"). `programs/spi_slave_io.asm` (48 words)
adds the transmit half: MISO is presented by `SHIFT_OUT ., 1` — MSB-first, so
each call drives `OSR[31]` and shifts left — issued *after* the sample it
follows, ~10 cycles after one rising edge and ~20 before the next. The bit
period (8) is only the shifts' completion spacing; the master still owns the
clock.

Two program-level choices decide whether this works at all:

- **`POP_TX` inside the frame, not at the top of the loop.** A byte that
  arrived while the previous frame was still on the wire must be the one the
  next frame sends.
- **`POP_TX ..., 1, NEVER`** so a frame is clocked in even when the TX FIFO is
  empty (idle pattern 0xFF). Without it the bridge only works while both
  directions have data — and `POP_TX`'s two fields steer opposite paths, which
  is written up in [`ISA.md`](ISA.md#opcodes).

**The measurement** — `test_translate_spi_uart_both_directions`
(`verif/top/test_translate.py`), 16/16 in the top suite:

```text
E0 uart_tx        UART TX (vpin 8 = uio[3])
E1 uart_rx        UART RX (vpin 0 = ui_in[3])
E2 spi_slave_io   MISO vpin 5 (uio[0]), MOSI vpin 1, SCLK vpin 2, CS vpin 3
ROUTE1: E1 RX -> E2 TX        ROUTE2: E2 RX -> E0 TX      BRIDGE_EN = 0b110
```

Each round drives a UART byte in, waits on E2's `TX_STATUS` until the bridge
has delivered it, then clocks one 1 MHz SPI frame and checks both directions
from that same frame: MISO carries the UART byte (`0xA5`, `0x3C`) while the
frame's MOSI bytes (`0x5A`, `0xC3`) appear on the UART wire, decoded by the
unchanged 8N1 decoder. Every MISO bit is also checked for `uio_oe`, so a
released pin cannot pass as a driven one. The byte pairs are bit-reversals of
each other, so swapping the two routes is caught.

**What this does not change.** The deficit invariant of this document still
governs each direction separately: the UART side is ~11.5 kB/s at BP 521, the
SPI slave ~125 kB/s at 1 MHz SCLK, so UART→SPI is safe and SPI→UART needs the
master to pace (8 + 8 bytes of buffer ≈ 1.4 ms at that ratio) or a ready line
toward the peer. `sticky_rxovr` latches on an RX overflow but is not yet
host-visible (Stage 1), so a loss shows up as a missing byte, not a flag.


## Stage 3 — SRAM program store (the capacity path) — implemented

- **Implemented as 3 × 64×32** two-port SRAM macros (`RM_IHPSG13_2P_64x32_c2`),
  one per engine, not the original 256×32 idea. Yosys synthesis estimate
  (2026-12-13): 604,531 µm² ≈ 50 % of the core; final routed placed area
  (`sram_g38`): **705,284 µm² = 58.38 %**. The original ~41 % estimate was
  low because it predates the full three-engine logic, ECO/hold buffering and
  post-route repair.
- Packet chaining reads the chain successor through the second SRAM port with
  a fetch pipeline; `tools/golden.py` models `FETCH2` cycle-exactly (W3 F27).
- Macro integration is complete: `ExtendPowerStripes` PDN, halo 43/10,
  TopMetal1, DRC/LVS/precheck all clear in `sram_g38`.
- Delivered benefits: a third engine, edge capture reusing engine 2's SRAM,
  and enough area headroom to close at 60 MHz. Programs are 64 words (the ISA
  PC/addressing is still 6 bits); deeper FIFOs were not added.

## Stage 4 — third engine as a flow-control shim — engine exists, shim program open

- The third engine (`u_e2`) is instantiated and signed off in the current
  tree; `test_protocol_bridge.py` exercises all three engines including
  SPI↔I²C bridging through engine 2. In the historical **2-engine flop
  record** (`docs/LIMITATIONS.md`) engine 2 had no logic.
- A dedicated flow-control shim **program** has not been written.
- The bridge has no RX→RX or TX→TX path, so a shim engine must either be a
  real endpoint on its own pins or use an external **pin loopback**
  (`E0.RX → E2.TX`, wire, `E2.RX → E0.TX`).
- Its value is **programmable flow control** (credit counters, XON/XOFF,
  per-protocol turnaround), not buffer capacity: an engine holds only
  8 + 8 bytes of FIFO.

## Decision guide

- **Matched or bursty rates, current hardware** → Stage 0 only (pacing or a
  ready line). No silicon change; the current `sram_g38` tree already includes
  Stage 3 and the third engine.
- **Host-driven traffic with USB jitter** → Stage 1 on the FPGA bench, and
  consider Stage 2 if it must be an ASIC claim.
- **Sustained SPI↔UART mismatch** → Stage 0 is the fix; depth does not help.
- **Need a flow-control shim** → write a program for the existing third
  engine (Stage 4).
