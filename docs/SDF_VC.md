# Post-layout SDF simulation report — `sram_vC`

> **Status:** 2026-12-17 report. **Full-SDF host-SPI smoke PASS at slow, typ
> and fast corners on OSS CVC** (16.721 µs simulated, same flow as
> `docs/SDF_G38.md`); the zero-delay full-suite GLS also passes **58/58**
> (`docs/GLS_VC.md`). Target is the completed harden run `sram_vC` in the
> separate flow working copy `/home/twj/asic/protoemu_g39`.
> CVC annotated std-cell `IOPATH`, top-level `INTERCONNECT` and most timing
> checks, but the same known gaps as `sram_g38` remain: SRAM macro paths/checks
> and `dfrbpq_1` recovery/removal are unannotated, and slow/typ emit
> reset-window timing-check warnings (60 slow / 1 typ / 0 fast). This is a
> diagnostic smoke, **not a clean timing sign-off**. Routed-SPEF STA on the
> three corners remains the timing proof; an independent standalone reproduction
> is in `docs/STA_VC.md`.

## 1. Provenance

| Item | Value |
|---|---|
| Harden workspace | `/home/twj/asic/protoemu_g39` (WSL flow copy; `runs/sram_vC` completed 2026-12-17 17:50) |
| Netlist | `runs/sram_vC/final/nl/tt_um_protoemu.nl.v` (6,496,904 bytes) |
| Netlist SHA-256 | `5356e2dc26a90576793c153d54fe028e61cf2f319b4d5049d5b3d8f24fc7df6a` |
| SDF slow (`nom_slow_1p08V_125C`) | `runs/sram_vC/final/sdf/nom_slow_1p08V_125C/tt_um_protoemu__nom_slow_1p08V_125C.sdf` (22,365,872 bytes); SHA-256 `de8a57519e282e8d1d32f3ed03f41f4d00ca7b3416e3c3efddcec8aefd31ed6a` |
| SDF typ (`nom_typ_1p20V_25C`) | `.../nom_typ_1p20V_25C/tt_um_protoemu__nom_typ_1p20V_25C.sdf` (22,365,879 bytes); SHA-256 `5cca2cbab64e367bc9fbe54bd029fc2b7fbb1a65b24b756f301f5a349f1b2e01` |
| SDF fast (`nom_fast_1p32V_m40C`) | `.../nom_fast_1p32V_m40C/tt_um_protoemu__nom_fast_1p32V_m40C.sdf` (22,365,888 bytes); SHA-256 `6846740407459b50623fd33e2af5021f8981eaaf58d50743ccca0f226f756aa4` |
| PDK | `ihp-sg13cmos5l`, `CIEL_PDK_ROOT=.../versions/e73adb4045731ddec21634146d536380057f6a26` |
| Simulator | OSS CVC `OSS_CVC_7.00b-x86_64-rhel6x of 07/07/14` (`cambridgehackers/open-src-cvc` commit `1c5e043ec33ef6f1fdbf38565501c944893a83cf`); binary `/home/twj/tmp/open-src-cvc/build64/cvc64` SHA-256 `d2c8c753899f226d95c4dc594b9193aa8f2ca77eec16098001e94b737295c5f9` |
| SDF structure | 42,756 `CELL` blocks, 90,772 top-level `INTERCONNECT`, 127,925 `IOPATH`, 3,179 `TIMINGCHECK` blocks (29,574 individual checks) |
| Testbench | Same pure-Verilog host-SPI smoke `tools/sdf_smoke_tb.v` (reset, ID read, `BRIDGE_EN`/`ROUTE3` write/read) |

CVC compatibility copies are generated in the build directory from the PDK
models by `tools/run_cvc_sdf_g38.sh` (the PDK files are not modified):

- `sg13cmos5l_udp.v` (PDK SHA-256
  `5491a3edf7468792b5222e7abe057e0583a407c01b2086d4fd44a55b6cf88055`) → CVC
  copy `509a1003f8d0d39bdf7daa59b73bbad64263aab5339a767c275e4f6a9910de3a`:
  90 x-containing UDP edge rows such as `(0x)/(x1)` removed (515 → 425 lines)
  to get past CVC 7 parser `ERROR [949]`.
