# Edge capture: capturing an undescribed bus, analysed on the host

> **Status:** implemented (2026-12-15) and included in the current signed-off
> `sram_g38` build (2026-12-16); this document retains the original design
> plan (§1–§10) followed by the delivered SRAM-reuse implementation (§11).
> **Implemented:** capture control/status at global `0x0F` plus engine-2
> `+0x0E` read; 256-record stop-on-full capture buffer in engine 2's 256×32 SRAM
> while engine 2 is halted (9-bit count; high bits in `CAP_STATUS[11:10]`;
> updated from 64 records in `sram_g40`, §12); 10 cocotb tests (5 capture-path
> + 5 host-inference) + SymbiYosys proof + 5 capture mutants.
> **Host inference added 2026-12-17:** `tools/capture_infer.py` (host-side,
> no RTL change) infers UART/SPI/line-code parameters from dumped records;
> see `docs/PROTOCOL_INFERENCE.md`.
>
> 2026-12-13, implemented 2026-12-15. The goal is the one capability
> this design lacks: watch a bus nobody described, record its edges on chip, and
> let the host CPU classify / decode / break it. It deliberately does **not**
> try to infer on chip — the reference project's PIT does that in fixed-function
> hardware and still needs a second die to close the loop; here the log goes to
> the CPU the chip is already paired with. The delivered form reuses engine 2's
> existing 64×32 program SRAM as the capture buffer (§11), not the 512-flop FIFO in §8.
>
> Related: `docs/PRIMITIVES.md` (item 4 — why this is the highest-value
> addition), `docs/DATA_PATH.md` (FIFOs and the crossbar), `docs/HOST_INTERFACE.md`
> (the register bus), `docs/PROTOCOL_INFERENCE.md` (host-side inference tool,
> external-tool feasibility and results).

## 1. What it does, and what it does not

**Does:** on every edge of the watched pins, store `{cycle stamp, pin levels}`
in a small on-chip buffer; the host arms it, dumps it, and analyses the log.

**Does not:** classify wires, measure a period, decode a frame or recover a CRC.
Those are host-side jobs over the log. It changes no ISA opcode; the SRAM-reuse
variant (§11) uses one engine's program store while that engine is halted, so
the honest statement is "one engine is unavailable while capturing", not
"free".

Why this shape: a 1 MHz bus produces an edge every ~30 cycles; the CPU port
drains a byte every 152 cycles and the host bus one 32-bit word every ~320.
Live capture is therefore impossible at speed, so the buffer is **bounded** —
arm, capture N edges, stop, dump. That is also what the reference does
(`reference_project/protocol-emulator-asic-work-v2-final/docs/SPEC_V4_EDGE_CAPTURE.md`
there is a 46-flop capture path plus a store budget).

## 2. What is captured

| | |
|---|---|
| Watched pins | `vpin_sync[15:0]` — vpins 0–15: the 5 input-only, the 8 bidirectional, and `uo_out[2..4]` |
| Not captured | vpins 16–18 (`uo_out[5..7]`, output-only) — stated as a limitation, not an oversight |
| Record | 32-bit word: `word[31:16] = cycle[15:0]`, `word[15:0] = levels[15:0]` |
| Stamp | free-running 16-bit **core-clock cycle** counter, **absolute**, not reset by arm/clear/stop (only by chip reset); wraps at 65 536 cycles (1.09 ms at 60 MHz, 0.655 ms at the 100 MHz sim clock); the host takes deltas. If the host does not know the core clock rate, only cycle ratios (bit period in cycles) are known, not absolute baud |
| Edge strobe | `|(vpin_rise[15:0] | vpin_fall[15:0])` — the synchroniser already produces both |
| Depth | 64 records with the SRAM-reuse variant (§11), 16 in the flop-only plan. The host reads raw 64-word dumps via engine-2 `+0x0E`; only the first `CAP_STATUS.count` words are valid (trailing words are stale/zero) |
| Stop | stop-on-full; not auto-delivered on fill — host must stop, read `CAP_STATUS`, dump, then clear/arm. `full` (at 64 words) and `overrun` (65th edge attempted) are sticky; an overrun means *edges happened and were not recorded*, which the host must know rather than infer |

