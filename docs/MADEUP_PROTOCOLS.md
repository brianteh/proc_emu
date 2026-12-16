# Made-up protocol tests

> **Status:** current test description (2026-12-13; updated 2026-12-17).
> Three invented protocol families (S5, A82, E5; four program images),
> co-simulated cycle-for-cycle against
> `tools/golden.py` and then used for end-to-end translation through the real
> bridge. The point is to show the reference model is not tuned to UART / SPI
> / I2C: it agrees with the RTL for protocols it has never seen.

## The protocols

| Name | Class | Shape | Assists exercised |
|---|---|---|---|
| **S5** | synchronous | 5-bit frames, MSB first, CS on AUX, engine-generated clock | `CODEC_CFG` auto-clock + MSB, `SHIFT_IO`, AUX side-sets, `TIMER_EXPIRED`, `POP_TX`/`PUSH_RX` |
| **A82** | asynchronous | 8 data bits LSB first, **two** stop bits, idle high, no clock | `SET_PINS`, `POP_TX`, `SHIFT_OUT`, per-bit side-sets, `REBASE` (legacy no-op bit), `WAIT_COND DATA_FALL`, `TIMER_EXPIRED`, `PUSH_RX` |
| **E5** | externally clocked | the far end owns the clock and runs at 6 cycles/bit while the program's `BIT_PERIOD` is 16 | `WAIT_COND CLK_RISE` on `CIN`, `SHIFT_IN ., 1` as a single-bit sample |

Programs: `programs/madeup_sync5.asm`, `programs/madeup_async8n2_tx.asm`,
`programs/madeup_async8n2_rx.asm`, `programs/madeup_extclk_rx.asm` (all in
`tools/w1_build.sh`).

## Engine-level co-simulation (`verif/engine/test_madeup.py`)

Every test does both: (a) the RTL and the golden model must agree on every
drive bit, FIFO count, PC, state, ISR/OSR, CRC and sticky flag, and (b) a
behavioural peer that trusts neither implementation decodes the wire.

| Test | Check | Result |
|---|---|---|
| `test_madeup_sync5_cosim` | two S5 frames each way; peer sees the 5 MOSI bits, engine queues the 5 MISO bits | PASS |
| `test_madeup_async8n2_tx_cosim` | A82 frames decoded from the pin, both stop bits high | PASS |
| `test_madeup_async8n2_rx_cosim` | two A82 frames driven on the input pin, both stop bits checked | PASS (BP=16) |
| `test_madeup_extclk_capture_cosim` | 6 cycles/bit external clock vs `BIT_PERIOD` 16, 8 bits captured | PASS |

Suite at the time of those measurements: 25/25 (`test_engine`, `test_usb`,
`test_madeup`); the current engine suite is **44/44** on both simulators
(`verif/README.md`) after adding SPI modes 0..3, CRC/stuff/misc probes.

## Translation through the bridge (`verif/top/test_translate.py`)

Two engines, invented protocols on both sides, host used only as the loader:

| Test | Path | Result |
|---|---|---|
| `test_translate_sync_to_async` | S5 received by engine 0 → bridge → A82 sent by engine 1 | PASS: engine 0 received `0x16`, engine 1 transmitted `0x16` |
| `test_translate_async_to_async` | A82 received by engine 1 → bridge → A82 sent by engine 0 | PASS: `0x5A` through both hops |
| `test_translate_async_to_sync` | A82 received by engine 0 (16 cycles/bit) → bridge → S5 sent by engine 1 (8 cycles/bit) | PASS: `0x5A` received, sink sent `0x0B`, 1 CS frame / 5 SCLK rises |
| `test_translate_sync_to_async_rate_mismatch` | S5 at 6 cycles/bit → bridge → A82 at 16 cycles/bit, one frame | PASS: `0x1C` transmitted |
| `test_translate_sync_to_sync_matched_burst` | S5 @ 6 cycles/bit → S5 @ 16 cycles/bit, one frame | PASS: 1 CS frame, 5 SCLK rises delivered |
| `test_bridge_rate_matched_sustained` | unpaced S5 producer bp16 → S5 sink bp10 over 4000 cycles | PASS: 45 produced / 44 delivered, 0 drops (sink keeps up) |
| `test_bridge_rate_unmatched_sustained_drops` | unpaced S5 producer bp6 → S5 sink bp24 over 4000 cycles | PASS: 102 produced / 22 delivered; surplus dropped by buffer-then-drop bridge, delivered words intact |

So all four class combinations are exercised: sync→async, async→sync,
async→async, and sync→sync, each with at least one rate-mismatched variant;
the last two tests pin sustained matched-vs-unmatched bridge behaviour rather
than only a short burst. The rustdv UVM-analog testbench mirrors them in
`verif/rustdv_tb/src/items.rs` with identical produced/delivered counts.

Suite at the time of those translations: 15/15 (`test_top` + `test_translate`);
the current chip-top suite is **49/49** on both simulators after bridge-matrix,
CPU-port, capture, and rate tests were added.

## Flow control for a sustained sync→sync mismatch