- `sg13cmos5l_stdcell.v` (PDK SHA-256
  `485945f1b167daa68354548f46c95bdbff7d931516fc5b4edd47f2e2cd555735`) → CVC
  copy `5d5eaea7ca1740f6ef29895d8d8b00d4da6d65d91623db833d9d6fb45aa0bddd`:
  57 `assign delayed_<sig> = <sig>;` aliases inserted because CVC ignores the
  optional delayed timing-check arguments (`WARN [3155]`) and would otherwise
  leave the UDP functional inputs undriven.

### Harden/STA context from `runs/sram_vC/final/metrics.json`

The harden flow log ends with `Flow complete.`; KLayout DRC and LVS checkers
are clear, while `Checker.IllegalOverlap` reports 324 Magic illegal-overlap
errors and `Magic.DRC` was skipped (`magic__drc_error__count not reported`).
Timing metrics:
std-cell area 554,267 µm² + macros 157,863 µm² = **712,130 µm²** (58.94 % of
the 1,208,170 µm² core), 46,169 std-cell instances and 3 SRAM macros;
setup WNS **+5.1474 ns slow / +8.0918 ns typ / +9.8377 ns fast**; hold WNS
**+0.1718 ns slow / +0.1002 ns typ / +0.0370 ns fast**; 0 setup/hold/slew/cap
violations (`design__max_fanout_violation__count` is 29). These routed-SPEF
STA numbers are the timing proof and are independently reproduced by
`tools/run_sta_vC.sh` (`docs/STA_VC.md`); the SDF run below is a smoke
diagnostic.

## 2. Full-SDF CVC results

| Corner | Select | Wall (compile + run) | Result | Simulated time | SDF error lines | Timing-check warnings |
|---|---|---:|---|---:|---:|---|
| slow `nom_slow_1p08V_125C` | `+maxdelays` | 8–11 s | **PASS** | 16.721 µs | 15,854 | 60 (45 setup, 15 hold) |
| typ `nom_typ_1p20V_25C` | `+typdelays` | 8 s | **PASS** | 16.721 µs | 15,854 | 1 setup |
| fast `nom_fast_1p32V_m40C` | `+mindelays` | 8 s | **PASS** | 16.721 µs | 15,854 | 0 |

Wall times are host-load dependent (CVC compile 5–8 s, run 2–3 s).

Same output at every corner:

```text
RESET_DONE time=121000 uo_out=00000000 uio_oe=00000000
ID read = 50450001 time=3441000
BRIDGE_EN read = 00000005 time=10081000
ROUTE3 read = 00000083 time=16721000
SDF_TB_PASS time=16721000
```

- Checks (mirroring `test_top_id_and_registers`): reset outputs zero;
  `ID` (`0x00`) = `0x50450001`; `BRIDGE_EN` (`0x07`) = `0x5`;
  `ROUTE3` (`0x0B`) = `0x83`.
- Logs (this working copy): `/home/twj/asic/protoemu_g39/build/cvc_sdf_vC/<corner>/`
  (`compile.log`, `run.log`, `sdf_annotate.log`).
- Run-log warning totals: 84 slow, 27 typ, 24 fast = 20 top-level
  input-port `INTERCONNECT` warnings (`WARN [3106]`) + 4 `WARN [3155]`
  delayed-argument warnings + the 60/1/0 timing-check warnings; typ adds 2
  `WARN [662]` header lines for empty typical fields at SDF lines 9 and 11.

### Zero-delay CVC control

The same `sram_vC` netlist and CVC-compatible cell models without SDF
(`build/cvc_smoke_vC/`) compile/run in 5 s wall and pass with the same
`RESET_DONE`/ID/`BRIDGE_EN`/`ROUTE3`/`SDF_TB_PASS time=16721000` lines
(0 errors, 4 warnings).

## 3. CVC annotation coverage, errors and warnings

All three corners produce **15,854 SDF error lines** (CVC emits multiple /
paired message lines; this is not a count of unique SDF checks):

