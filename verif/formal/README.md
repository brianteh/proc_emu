# Formal verification — SymbiYosys

Run all proofs from WSL/Linux:

```bash
bash tools/verify/run_formal.sh
```

Each harness is a `.sby` k-induction proof (`smtbmc z3`, `mode prove`).  All
inputs are symbolic; a synchronous reset is assumed low at time 0 so the base
case starts from defined reset state.

| Config | Harness | DUT source | Properties proved |
|---|---|---|---|
| `capture.sby` | `capture_formal.v` | `pe_engine #(CAPTURE=1)` + behavioural SRAM | `cap_count <= 64`; `cap_full <=> count == 64`; overrun implies full; armed blocks engine run (including same-cycle arm/start); empty ring reads zero |
| `fifo.sby` | `fifo_formal.v` | `pe_engine` (`FIFO_DEPTH=8`) | TX/RX count bounds `<= 8`; full flag equivalence; pointer distance equals count for 0..7 and pointers wrap cleanly at full; F65 aliasing class excluded |
| `config_crc.sby` | `config_crc_formal.v` | `pe_engine` | `CRC_CTRL` width clamps to `<= 32` (0 maps to 1 on write); CRC mask contiguous for widths 0..32; masked polynomial/base/feedback terms stay in-width; `fb1 = fb0 ^ poly`; stuff threshold in 1..15 |
| `bridge.sby` | `bridge_formal.v` | `pe_top` + `formal_engine_stub.v` | Pairwise destination exclusivity (no two popped sources share a destination in a cycle); source pop only when enabled/valid/non-empty; pop maps to its routed destination; engine-destination push never coincides with full FIFO or direct host write; host RX push only when room; two engines driving one output vpin (or any drive on input-only vpin) forces `pin_conflict_next` |

The engine harnesses observe internal signals through `dbg_*` outputs that are
compiled only with `-DFORMAL`; normal synthesis/simulation sees the original
module interface.  The bridge proof replaces the three engines with
`formal_engine_stub.v`, whose outputs are free symbolic values each cycle, so
every bridge-visible occupancy/route/drive combination is covered.

## Formal-found RTL corrections

The proofs drove two small RTL fixes (kept in `src/pe_engine.v`, covered by
the full cocotb regression and the formal proofs):

1. **Capture arm + engine start same cycle** — `ENG_CTRL.start` now also checks
   `!(cap_arm && !running)`, so an arm accepted in the same cycle cannot leave
   the engine both armed and running.
2. **FIFO clear concurrency** — `ENG_CTRL[2]` (`fifo_clear`) is applied at the
   single FIFO pointer/count update site and overrides same-cycle host/bridge/
   engine pushes and pops; previously pointer and count assignments could
   disagree (F65 error class).

Proof logs are written by the runner to `build/logs/formal/<name>.log` in the
WSL working copy.