At a 60 MHz clock a 1 MHz bus has an edge every ~30 cycles, so 16 records
span ~480 cycles (**8 µs**); at 115 200 baud (bit period ~521 cycles) 16
edges span ~8,300 cycles (**~139 µs**, or ~70 µs at two edges per bit) —
enough for one frame, which is the intended use. The 64-record SRAM variant
(§11) scales these to **~32 µs** and **~0.28–0.56 ms** respectively.

## 3. The block

```
        vpin_sync[15:0] ──┬──────────────► levels
                          │
        rise|fall[15:0] ──┴─► any_edge ──► [ capture FIFO 16 x 32 ]
                                              │ write: {cycle, levels}
                                              │ read : pop → 32-bit word
                                              ▼
                                    host register 0x0E (read)
                                    -> engine-2 +0x0E (read) in delivered form
```

New module `src/pe_cap.v`, no dependence on `pe_engine` (plan only — the
delivered implementation is `CAPTURE=1` logic inside `pe_engine`, using the
existing store; §11). The control/test plan below still applies:

| Port | Meaning |
|---|---|
| `clk`, `rst_n` | same clock as everything else |
| `levels[15:0]` | `vpin_sync[15:0]` |
| `any_edge` | `|(vpin_rise[15:0] | vpin_fall[15:0])` |
| `arm`, `clear`, `stop` | one-cycle strobes from register 0x0F |
| `rd` | read/pop strobe from a host read of engine-2 `+0x0E` |
| `rdata[31:0]` | the popped record |
| `count[6:0]`, `full`, `overrun` | status |
| `cycle[15:0]` | free-running counter (kept in this block) |

Write is synchronous, read is the registered head with the pointer advancing on
`rd` — the same discipline as the engine FIFOs, so a reader either sees a whole
record or none.

## 4. Register map change

Only one global address is free (`0x0F`), so the original plan used it twice —
write = control, read = status — and took `0x0E` away from its current *read*.
**The delivered version does not break `0x0E`:** global `0x0E` stays
`BRIDGE_EN` readback, and `CAP_DATA` lives on engine-2 `+0x0E` read (§11).

| Address | Plan | Delivered |
|---|---|---|
| global `0x0E` | read: CAP_DATA (replacing BRIDGE_EN readback) | unchanged `BRIDGE_EN` readback |
| global `0x0F` | write CAP_CTRL, read CAP_STATUS | **implemented** |
| engine-2 `+0x0E` | — | **read CAP_DATA**, write remains PROG_DATA |

`CAP_CTRL` (write): `[0]` arm, `[1]` clear, `[2]` stop.
`CAP_STATUS` (read): `[6:0]` count, `[7]` full, `[8]` overrun, `[9]` armed.

Removing the `0x0E` readback is a small compatibility break and must be said in
`docs/HOST_INTERFACE.md`: any host reading `0x0E` should read `0x07`.

## 5. Readout paths

**Phase 1 — host bus (implemented).** One 32-bit read per record at engine-2
`+0x0E`: 5-byte transaction ≈ 5.3 µs, so **16 records ≈ 85 µs** (flop plan)
or **64 records ≈ 340 µs** (delivered SRAM-reuse variant, §11). The CPU then
has `{cycle, levels}` for each captured edge.

