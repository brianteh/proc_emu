# Gate-Level Simulation — sram_g38 (functional, zero-delay)

## Scope and result

Zero-delay **functional** gate-level simulation of the signed-off 3-engine
SRAM netlist:

| Item | Value |
|---|---|
| Netlist | `/home/twj/asic/protoemu/runs/sram_g38/final/nl/tt_um_protoemu.nl.v` |
| Netlist size | 6,370,245 bytes |
| Netlist SHA-256 | `8bb18bc287bf6d217605baaaf2595dfcc20cbc95425b8056a926bf6cfaabee9e` |
| Top suite | 49 cocotb tests in 6 modules (`test_top`, `test_translate`, `test_cpu_port`, `test_match`, `test_capture`, `test_protocol_bridge`) |
| Result | **PASS 49 / FAIL 0 / SKIP 0** |
| Simulated time | 9,065,260 ns total test time |
| Wall time | 1,156 s (19 min 16 s) for the full `make -B GATES=yes SIM=icarus` run |
| Log | `/home/twj/gls_g38_full.log` (copy of live `/home/twj/gls_full.log`) |
| Results XML | `/home/twj/gls_g38_results_saved.xml` (copy of `/home/twj/gls_g38_results.xml`) |

The final log line is:

```text
TESTS=49 PASS=49 FAIL=0 SKIP=0   9065260.00   1139.49   7955.56
```

An XML parse of `results.xml` confirms 49 test cases, 0 failures/errors and
0 skipped.

**What this proves:** the hardened gate netlist implements the tested
protocol/bridge/top behavior under zero-delay cell models.
**What it does not prove:** timing. Routed-SPEF STA on the three corners is
the timing proof; post-layout SDF simulation is deliberately descoped (F48).
The first full run was lost when the WSL VM restarted while the detached
`vvp` process was running; the recorded run was relaunched as a foreground
WSL session and completed to `rc=0`.

## Commands

The top-level script now supports the current SRAM signoff netlist by default
and an explicit netlist path (or `NETLIST=`):

```bash
bash run_gl_test.sh
# or: bash run_gl_test.sh runs/sram_g38/final/nl/tt_um_protoemu.nl.v
```

Inside `verif/top` the equivalent run is:

```bash
source ../../env.sh
export PDK_ROOT="$CIEL_PDK_ROOT"
cp /home/twj/asic/protoemu/runs/sram_g38/final/nl/tt_um_protoemu.nl.v \
   verif/top/gate_level_netlist.v
cd verif/top
make -B GATES=yes SIM=icarus
```

`verif/top/Makefile` compiles the netlist with the IHP PDK standard-cell and
IO functional models, the SRAM behavioral core and the macro wrapper, with:

```text
-DGL_TEST -DFUNCTIONAL -DSYNTHESIS
```

The required SRAM model sources are:

```text
.../sg13cmos5l_sram/verilog/RM_IHPSG13_2P_core_behavioral_ideal.v
.../sg13cmos5l_sram/verilog/RM_IHPSG13_2P_64x32_c2.v
```

The hardened netlist instantiates `RM_IHPSG13_2P_64x32_c2` three times
(`u_top.u_e0/u_e1/u_e2.u_store.u_macro`); omitting the behavioral core makes
those macros black boxes and prevents meaningful GLS. `tb_top.v` suppresses
cell-level FST dumping under `GL_TEST` (the RTL wave dump remains enabled),
since dumping ~94 k cells dominates runtime.

## Local toolchain workaround (not a test change)

On this WSL host `/usr/bin/iverilog` is absent, and invoking OSS-CAD-Suite's
`vvp` wrapper directly exports `PYTHONHOME=/home/twj/tools/oss-cad-suite`, which
breaks cocotb's Python initialization:

```text
failed to get the Python codec of the filesystem encoding
```

Working shims under `/home/twj/tools/sim-bin/` (found first by `env.sh`) call
the suite's `libexec` binaries directly with `PYTHONHOME` / `PYTHONEXECUTABLE`
unset. The smoke test (`test_top.test_top_id_and_registers`) passed first,
then the full 49-test suite was run against the checksum-identified netlist
above. No testbench or golden-model assertions were changed to obtain the
result.

## Baseline note for the next design revision

This GLS result belongs to the signed-off `sram_g38` netlist. The tree later
started a new RTL increment (pair-mode/sticky/status changes); that new design
must get its own netlist, hardening and GLS result before it is called
signoff-clean.
