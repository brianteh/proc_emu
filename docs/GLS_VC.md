# Gate-Level Simulation — `sram_vC` (functional, zero-delay)

## Scope and result

Zero-delay **functional gate-level simulation** of the completed `sram_vC`
harden netlist from the g39 flow working copy:

| Item | Value |
|---|---|
| Harden workspace | `/home/twj/asic/protoemu_g39` (`runs/sram_vC` completed 2026-12-17 17:50) |
| Netlist | `/home/twj/asic/protoemu_g39/runs/sram_vC/final/nl/tt_um_protoemu.nl.v` |
| Netlist size | 6,496,904 bytes |
| Netlist SHA-256 | `5356e2dc26a90576793c153d54fe028e61cf2f319b4d5049d5b3d8f24fc7df6a` |
| Top suite | **58 cocotb tests** in 6 modules (`test_top` 12, `test_translate` 14, `test_cpu_port` 4, `test_match` 1, `test_capture` 10, `test_protocol_bridge` 17) |
| Result | **PASS 58 / FAIL 0 / SKIP 0** |
| Simulated test time | 10,481,280 ns total |
| Wall time | **1,320 s** (22 min 0 s) for the complete `make -B GATES=yes SIM=icarus` run |
| Log | `/home/twj/gls_vC_full.log` (SHA-256 `db62403648f3ceb8709adc839c27d8be4a5d076af185e287bd28d8e2e079fa76`) |
| Results XML | `/home/twj/gls_vC_results_saved.xml` (SHA-256 `9cb72579c9e5da226eb021c42832ea39642d2bb8ca7e848773ec00ef3120db94`; copy of `verif/top/results.xml`) |
| Netlist hash record | `/home/twj/gls_vC_netlist.sha256` |

The final cocotb summary line is:

```text
** TESTS=58 PASS=58 FAIL=0 SKIP=0   10481280.00   1311.33   7992.88 **
```

An XML parse of `gls_vC_results_saved.xml` confirms **58 test cases, 0
failures, 0 errors, 0 skipped**, with the module counts above. The log has
0 `failed` matches, and the run ended with `GL_TEST_DONE` and exit code 0.

**What this proves:** the hardened `sram_vC` gate netlist (SHA-256
`5356e2dc...4fc7df6a`) implements all 58 tested top-level behaviors under
zero-delay IHP functional cell models and behavioral SRAM macro models. This
includes the newer RTL features covered by the current suite: sticky
overflow/clear flags, USB-LS pair mode, and host-side capture inference, in
addition to the host registers, engines, bridges, CPU port, and capture tests.

**What it does not prove:** timing. Routed-SPEF STA on the three corners remains
the timing proof (metrics in `runs/sram_vC/final/metrics.json`: setup WNS
+5.1474 / +8.0918 / +9.8377 ns slow/typ/fast; hold WNS +0.1718 / +0.1002 /
+0.0370 ns slow/typ/fast; 0 setup/hold/slew/cap violations), independently
reproduced in `docs/STA_VC.md`. A full-SDF diagnostic smoke on this same
netlist is reported in `docs/SDF_VC.md`; it passes at all three corners with
the known SRAM/`dfrbpq_1` annotation gaps and reset-window timing warnings,
and is not a timing signoff.

## Command

From the main WSL working copy (`~/asic/protoemu`), using the current 58-test
top suite (the g39 flow copy contains an older 53-test snapshot):

```bash
cd ~/asic/protoemu
bash run_gl_test.sh \
  /home/twj/asic/protoemu_g39/runs/sram_vC/final/nl/tt_um_protoemu.nl.v \
  > /home/twj/gls_vC_full.log 2>&1
cp verif/top/results.xml /home/twj/gls_vC_results_saved.xml
```

`run_gl_test.sh` copies the netlist into `verif/top/gate_level_netlist.v`,
records `verif/top/gate_level_netlist.sha256`, and runs:

```bash
make -B GATES=yes SIM=icarus
```

The gate build uses `-DGL_TEST -DFUNCTIONAL -DSYNTHESIS` with the IHP PDK
functional IO/std-cell models and the SRAM behavioral core/wrapper. `tb_top.v`
guards its RTL-only debug probes with `` `ifndef GL_TEST `` and disables
cell-level FST dumping under gate-level simulation.

## Relationship to the earlier `sram_g38` GLS

`sram_g38` remains the prior signed-off reference with its recorded 49-test
zero-delay GLS (`docs/GLS_G38.md`). `sram_vC` is the newer g39 harden built
from the post-`sram_g38` RTL increment and verified here against the current
58-test suite. The two results are not the same test suite count: 49 tests
for the older `sram_g38` record versus 58 for the current tree run on
`sram_vC`.