**Phase 2 — streamed through the crossbar.** Make the capture FIFO a **fifth
crossbar source** (`BR_EN[4]`, `route4`): its bytes can then go to any
destination — the CPU-port engine (the CPU's own protocol), the host RX FIFO, or
a UART engine that puts the log on a wire. Rate, per 4-byte record:

| path | per record | records/s |
|---|---|---|
| CPU port, 8-bit frames at 152 cycles/byte | 608 cycles ≈ 10.1 µs | ~99 k |
| host SPI, one 32-bit transaction | 320 cycles ≈ 5.3 µs | ~187 k |

Worth stating plainly: **the debug bus beats the byte-serial CPU port per
record.** Streaming to the CPU is the right *architecture* (reuse the crossbar,
spend no engine), but it is not faster until the CPU port carries wider frames.

## 6. What the host can then do

With `{cycle, levels}` per edge the CPU has everything the PIT's first two
stages need, in software:

- **idle level** and **which wires ever move** → clock vs data vs framing vs
  "ambiguous" by edge statistics;
- **bit period and phase** from consecutive deltas on a periodic wire;
- **frame boundaries** from CS/framing wires or from a gap histogram;
- **decode** once a candidate period exists (`levels` sampled at
  `cycle0 + k·T`), including 8N1, SPI modes, I²C START/STOP;
- **CRC recovery** from decoded frames — the same linear-algebra step the PIT
  does, done on a host where memory is free;
- **break it**: inject a modified bus and compare, exactly the reference's
  round-trip idea, without needing a second die.

**Implemented host prototype (2026-12-17):** `tools/capture_infer.py`
implements stages 1-4 above (idle/active pins, bit period, UART and SPI
parameter search, NRZI/USB-stuffing/Manchester line codes) over dumped
capture JSON, validating every hypothesis by re-encoding the captured edges.
It emits a JSON model, ISA configuration hints and a scalar VCD for sigrok,
and has a synthetic `--selftest` with negative controls. Three
`test_capture.py` tests exercise real captures (UART infer + `uart_rx` run,
SPI mode 0, USB-NRZI), and sigrok/Linecraft independently cross-check the
results. The chip itself still does not infer; see
`docs/PROTOCOL_INFERENCE.md`.

## 7. Verification plan

Implemented in `verif/top/test_capture.py`: **10/10 PASS** on Icarus and
Verilator, plus `tools/capture_mutants.sh` **5/5 killed**.

| Test | What it proves |
|---|---|
| `test_capture_records_edges` | arm, drive eight known edges, dump: timestamps and the vpin level match the driven spacing |
| `test_capture_stops_when_full` | 80 edges: `count` saturates at 64, `full` and `overrun` set |
| `test_capture_is_passive` | with capture armed on engine 2, engine 0's UART frame is bit-identical |
| `test_capture_blocks_engine2_start` | `ENG_CTRL` start is refused while armed |
| **`test_capture_decodes_uart_frame`** | arm, drive one 8N1 frame, dump, and decode the byte **from the log alone** |
| **`test_capture_infer_uart_and_run_engine`** | infer BP + byte from the dump, then load `uart_rx` with the inferred BP and receive the same frame on engine 0 |
| **`test_capture_infer_spi_mode0`** | infer clock/data roles, CPOL/CPHA, bit period and byte 0x9B from an external SPI capture |
| **`test_capture_infer_usb_nrzi`** | infer USB-NRZI line code, bit period, stuffed symbol and destuffed byte 0x7E bits from the capture |
| **`test_capture_infer_uart_variants_and_multi`** | two 8N1 frames in one snapshot, 8E1 parity frame, and multi-capture consensus resolving a single-snapshot baud alias; raw 64-word + status metadata |
| **`test_capture_infer_spi_modes_and_bytes`** | SPI modes 0..3, two bytes per snapshot, clock/data roles, CPOL/CPHA, period |

The UART decode/infer tests are the acceptance criterion; the later tests
extend the same evidence to synchronous and line-coded protocols and multiple
snapshots. Everything else is plumbing.

## 8. Cost

| Item | Size |
|---|---|
| record storage | **delivered:** one engine's existing 64 × 32 SRAM, 64 records, zero storage flops (§11); the 16 × 32 = 512-flop FIFO was the earlier plan |
| capture control (delivered) | 16-bit counter + two 7-bit pointers + 32-bit read shadow + flags: **~78 flops**, latest synthesis **+5,428.5 µm²** core vs CAPTURE=0 (101,996.7 → 107,425.2; sequential +3,184.3; before the CRC/area audit it measured +4,638.4 on 109,692.7 → 114,331.1) |
| cycle counter | 16 flops (included above) |
| edge OR + pointers + status | ~20 flops (included above) |
| register decode | global `0x0F` arms plus engine-2 `+0x0E` read |
| engines / ISA / golden model | ISA and `tools/golden.py` unchanged; engine 2 is halted while capturing |

Against the final routed placed logic + macro area of 705,284 µm² (58.38 % of
core in `sram_g38`) this is small; the real cost is that **any RTL change
invalidates the harden** (4–6 h of DRT plus signoff), so RTL changes were
batched: CRC-32/reflect, stuff-threshold register and capture are all
included in `sram_g38` (`docs/SRAM_VARIANT.md`).

## 9. Risks and limits, stated up front

1. **Bounded, not live.** 16 edges in the flop plan, 64 with the SRAM-reuse
   variant (§11); a continuous bus overruns in microseconds. A rolling buffer (wraparound)
   with a trigger and pre/post split is the phase-2 answer.
2. **Three vpins short.** vpins 16–18 are not captured; if those matter, the
   record needs 19 level bits and a 35-bit record (see §11 pin accounting).
3. **No register-map break in the delivered form.** Global `0x0E` stays
   `BRIDGE_EN` readback; capture data is engine-2 `+0x0E` read.
4. **No trigger in phase 1.** Arming is by host command only; "capture around
   an event" needs the phase-2 trigger.
5. **Not inference.** The chip records; the CPU concludes. A claim of "sniffs
   like the PIT" would be false — the honest claim is "captures, and the host
   decodes", which is a different and defensible architecture.
6. **Harden cost** as above.

## 10. Status

| Phase | State |
|---|---|
| 1 — capture mode + host readout + tests | **done** (`pe_engine` `CAPTURE=1`, `pe_top` global `0x0F` / engine-2 `+0x0E`, `test_capture.py` 10/10 both sims, `capture_mutants.sh` 5/5 killed, host inference `tools/capture_infer.py` with `--selftest`) |
| 2 — capture as crossbar source 4 (stream to the CPU port / UART) | planned |
| 3 — trigger, rolling buffer, pre/post split | planned |
| Host-side analysis (classify / decode / CRC) | planned, software only |

## 11. Implemented: reuse an engine's program SRAM (2026-12-15)

The 512-flop FIFO in §8 is not necessary. Every engine in the SRAM variant
already has a **64 × 32 two-port macro** (`src/pe_sram_64x32.v`:
`RM_IHPSG13_2P_64x32_c2`; port A fetch, port B host load / chain prefetch).
A capture record from §2 is exactly one 32-bit word
(`{cycle[15:0], vpin_sync[15:0]}`), so **one engine's store is a 64-entry
capture buffer** — 4× the planned depth, with no new memory and no 512 flops.

### How it uses the two ports

| Phase | Port A | Port B |
|---|---|---|
| capture armed | idle (engine halted, no fetch) | capture writes: `addr = cap_wptr`, `din = {cap_now, vpin_sync[15:0]}` |
| capture stopped / host dump | read `cap_rptr` into a 32-bit shadow | idle |
| normal program load/run | fetch (`S_FETCH`) | host load / chain prefetch |

The engine must be **halted** while armed: port A is the instruction fetch and
port B is the chain-prefetch/host-load port, so capture and execution are
mutually exclusive. This is acceptable for the intended host-mediated mode
(arm → capture N edges → stop → dump → host decodes); the other two engines
keep running. It is **not** live capture during execution, and should not be
described as such. Choose one engine (e.g. `u_e2`) as the capture store; add a
`CAPTURE` parameter to `pe_engine` so engines 0/1 prune the logic.

### Register map, without breaking existing addresses

| Address | Use |
|---|---|
| global `0x0F` write | **CAP_CTRL**: `[0]` arm, `[1]` clear, `[2]` stop |
| global `0x0F` read | **CAP_STATUS**: `[6:0]` count, `[7]` full, `[8]` overrun, `[9]` armed |
| engine-2 `+0x0E` read | **CAP_DATA**: returns the record at the capture read pointer and increments it; engine-2 `+0x0E` *write* stays `PROG_DATA` |

Engine `+0x0E` has **no read decode today** (`pe_top.v` read cases cover
`+0xD`, `+0xA..+0xC`, `+0xF`), so this adds no compatibility break. Global
`0x0E` stays `BRIDGE_EN` readback. `CAP_DATA` must be a **prefetched shadow**
register: the macro has one-cycle read latency and `spi_slave.v` captures
`rdata` one clock after the command byte (`src/spi_slave.v` response timing). The shadow
reloads from `cap_rptr` every cycle while not armed, so back-to-back host
transactions (≥ 5 SPI bytes apart) always see a valid word. No ISA opcode and
no `tools/golden.py` change: capture is a halt-the-engine mode, not an
instruction.

### Timestamp

Capture has its **own** free-running 16-bit counter (16 flops): the engine's
former `now`/`ts` timer registers were dead and have been removed in the
area/speed audit. Wrap at 65,536 cycles (1.09 ms at 60 MHz); the host takes
deltas.

### Cost and tile fit

| Item | Flops |
|---|---|
| cycle counter | 16 |
| write/read pointers, count, status | ~20 |
| 32-bit prefetched read shadow | 32 |
| edge OR / arm-stop / overrun | ~10 |
| **total** | **~78**, vs **512** for the register FIFO |

No new macro (saves a second 64×32 SRAM or a 512-flop standard-cell array),
and only one extra 32-bit host read mux plus the capture wires from
`vpin_sync[15:0]`/edge strobes into the chosen engine. The g12→g15 evidence
shows the larger netlist pushed cell-area M2/M3 density to the limit while
GRT 0.0 fixed the macro-guide class; reusing an already placed macro is lower
routing risk than adding flops or a second RAM. It did invalidate the harden,
so it was batched with the remaining RTL items (CRC-32, stuff_thr) and signed
off in `sram_g38` (2026-12-16).

### Limits (state them in the test plan)

1. The chosen engine cannot execute a program while capturing; its store is
   overwritten and must be reloaded afterwards.
2. 64 records, 16 vpins (`vpin_sync[15:0]`; vpins 16–18 not captured), 16-bit
   timestamp wrap.
3. Stop-on-full/overrun; no trigger or pre/post split (still phase 3).
4. The engine must be halted before arming; the delivered RTL refuses
   `ENG_CTRL[0]` while `CAP_STATUS.armed` is set.
5. The five tests in §7 apply; capture window ~32 µs at 1 MHz edge spacing /
   ~0.28–0.56 ms at 115 200 baud.

### Host-in-the-loop cycle — bounded snapshot, not continuous streaming

You can observe engine 0/1 outputs through the watched set: any vpins among
0–15, including the three output-only vpins 13–15 (`uo_out[2..4]`) when those
engines map `DATA`/`CLK`/`AUX` onto them. A host loop can therefore:

1. arm engine-2 capture (engine 2 halted, engines 0/1 running),
2. capture up to 64 edges,
3. stop and dump 64 × 32-bit words via engine-2 `+0x0E` read
   (~341 µs at 5.3 µs/transaction),
4. analyse on the host, then reprogram/reconfigure engines 0/1 and repeat.

Two hard limits make this a **batch loop, not continuous capture**:

- **Edges during dump/clear are lost.** The buffer fills in ~32 µs at 1 MHz
  edge spacing but dumping it takes ~341 µs, so most bus activity happens
  while the host is reading; overrun is sticky and must be checked. This is a
  snapshot/timing-diagnosis tool, not a live logic analyser.
- **Reprogramming engines 0/1 requires halting them.** Their program store is
  the same single 64×32 macro used for fetch (port A) and host load
  (port B, shared with chain prefetch). Loading while running would race the
  fetch and corrupt execution; there is no shadow program bank. Each program
  reload is stop → up to 64 words × 5.3 µs (~341 µs) → restart, plus the
  configuration writes.

For a genuinely continuous host-in-the-loop system, keep a general program
running on engines 0/1 and vary it through **config registers** (a few SPI
transactions) or bytes through the **FIFO/bridge** rather than reloading the
program store. Capture remains the bounded edge-timing snapshot next to that
data path; the two uses are complementary. The full split (code / mode / data /
observation) with examples is in `docs/DATA_PATH.md` §10.

### Implementation result

| Check | Evidence |
|---|---|
| RTL | `pe_engine` `CAPTURE` parameter; engine-2 store port B writes the capture buffer, port A feeds `cap_shadow`; `pe_top` global `0x0F` control/status and engine-2 `+0x0E` read; start guard |
| Functional tests | `verif/top/test_capture.py` **10/10 PASS** on Icarus and Verilator: edge/time records, full+overrun at 64, passive UART, start guard, UART decode from the log alone, plus host inference of UART (8N1/8E1/multi-frame and inferred-BP `uart_rx` reception), SPI modes 0..3, USB-NRZI, multi-capture consensus, and raw 64-word/status metadata |
| Formal | `verif/formal/capture.sby` proves buffer count `<=64`, `full ⇔ count==64`, overrun implies full, armed implies engine not running (including same-cycle arm+start), and empty read zero by k-induction. The proof drove the same-cycle arm+start start-gate fix in `pe_engine.v` |
| Mutation | `tools/capture_mutants.sh` **5/5 killed**: write disabled, full stuck low, read pointer stuck, timestamp frozen, start guard removed |
| Regression | current full suites: engine **47/47** both sims, chip top **58/58** both sims (at the implementation date those snapshots read 36/36 and 30/30; later SPI-mode/bridge/UVM/pair/flag/inference tests were added) |
| Lint | `tools/verify/run_lint.sh` (Verilator gate): no errors and no LATCH / MULTIDRIVEN / UNOPTFLAT / CASEINCOMPLETE / WIDTH* classes |
| Area | latest: CAPTURE=0 core 101,996.7 µm² (seq 37,623.4) → CAPTURE=1 core 107,425.2 µm² (seq 40,807.7): **+5,428.5 µm²**, ~78 control flops, no new memory. The 2026-12-15 CRC/area audit cut 7,696.0 µm² from the CAPTURE=0 core (CAPTURE=1 −6,905.9) |
| g12→g18 (dated intermediate log, 2026-12-15) | final `sram_g12` did not close (run-0 floor 842, post-antenna rerun 1,638, run-2 killed `EXIT=137`). Later g13/g14/g15 include this RTL and show the macro-guide class fixed by GRT 0.0 but cell-area M2/M3 density as the new bottleneck; g16 (halo 10) reached 103,466/81,422/74,645 then was stopped at the start of iteration 3 (`EXIT=137`), so it is not a floor and predates the 2026-12-15 audit. g17 (audit RTL, halo 5/10) still overflowed GRT (1,149 / 106 crossing nets) and DRT stopped at pin access; g18 (halo 10/10, audit RTL) again warned GRT-0115 (usage 1,235,883) and was stopped at DRT 0th iteration 60 % (45,670 violations) |
| Final harden | **`sram_g38` signed off 2026-12-16**: main DRT 0 at pass 16, 4 antenna repair iterations to 0 violating nets/pins, TritonRoute DRC 0, KLayout DRC/XOR 0, Netgen LVS clear, setup WNS +2.7034 ns (slow), hold WNS +0.0378 ns (fast), 0 max-slew/max-cap violations; placed logic + macro area 705,284 µm² = 58.38 % (`docs/SRAM_VARIANT.md`, `docs/DRT_CONVERGENCE.md` §18.28) |

### Pin accounting — capture consumes no pins

The 16-bit `levels` field is not an allocation of 16 physical pins; it is the
first 16 entries of the 19-vpin engine space. The 24 digital pins break down as:

| Physical pins | Direction | vpins | Count |
|---|---|---|---|
| `ui_in[2:0]` | host SPI (CS/SCLK/MOSI) | — | 3 |
| `ui_in[7:3]` | input-only | 0–4 | 5 |
| `uio[7:0]` | bidirectional | 5–12 | 8 |
| `uo_out[0:1]` | host MISO/IRQ | — | 2 |
| `uo_out[7:2]` | output-only | 13–18 | 6 |
| **total digital pins** | | | **24** |

So:

- **Input-capable digital pins on the chip: 16** (8 `ui_in` + 8 `uio`).
- **Engine-facing input-capable vpins: 13** (`ui_in[7:3]` + `uio[7:0]`;
  the other 3 `ui_in` pins are the host SPI).
- **Engine-facing output-only vpins: 6** (`uo_out[7:2]`).
- **Total engine vpins: 19** (`vpins 0–18`).

Capture watches `vpin_sync[15:0]` = **vpins 0–15**, which is:

```text
vpins 0..12  = all 13 input-capable engine vpins
vpins 13..15 = 3 of the 6 output-only vpins
```

Therefore:

| Question | Answer |
|---|---|
| Pins consumed by capture | **0** — it is a passive tap |
| Pins left for engines 0 and 1 | **all 19 vpins**, subject to the existing one-driver rule |
| Pins whose activity is visible in the log | **16**: every input-capable engine pin + 3 output-only pins |
| Pins not visible | **3**: vpins 16–18 (`uo_out[5..7]`, output-only) |

“16 of them is captured” is therefore a **record-format** boundary, not a pin
budget: one 32-bit SRAM word is `{timestamp[15:0], levels[15:0]}`, and
`19 levels + 16-bit timestamp = 35 bits` does not fit. The alternatives are a
13-bit timestamp with 19 levels (wrap every 8,192 cycles, ~136 µs at 60 MHz)
or two words per record (halving depth to 32). Phase 1 keeps 16/16.



## 12. `sram_g40` update: 256×32 program stores and 256-record capture (2026-12-18)

The `sram_g40` revision replaces each engine's `RM_IHPSG13_2P_64x32_c2`
program store with the IHP two-port `RM_IHPSG13_2P_256x32_c2_bm_bist`
(`src/pe_sram_256x32.v`).  Every engine now has a **256-word** program store
(full 8-bit PC/address path, no 6-bit truncation), so all branches and
sequential fetches cover the full 0..255 range.  The BIST pins are tied low
and the per-bit write masks `A_BM`/`B_BM` are tied high; BIST is not used.

Engine 2's `CAPTURE=1` mode reuses the same 256×32 store as a **256-record**
edge-capture ring (stop-on-full, no wrap/trigger yet):

| Register | Layout in `sram_g40` |
|---|---|
| global `0x0F` read `CAP_STATUS` | `[6:0]` count[6:0], `[7]` full (at 256), `[8]` overrun (257th edge attempted), `[9]` armed, `[11:10]` count[8:7] (9-bit count 0..256), `[31:12]` 0 |
| global `0x0F` write `CAP_CTRL` | `[0]` arm, `[1]` clear, `[2]` stop (unchanged) |
| engine-2 `+0x0E` read `CAP_DATA` | next 32-bit record `{cycle[15:0], vpin_sync[15:0]}`, pointer advances (unchanged) |

The legacy low bits stay compatible for counts ≤127; hosts decoding the
9-bit count combine `(st & 0x7F) | (((st >> 10) & 0x3) << 7)`.  Two new
cocotb checks cover the wider store: a 72-word program whose far instruction
at address 70 drives a pin (`test_engine.py::test_wide_program_256_words`),
and a 270-edge capture that saturates at 256 records with 81 records read
back (> old 64 bound) (`test_capture.py::test_capture_stops_when_full`).
The capture formal harness now proves `count <= 256`, `full ⇔ count==256`,
overrun→full, armed→not-running and empty-read-zero by k-induction.
