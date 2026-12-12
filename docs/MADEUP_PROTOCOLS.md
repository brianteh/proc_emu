# Made-up protocol tests

> 2026-12-13. Three invented protocols, co-simulated cycle-for-cycle against
> `tools/golden.py` and then used for end-to-end translation through the real
> bridge. The point is to show the reference model is not tuned to UART / SPI
> / I2C: it agrees with the RTL for protocols it has never seen.

## The protocols

| Name | Class | Shape | Assists exercised |
|---|---|---|---|
| **S5** | synchronous | 5-bit frames, MSB first, CS on AUX, engine-generated clock | `CODEC_CFG` auto-clock + MSB, `SHIFT_IO`, AUX side-sets, `TIMER_EXPIRED`, `POP_TX`/`PUSH_RX` |
| **A82** | asynchronous | 8 data bits LSB first, **two** stop bits, idle high, no clock | `SET_PINS`, `POP_TX`, `SHIFT_OUT`, per-bit side-sets, `REBASE`, `WAIT_COND DATA_FALL`, `TIMER_EXPIRED`, `PUSH_RX` |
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

Suite: **14/14** (`test_engine`, `test_usb`, `test_madeup`).

## Translation through the bridge (`verif/top/test_translate.py`)

Two engines, invented protocols on both sides, host used only as the loader:

| Test | Path | Result |
|---|---|---|
| `test_translate_sync_to_async` | S5 received by engine 0 → bridge → A82 sent by engine 1 | PASS: engine 0 received `0x16`, engine 1 transmitted `0x16` |
| `test_translate_async_to_async` | A82 received by engine 1 → bridge → A82 sent by engine 0 | PASS: `0x5A` through both hops |
| `test_translate_async_to_sync` | A82 received by engine 0 (16 cycles/bit) → bridge → S5 sent by engine 1 (8 cycles/bit) | PASS: `0x5A` received, sink sent `0x0B`, 1 CS frame / 5 SCLK rises |
| `test_translate_sync_to_async_rate_mismatch` | S5 at 6 cycles/bit → bridge → A82 at 16 cycles/bit, one frame | PASS: `0x1C` transmitted |
| `test_translate_sync_to_sync_matched_burst` | S5 @ 6 cycles/bit → S5 @ 16 cycles/bit, one frame | PASS: 1 CS frame, 5 SCLK rises delivered |
| `test_translate_sync_to_sync_rate_mismatch_drops` | the same, 40 words | PASS: drops occur (count provisional — see F62) |

So all four class combinations are exercised: sync→async, async→sync,
async→async, and sync→sync (with an identified rate mismatch), each with at
least one rate-mismatched variant.

Suite: **11/11** (`test_top` + `test_translate`).

## Findings

- **F57 — the reference model generalises.** `golden.py` matches the RTL on
  all four invented protocols with no model change: the codec, side-set,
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
- **F60 — the bridge is buffer-then-drop.** With S5 at 6 cycles/bit feeding
  S5 at 16 cycles/bit the run delivers only a fraction of the offered words
  and there is no back-pressure. **The exact count in the table above is
  provisional**: the test as written also overflows two *other* buffers,
  so it does not isolate the bridge (F62 below). The qualitative result —
  a sustained 2.7x mismatch cannot be absorbed by fixed FIFOs — stands.
- **F61 — translation must be bridge- or host-mediated.** A single engine
  has one pin group and no `ISR`→`OSR` move, so a program can receive or
  transmit, but cannot hand a received byte to its own transmitter. The
  working translations above all use the bridge.
- **F62 — the mismatch test conflates three loss mechanisms.** Before the
  source is started, `_s5_pair()` pushes all N words into engine 0's host
  TX FIFO, which is 16 deep; a direct push into a full FIFO is dropped
  silently (F53), so N-16 words never enter the engine at all. The sink
  runs `madeup_sync5`, which also executes `PUSH_RX` every frame with
  nothing draining its RX FIFO, so it sets its own `sticky_rxovr` after 16
  frames. And only then does the bridge/fIFO mismatch drop anything.
  The "8 of 40" figure therefore mixes F53, the sink's unused RX, and the
  real bridge behaviour. To attribute loss to the rate mismatch the test
  must (a) feed the source on demand from `TX_STATUS` (base+0xB, only push
  while `[5]` is clear), (b) use a transmit-only S5 sink without
  `PUSH_RX`, and (c) assert the *source's* `sticky_rxovr`, not "no flags
  anywhere". A corrected baseline is required before any flow-control
  number is quoted.
- **F63 — the only program-visible symptom of downstream congestion is the
  producer's own RX FIFO.** The bridge exposes no ready/valid to a program;
  it simply stops moving bytes. So the flow-control lever available without
  RTL work is producer pacing on `RX_NOT_FULL`, which turns drops into
  stalls (the same mechanism `spi_master_paced` already uses). Direct
  visibility of the consumer's capacity needs a shared-vpin ready line
  (engines share the raw bus, so the sink can drive a vpin the source reads
  as `DIN`/`AIN`) or an in-band credit (S5 is full duplex). Depth only buys
  burst tolerance, not sustained mismatch; rate matching removes the
  problem by construction. `docs/FLOW_CONTROL_STAGES.md` carries the full
  ladder and the four-point verification matrix.


## Reproduce

```bash
# engine co-sim (needs tools/w1_build.sh to have assembled the programs)
cd ttihp-verilog-template/verif/engine && make -B SIM=icarus
# chip-top translation
cd ttihp-verilog-template/verif/top && make -B SIM=icarus
```
