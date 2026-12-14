# Edge capture: capturing an undescribed bus, analysed on the host

> 2026-12-13. Implementation plan, **not built**. The goal is the one capability
> this design lacks: watch a bus nobody described, record its edges on chip, and
> let the host CPU classify / decode / break it. It deliberately does **not**
> try to infer on chip — the reference project's PIT does that in fixed-function
> hardware and still needs a second die to close the loop; here the log goes to
> the CPU the chip is already paired with.
>
> Related: `docs/PRIMITIVES.md` (item 4 — why this is the highest-value
> addition), `docs/DATA_PATH.md` (FIFOs and the crossbar), `docs/HOST_INTERFACE.md`
> (the register bus).

## 1. What it does, and what it does not

**Does:** on every edge of the watched pins, store `{cycle stamp, pin levels}`
in a small on-chip buffer; the host arms it, dumps it, and analyses the log.

**Does not:** classify wires, measure a period, decode a frame or recover a CRC.
Those are host-side jobs over the log. No engine is consumed, and no ISA opcode
changes.

Why this shape: a 1 MHz bus produces an edge every ~30 cycles; the CPU port
drains a byte every 152 cycles and the host bus one 32-bit word every ~320.
Live capture is therefore impossible at speed, so the buffer is **bounded** —
arm, capture N edges, stop, dump. That is also what the reference does
(`docs/SPEC_V4_EDGE_CAPTURE.md` there is a 46-flop capture path plus a store
budget).

## 2. What is captured

| | |
|---|---|
| Watched pins | `vpin_sync[15:0]` — vpins 0–15: the 5 input-only, the 8 bidirectional, and `uo_out[2..4]` |
| Not captured | vpins 16–18 (`uo_out[5..7]`, output-only) — stated as a limitation, not an oversight |
| Record | `{cycle[15:0], levels[15:0]}` = 32 bits |
| Stamp | free-running 16-bit cycle counter, **absolute**, wrap at 65 536 cycles (1.09 ms at 60 MHz); the host takes deltas, mirroring how the ISA's own timestamps work |
| Edge strobe | `|(vpin_rise[15:0] | vpin_fall[15:0])` — the synchroniser already produces both |
| Depth | 16 records (phase 1); configurable later |
| Stop | on full. `full` and `overrun` are sticky; an overrun means *edges happened and were not recorded*, which the host must know rather than infer |

16 records at 1 MHz is **480 µs** of bus, and 16 at 115 200 baud is 1.39 ms —
enough for one to a few frames, which is the intended use.

## 3. The block

```
        vpin_sync[15:0] ──┬──────────────► levels
                          │
        rise|fall[15:0] ──┴─► any_edge ──► [ capture FIFO 16 x 32 ]
                                              │ write: {cycle, levels}
                                              │ read : pop → 32-bit word
                                              ▼
                                    host register 0x0E (read)
```

New module `src/pe_cap.v`, no dependence on `pe_engine`:

| Port | Meaning |
|---|---|
| `clk`, `rst_n` | same clock as everything else |
| `levels[15:0]` | `vpin_sync[15:0]` |
| `any_edge` | `|(vpin_rise[15:0] | vpin_fall[15:0])` |
| `arm`, `clear`, `stop` | one-cycle strobes from register 0x0F |
| `rd` | read/pop strobe from a host read of 0x0E |
| `rdata[31:0]` | the popped record |
| `count[4:0]`, `full`, `overrun` | status |
| `cycle[15:0]` | free-running counter (kept in this block) |

Write is synchronous, read is the registered head with the pointer advancing on
`rd` — the same discipline as the engine FIFOs, so a reader either sees a whole
record or none.

## 4. Register map change

Only one global address is free (`0x0F`), so the plan uses it twice — write =
control, read = status — and takes `0x0E` away from its current *read*:

| Address | Now | After |
|---|---|---|
| `0x0E` | read: `BRIDGE_EN` readback (a duplicate of `0x07`) | **read: CAP_DATA** — pops one 32-bit record |
| `0x0F` | unused | write: **CAP_CTRL**, read: **CAP_STATUS** |

`CAP_CTRL` (write): `[0]` arm (start capturing), `[1]` clear (empty the buffer
and clear `full`/`overrun`), `[2]` stop (freeze).
`CAP_STATUS` (read): `[4:0]` count, `[5]` full, `[6]` overrun, `[7]` armed.

Removing the `0x0E` readback is a small compatibility break and must be said in
`docs/HOST_INTERFACE.md`: any host reading `0x0E` should read `0x07`.

## 5. Readout paths

**Phase 1 — host bus (this plan).** One `0x0E` read per record: 5-byte
transaction ≈ 5.3 µs, so **16 records ≈ 85 µs** to dump. The CPU then has
`{cycle, levels}` for 16 edges.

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

## 7. Verification plan

| Test (planned `verif/top/test_capture.py`, **not in the tree**) | What it proves |
|---|---|
| `test_capture_records_edges` | arm, drive a known square wave at a known period, dump: the deltas equal the driven spacing and the level bit for that vpin toggles |
| `test_capture_stops_when_full` | drive more edges than entries: `full` sets, `count` saturates, `overrun` behaviour is what the register says |
| `test_capture_is_passive` | with capture armed, a running engine's pins behave identically — capture must not disturb the design |
| **`test_capture_decodes_a_uart_frame`** | the strong one: arm, drive one 8N1 frame, dump, and decode the byte **from the log alone** (no access to the wire). If the log is sufficient to recover the byte, the capability is real; if not, the record format is wrong |

The last test is the acceptance criterion. Everything else is plumbing.

## 8. Cost

| Item | Size |
|---|---|
| record storage | 16 × 32 = 512 flops (registers; a 16-deep RAM is also possible) |
| cycle counter | 16 flops |
| edge OR + pointers + status | ~30 flops |
| register decode | two address arms |
| engines / ISA / golden model | **unchanged** — no opcode, so `tools/golden.py` is untouched |

Against ~604 kµm² of logic at ~50 % utilisation this is small; the real cost is
that **any RTL change invalidates the harden** (4–6 h of DRT plus DRC/LVS), so
this should be batched with the other RTL items in `docs/PRIMITIVES.md`
(CRC-32 + reflect, symbol table, stuffing-threshold register).

## 9. Risks and limits, stated up front

1. **Bounded, not live.** 16 edges; a continuous bus overruns in microseconds.
   A rolling ring with a trigger and pre/post split is the phase-2 answer.
2. **Two vpins short.** vpins 16–18 are not captured; if those matter, the
   record needs 19 level bits and a 35-bit record.
3. **Register-map break** at `0x0E` (documented, one reader affected).
4. **No trigger in phase 1.** Arming is by host command only; "capture around
   an event" needs the phase-2 trigger.
5. **Not inference.** The chip records; the CPU concludes. A claim of "sniffs
   like the PIT" would be false — the honest claim is "captures, and the host
   decodes", which is a different and defensible architecture.
6. **Harden cost** as above.

## 10. Status

| Phase | State |
|---|---|
| 1 — capture block + host readout + 4 tests | **planned, not built** |
| 2 — capture as crossbar source 4 (stream to the CPU port / UART) | planned |
| 3 — trigger, rolling ring, pre/post split | planned |
| Host-side analysis (classify / decode / CRC) | planned, software only |
