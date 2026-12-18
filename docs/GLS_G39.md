# Gate-Level Simulation — sram_g39 (functional, zero-delay, final Metal4 `sram_vD`)

## Scope and result

Zero-delay **functional** gate-level simulation of the signed-off 3-engine
SRAM netlist from the final **Metal4** `sram_vD` hardening run (which
supersedes the earlier TopMetal1 `sram_vC` run):

| Item | Value |
|---|---|
| Netlist | `/home/twj/asic/protoemu_g39/runs/sram_vD/final/nl/tt_um_protoemu.nl.v` |
| Netlist size | 6,438,041 bytes |
| Netlist SHA-256 | `feac97189ec959bf68722594107185543d9444f76e61a1f15880bddcf471a295` |
| Top suite | 58 cocotb tests in 6 modules (`test_top` 12, `test_translate` 14, `test_cpu_port` 4, `test_match` 1, `test_capture` 10, `test_protocol_bridge` 17) |
| Result | **PASS 58 / FAIL 0 / SKIP 0** |
| Simulated time | 10,481,280 ns total test time |
| Wall time | 1,071.11 s (17 min 51 s) reported by the cocotb summary for the full `make -B GATES=yes SIM=icarus` test run; log written 2026-12-17 22:42 UTC |
| Log | `/home/twj/tmp/sram_vD_gls.log` (40,055 bytes) |
| Results XML | `verif/top/results.xml` (39,346 bytes) |

Final cocotb line:

```text
TESTS=58 PASS=58 FAIL=0 SKIP=0                                        10481280.00        1071.11       9785.39
```

XML parse of `verif/top/results.xml` confirms **58 testcases, 0 failures,
0 errors, 0 skipped** across the six modules above.  The shared-repo
`verif/top/gate_level_netlist.v` hash matches the final netlist hash
`feac97189ec959bf68722594107185543d9444f76e61a1f15880bddcf471a295`.

**What this proves:** the hardened `sram_g39` Metal4 gate netlist (including
the top-right macro e2 floorplan, 326 antenna diodes and the post-GRT hold
repair) implements the tested protocol/bridge/top behavior under zero-delay
PDK functional cell models and SRAM behavioral models.
**What it does not prove:** timing.  Routed-SPEF post-PnR STA on all three
corners is the timing proof (`docs/G39_HARDEN_SIGNOFF.md`); post-layout SDF
simulation is not part of this signoff.

## Commands

```bash
# from the C: / WSL shared tree:
cd /mnt/d/asic_workspace/protocol_emulator_janestreet/ttihp-verilog-template
cp /home/twj/asic/protoemu_g39/runs/sram_vD/final/nl/tt_um_protoemu.nl.v \
   verif/top/gate_level_netlist.v
make -C verif/top -B GATES=yes SIM=icarus
```

`verif/top/Makefile` builds the explicit `gate_level_netlist.v` with
`-DGL_TEST -DFUNCTIONAL -DSYNTHESIS`, the PDK IO/stdcell functional models,
and the SRAM behavioral core `RM_IHPSG13_2P_core_behavioral_ideal.v` plus
`RM_IHPSG13_2P_64x32_c2.v`.  No testbench or golden-model assertions were
weakened or changed for this run.

## Baseline note

This GLS result belongs to the signed-off `sram_g39` / `sram_vD` Metal4
netlist.  The earlier TopMetal1 `sram_vC` GLS (58/58 on netlist
`5356e2dc…`) remains in `docs/GLS_VC.md` as history; the prior `sram_g38`
record (49/49 tests) remains in `docs/GLS_G38.md`.