Measured at the engine level, golden-exact (`verif/engine/test_madeup.py`,
`test_flow_*`). Producer: `madeup_sync5_gen[_paced]`, a free-running S5
receiver at 6 cycles/bit. Consumer: the test pops the RX FIFO every `drain`
cycles. Bench FIFO depth 16.

| Test | Drain | Result |
|---|---|---|
| `test_flow_unpaced_slow_consumer_overflows` | 120 | FIFO fills, **`sticky_rxovr = 1`** |
| `test_flow_paced_slow_consumer_never_overflows` | 120 | FIFO fills, **`sticky_rxovr = 0`**, parks and resumes per pop |
| `test_flow_unpaced_matched_consumer_ok` | 20 | no overflow |
| `test_flow_paced_matched_consumer_ok` | 20 | no overflow, pacing free |

The end-to-end version through the chip's bridge is now measurable too:
`test_bridge_keeps_moving_past_first_fill` (top level) sustains 110 frames
through engine 0 → bridge → engine 1 after the bridge sensitivity fix
(F64).

Two flow-control mechanisms are implemented, both program-only:

| | Producer pacing (`RX_NOT_FULL`) | Ready line (`AUX`/`AIN`) |
|---|---|---|
| Programs | `madeup_sync5_gen_paced`, `spi_master_paced` | `madeup_sync5_gen_rdy` + `madeup_sync5_tx_rdy` |
| In flight | 16 bytes | 1 byte (stop-and-wait) |
| Pins | none | one free drive slot on the consumer |
| Latency | up to 16 consumer byte times | low (FIFOs stay empty) |
| Works without the bridge | no | yes |

## Findings

- **F57 — the reference model generalises.** `golden.py` matches the RTL on
  all four invented protocol images (three families: S5, A82, E5) with no
  model change: the codec, side-set,
  timed-delay, edge-wait and FIFO paths are exercised in combinations the
  original UART/SPI/I2C suites never produced.
- **F58 — `ISR` has no clear instruction.** An MSB-first frame shorter than
  8 bits leaves the previous frame in the upper bits: the second 5-bit S5
  frame is pushed as `(frame1 << 5) | frame2` (masked to 8 bits). The RTL and
  the model both do this, so it is architectural, not a bug; a program must
  use whole-byte frames or mask in software.
- **F59 — the bit-banged asynchronous receiver has a floor.** The A82
  receiver samples correctly at `BIT_PERIOD = 16`; at `BIT_PERIOD = 8` the
  start-edge walk (half bit + full bit) plus the synchroniser latency puts
  the first sample one whole bit late and the byte is shifted
  (`0x27` read as `0x93`). The same program is the reason `uart_rx` is
  validated at 16 and at 521 cycles, never at 8. Minimum usable
  `BIT_PERIOD` for this style of receiver is about 12–16 cycles in RTL
  simulation.
- **F60 — fixed FIFOs cannot absorb a sustained mismatch.** A 2.7x rate
  difference fills the two FIFOs and then loses frames; there is no
  back-pressure to the producer. The measured, isolated numbers are in F62 /
  the flow-control table above.
- **F61 — translation must be bridge- or host-mediated.** A single engine
  has one pin group and no `ISR`→`OSR` move, so a program can receive or
  transmit, but cannot hand a received byte to its own transmitter. The
  working translations above all use the bridge.
- **F62 — the original mismatch test was measuring three things at once.**
  It pushed all N words into the source's host TX FIFO before starting it
  (silent drop, F53), and the sink's `PUSH_RX` overflowed its unused RX
  FIFO, before the bridge lost anything. With on-demand feeding from
  `TX_STATUS`, a transmit-only sink and a free-running producer, the
  isolated result is the flow-control table above: unpaced loses frames
  (`sticky_rxovr`), paced does not.
- **F63 — pacing is the whole fix.** `WAIT_COND ., 0, RX_NOT_FULL` in front
  of the frame keeps `sticky_rxovr` clear for the entire slow-consumer run
  and resumes on every pop. Direct consumer visibility (shared-vpin ready
  line, in-band credit) would remove the pipeline-depth blind spot, and
  depth only buys burst tolerance; `docs/FLOW_CONTROL_STAGES.md` has the
  ladder.
- **F64 — the chip-top bridge froze after one destination-FIFO fill
  (fixed).** Delivery stopped after exactly 12 frames with the source RX
  full, the sink TX empty, `br_en = 1`, `route0 = 0x81` and every pop
  condition true — but `b_rx_pop0 = 0`. The combinational bridge block was
  not re-evaluated when the destination `tx_count` changed, because that
  count was read only inside the `dst_ok` function (Icarus does not add
  function-body signals to `@*`). `dst_ok` now takes the counts and
  host-push flags as arguments; logic unchanged. The regression
  `test_bridge_keeps_moving_past_first_fill` delivers 110 frames (old stall
  point: 12). `pe_top.v` changed since those measurements; the current
3-engine SRAM tree is signed off as `sram_g38` (`docs/SRAM_VARIANT.md`).


## Reproduce

```bash
# engine co-sim (needs tools/w1_build.sh to have assembled the programs)
cd ttihp-verilog-template/verif/engine && make -B SIM=icarus
# chip-top translation
cd ttihp-verilog-template/verif/top && make -B SIM=icarus
```