| Category | What happened |
|---|---|
| Std-cell `IOPATH` | All std-cell `IOPATH` entries matched/annotated (127,733 of 127,925; the other 192 are SRAM macro paths). |
| Top-level `INTERCONNECT` | All 90,772 entries parsed. 20 entries sourced from top-level input ports (`clk`, `rst_n`, `ui_in`, `uio_in`) raise `WARN [3106]` (`source port ... is not an output or inout port`); CVC handles them as destination input-port/MIPD delays. |
| Std-cell timing checks | Setup/hold/width checks matched, except the reset recovery/removal checks below. |
| `sg13cmos5l_dfrbpq_1` recovery/removal | **Unannotated**: all 3,176 `dfrbpq_1` instances' SDF `RECOVERY`/`REMOVAL` entries fail to match the Verilog `$recrem` (`ERROR [1391]`, 12,704 message lines; 6,352 SDF checks). |
| `RM_IHPSG13_2P_64x32_c2` macro paths/checks | **Unannotated**: 3 macros × 32 bits × 2 clock ports = 192 `IOPATH` entries fail (`ERROR [1387]`), and macro setup/hold/width checks fail because the behavioral macro wrapper has **no `specify` section** (`ERROR [1396]/[1391]`, 3,150 message lines in this category). The macros run as zero-delay behavioral models. |

Timing-check warnings (`WARN [566]`) actually fired in the full-SDF smoke:

- **slow:** 60 warnings (45 setup, 15 hold) at **6.323–6.516 ns** on
  `sg13cmos5l_dfrbpq_1` instances (setup/hold limits ~94–211 ps).
- **typ:** 1 setup warning at **65.935 ns** (`_79307_`, setup limit 124 ps).
- **fast:** 0 timing-check warnings.

They cluster in the initial/reset-release window (`rst_n` rises at 61 ns; the
next input clock posedge is at 65 ns). They did not prevent the smoke checks
from passing, but they are **not waived**; this is not a violation-free timing
simulation. The reset-release sequence/testbench alignment and unannotated
`dfrbpq_1` recovery/removal checks need follow-up if a clean timing run is
required.

## 4. What this proves and does not prove

**Proves (for this smoke vector only):** with the `sram_vC` hardened netlist
(SHA-256 `5356e2dc...4fc7df6a`) and the complete slow/typ/fast SDFs annotated
into CVC using the documented local CVC-compatible PDK copies, reset + ID read
+ `BRIDGE_EN`/`ROUTE3` register round-trips produce the expected values for a
16.721 µs sequence at all three corners. The zero-delay CVC control agrees.

**Does not prove / out of scope:**

- SRAM macro path timing (3 macros run as zero-delay behavioral models because
  the wrapper has no `specify` section) or their setup/hold/width checks.
- `sg13cmos5l_dfrbpq_1` recovery/removal timing checks (unmatched to CVC's
  `$recrem` handling).
- Violation-free timing: 60 slow and 1 typ reset-window timing-check warnings
  occur; fast is warning-free. CVC also runs local compatibility copies of the
  PDK UDP/stdcell models, not unmodified PDK models.
- The full top cocotb suite under SDF: the zero-delay full suite passes 58/58
  (`docs/GLS_VC.md`), but it has not been run with SDF back-annotation; under
  SDF only the 16.7 µs ID/register smoke was run here.
- Any timing claim stronger than routed-SPEF STA; the 3-corner STA numbers in
  §1 remain the timing sign-off basis.

## 5. Reproduction

From the main WSL working copy (`~/asic/protoemu`, after `bash sync_wsl.sh`):

```bash
bash tools/run_cvc_sdf_vC.sh
PLS_CORNER=nom_typ_1p20V_25C  bash tools/run_cvc_sdf_vC.sh
PLS_CORNER=nom_fast_1p32V_m40C bash tools/run_cvc_sdf_vC.sh
# defaults to ~/asic/protoemu_g39/runs/sram_vC/final and writes
# ~/asic/protoemu_g39/build/cvc_sdf_vC/<corner>/; prints CVC_SDF_PASS
```

The wrapper accepts `CVC_RUN_DIR`, `NETLIST`, `SDF_FULL`, `OUTDIR` and
`CVC_BIN` overrides and delegates to `tools/run_cvc_sdf_g38.sh`. The same
files can be run from `/home/twj/asic/protoemu_g39` if `run_cvc_sdf_vC.sh` is
placed in its `tools/` directory (the wrapper falls back to
`~/asic/protoemu/tools/run_cvc_sdf_g38.sh` for the shared runner).
