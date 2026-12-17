# Gate-Level Simulation — sram_g39 (functional, zero-delay)

## Scope and result

Zero-delay **functional** gate-level simulation of the signed-off 3-engine
SRAM netlist from the `sram_vC` hardening run:

| Item | Value |
|---|---|
| Netlist | `/home/twj/asic/protoemu_g39/runs/sram_vC/final/nl/tt_um_protoemu.nl.v` |
| Netlist size | 6,496,904 bytes |
| Netlist SHA-256 | `5356e2dc26a90576793c153d54fe028e61cf2f319b4d5049d5b3d8f24fc7df6a` |
| Top suite | 58 cocotb tests in 6 modules (`test_top` 12, `test_translate` 14, `test_cpu_port` 4, `test_match` 1, `test_capture` 10, `test_protocol_bridge` 17) |
| Result | **PASS 58 / FAIL 0 / SKIP 0** |
| Simulated time | 10,481,280 ns total test time |
| Wall time | 1,164.68 s (19 min 25 s) reported by the cocotb summary for the full `make -B GATES=yes SIM=icarus` test run; log was written at 2026-12-17 10:18:40 UTC |
| Log | `/home/twj/gls_g39_full.log` (40,135 bytes) |
| Results XML | `/home/twj/gls_g39_results_saved.xml` (copy of `verif/top/results.xml`, 39,322 bytes) |

Final cocotb line:

```text
TESTS=58 PASS=58 FAIL=0 SKIP=0                                        10481280.00        1164.68       8999.27
```

XML parse of `verif/top/results.xml` confirms **58 testcases, 0 failures,
0 errors, 0 skipped** across the six modules above.  The shared-repo
`verif/top/gate_level_netlist.v` hash matches the final netlist hash
`5356e2dc26a90576793c153d54fe028e61cf2f319b4d5049d5b3d8f24fc7df6a`.

**What this proves:** the hardened `sram_g39` gate netlist (including the
top-right macro e2 floorplan and the post-route hold ECO cell
`eco_hold_fix4644`) implements the tested protocol/bridge/top behavior under
zero-delay PDK functional cell models and SRAM behavioral models.
**What it does not prove:** timing.  Routed-SPEF post-PnR STA on all three
corners is the timing proof (`docs/G39_HARDEN_SIGNOFF.md`); post-layout SDF
simulation is not part of this signoff.

## Commands

```bash
# from the C: / WSL shared tree:
cd /mnt/d/asic_workspace/protocol_emulator_janestreet/ttihp-verilog-template
bash run_gl_test.sh \
  /home/twj/asic/protoemu_g39/runs/sram_vC/final/nl/tt_um_protoemu.nl.v
```

`run_gl_test.sh` records the netlist SHA-256, copies the explicit netlist to
`verif/top/gate_level_netlist.v`, and runs `make -B GATES=yes SIM=icarus` in
`verif/top` (with `-DGL_TEST -DFUNCTIONAL -DSYNTHESIS`, PDK IO/stdcell
functional models, and the SRAM behavioral core `RM_IHPSG13_2P_core_behavioral_ideal.v`
plus `RM_IHPSG13_2P_64x32_c2.v`).  No testbench or golden-model assertions were
weakened or changed for this run.

## Local build note for this run

The shared Windows worktree's `build/` directory is gitignored and did not
contain the generated `*.bin/*.cfg.json` program blobs at the first GLS
attempt, so the first attempt aborted with `FileNotFoundError` on
`build/madeup_sync5.bin` and was discarded (log saved as
`/home/twj/gls_g39_aborted_missing_build.log`, not counted as a result).
All 42 `programs/*.asm` files were then assembled with the repository's own
`tools/asm.py` into `build/` (no test or golden changes), and the full 58-test
suite was rerun from scratch against the checksum-identified final netlist;
the rerun result is the PASS 58 / FAIL 0 record above.

## Baseline note

This GLS result belongs to the signed-off `sram_g39` / `sram_vC` netlist.
The prior `sram_g38` record (49/49 tests) remains in `docs/GLS_G38.md`; the
new design revision includes USB low-speed pair mode and sticky overflow
status changes and required its own hardening, ECO, and GLS evidence.
