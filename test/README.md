# Project verification lives in `verif/`

The old Tiny Tapeout template smoke bench (`tb.v` / `test.py` / `Makefile`)
was for the fixed-function template UART example and no longer describes this
design. It has been removed so judges do not land on a stale smoke test.

Start with:

- [`verif/README.md`](../verif/README.md) — map of all verification layers,
  suites, commands and current counts;
- [`tools/verify/run_all.sh`](../tools/verify/run_all.sh) — one-command
  regression entry point (lint, cocotb on Icarus + Verilator, Rust UVM-like
  layer, SymbiYosys formal proofs, mutation suites, optional synthesis);
- [`docs/VERIFICATION.md`](../docs/VERIFICATION.md) — verification architecture
  and rationale;
- [`docs/INDEX.md`](../docs/INDEX.md) — full documentation map.

Python dependencies for CI/local tests are in
[`verif/requirements.txt`](../verif/requirements.txt).
