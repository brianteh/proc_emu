# Gate-Level Simulation — sram_g40 (functional, zero-delay, final Metal4 netlist)

## Scope and result

Zero-delay **functional** gate-level simulation of the signed-off 3-engine
**256×32 SRAM** netlist from the final Metal4 `sram_g40` hardening run
(including the post-route max-cap/max-slew ECO buffer `eco_mcap_fix1819`):

| Item | Value |
|---|---|
| Netlist | `/home/twj/asic/protoemu_g40/runs/sram_g40/final/nl/tt_um_protoemu.nl.v` |
| Netlist size | 6,299,387 bytes |
| Netlist SHA-256 | `4d4715ae4bbc09422bbafed37c3ae877fc680b456aff8d83378548012743e678` |
| Top suite | 59 cocotb tests in 6 modules (`test_top` 12, `test_translate` 14, `test_cpu_port` 4, `test_match` 2, `test_capture` 10, `test_protocol_bridge` 17) |
| Result | **PASS 59 / FAIL 0 / SKIP 0** |
| Simulated time | 10,656,200 ns total test time |
| Wall time | 1,078.56 s (17 min 58.56 s) reported by the cocotb summary |
| Log | `/home/twj/tmp/sram_g40_gls.log` (40,679 bytes; SHA-256 `3f7fa92ba68c77b8e18e94b3c5216c886b3c36a81c867454117b536f1e55e0d2`) |
| Results XML | `verif/top/results.xml` (39,994 bytes; SHA-256 `e260b16ec2ccf91c6c365a5951610d3c5a8f35e34484ee0ee0298f03526fbd5b`) |

Final cocotb line:

```text
TESTS=59 PASS=59 FAIL=0 SKIP=0                                        10656200.00        1078.56       9880.04
```

XML parse of `verif/top/results.xml` confirms **59 testcases, 0 failures,
0 errors, 0 skipped** across the six modules above.  The shared-repo
`verif/top/gate_level_netlist.v` hash matches the final netlist hash
`4d4715ae4bbc09422bbafed37c3ae877fc680b456aff8d83378548012743e678`.

**What this proves:** the hardened `sram_g40` Metal4 gate netlist (three
256×32 SRAM macros, 427 antenna diode cells, the post-GRT repair and the
post-route `eco_mcap_fix1819` buffer) implements the tested protocol/bridge/
top/capture/MATCH behavior under zero-delay PDK functional cell models and
the SRAM behavioral macros.
**What it does not prove:** timing.  Routed-SPEF post-PnR STA on all three
corners is the timing proof (`docs/G40_HARDEN_SIGNOFF.md`); post-layout SDF
simulation is not part of this signoff.

## Commands

```bash
cd /mnt/d/asic_workspace/protocol_emulator_janestreet/ttihp-verilog-template
cp /home/twj/asic/protoemu_g40/runs/sram_g40/final/nl/tt_um_protoemu.nl.v \
   verif/top/gate_level_netlist.v
PDK_ROOT=/home/twj/ttsetup/pdk/ciel/ihp-sg13/versions/e73adb4045731ddec21634146d536380057f6a26 \
PDK=ihp-sg13cmos5l \
make -C verif/top -B GATES=yes SIM=icarus \
  COCOTB_TEST_MODULES=test_top,test_translate,test_cpu_port,test_match,test_capture,test_protocol_bridge
```

`verif/top/Makefile` builds the explicit `gate_level_netlist.v` with
`-DGL_TEST -DFUNCTIONAL -DSYNTHESIS`, the PDK IO/stdcell functional models,
and the SRAM behavioral core `RM_IHPSG13_2P_core_behavioral_bm_bist_ideal.v`
plus `RM_IHPSG13_2P_256x32_c2_bm_bist.v`.  No testbench or golden-model
assertions were weakened or changed for this run.

## Baseline note

This GLS result belongs to the signed-off `sram_g40` Metal4 netlist on
branch `sram256x32`.  The earlier `sram_g39` / `sram_vD` GLS (58/58 on netlist
`feac9718…`) remains in `docs/GLS_G39.md` as history.
