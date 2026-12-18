# Routed-SPEF STA report — `sram_vC`

> **Status:** 2026-12-17 report. Independent standalone OpenSTA run on the
> `sram_vC` hardened netlist + post-fill routed SPEF + per-corner SDC/Liberty.
> **All three corners pass setup and hold with zero TNS, zero max-slew and
> zero max-cap violations.** This independently reproduces the LibreLane
> `97-openroad-stapostpnr` summary; routed-SPEF STA is the timing signoff
> basis for `sram_vC`.

## 1. Provenance

| Item | Value |
|---|---|
| Harden workspace | `/home/twj/asic/protoemu_g39` (`runs/sram_vC` completed 2026-12-17 17:50) |
| Netlist | `runs/sram_vC/final/nl/tt_um_protoemu.nl.v` (6,496,904 bytes) |
| Netlist SHA-256 | `5356e2dc26a90576793c153d54fe028e61cf2f319b4d5049d5b3d8f24fc7df6a` (identical to the `94-openroad-fillinsertion` netlist used by the flow STA step) |
| Routed SPEF | `runs/sram_vC/96-openroad-rcx/nom/tt_um_protoemu.nom.spef` (49,668,411 bytes) |
| Routed SPEF SHA-256 | `25af7eb87e056da9167d2902b7ce1ac1c8cd1fb3a727b27afee68f4594f44760` |
| SDC | `runs/sram_vC/97-openroad-stapostpnr/<corner>/resolved.sdc` (all three corners SHA-256 `08a2204b2f79ad836f5b43b6851217e3b558666c4983d36de25a8b955523e79b`) |
| Clock/constraints | 16.667 ns clock (60 MHz), propagated clock, 0.1 ns uncertainty, 3.3334 ns I/O delays, 0.006 pF output loads, 5 % timing derate (`early 0.95` / `late 1.05`), `set_max_fanout 10` |
| RCX | OpenROAD RCX at `runs/sram_vC/96-openroad-rcx/nom/rcx.log` (46,192 nets, 266,067 RC segments; generated after fill insertion) |
| STA engine | OpenSTA `sta` in `ghcr.io/librelane/librelane:3.1.0.dev8` (container OpenROAD `26Q4`) |
| PDK | `ihp-sg13cmos5l`, `CIEL_PDK_ROOT=.../versions/e73adb4045731ddec21634146d536380057f6a26` |
| Probe script | `tools/run_sta_vC.sh` (also copied to `~/asic/protoemu_g39/tools/run_sta_vC.sh`); logs in `~/asic/protoemu_g39/build/sta_vC/<corner>/sta.log` |

Per-corner Liberty files read (stdcell / IO / SRAM):

- slow `nom_slow_1p08V_125C`: `sg13cmos5l_stdcell_slow_1p08V_125C.lib`,
  `sg13cmos5l_io_slow_1p08V_3p0V_125C.lib`,
  `RM_IHPSG13_2P_64x32_c2_slow_1p08V_125C.lib`
- typ `nom_typ_1p20V_25C`: `sg13cmos5l_stdcell_typ_1p20V_25C.lib`,
  `sg13cmos5l_io_typ_1p2V_3p3V_25C.lib`,
  `RM_IHPSG13_2P_64x32_c2_typ_1p20V_25C.lib`
- fast `nom_fast_1p32V_m40C`: `sg13cmos5l_stdcell_fast_1p32V_m40C.lib`,
  `sg13cmos5l_io_fast_1p32V_3p6V_m40C.lib`,
  `RM_IHPSG13_2P_64x32_c2_fast_1p32V_m55C.lib`

## 2. Results

| Corner | Setup WNS (ns) | Hold WNS (ns) | Setup TNS | Hold TNS | Max-slew vios | Max-cap vios | Max-fanout vios |
|---|---:|---:|---:|---:|---:|---:|---:|
| slow `nom_slow_1p08V_125C` | **+5.147391** | **+0.171761** | 0 | 0 | 0 | 0 | 29 |
| typ `nom_typ_1p20V_25C` | **+8.091789** | **+0.100185** | 0 | 0 | 0 | 0 | 29 |
| fast `nom_fast_1p32V_m40C` | **+9.837718** | **+0.036964** | 0 | 0 | 0 | 0 | 29 |

- **Setup violations: 0** at every corner; **hold violations: 0** at every
  corner (positive WNS and zero TNS).
- **Max-slew violations: 0**, **max-cap violations: 0** at every corner.
- **Max-fanout: 29 violations** at every corner against the effective
  library/design limit (pins with fanout above 8/10); this matches the flow's
  `design__max_fanout_violation__count = 29` and is not a setup/hold/slew/cap
  failure.
- These numbers match the LibreLane `97-openroad-stapostpnr/summary.rpt` and
  `final/metrics.json` values to the reported six decimals (e.g. slow setup
  `+5.147391103` ns, slow hold `+0.171761277` ns; fast hold
  `+0.036963877` ns).

Worst paths from the standalone probe:

- Slow setup: `rst_n` input port → `_79505_` flip-flop, `+5.147391 ns` slack
  (the long reset path; still comfortably positive at 60 MHz).
- Worst hold (all corners dominated by the SRAM interface paths; e.g. slow
  `_77580_/Q` → `u_top.u_e1.u_store.u_macro`, `+0.171761 ns`). The tightest
  hold slack is the fast corner `+0.036964 ns`; that is the shared margin to
  watch under any additional variation/guardband assumptions.

### SPEF annotation

`report_parasitic_annotation -report_unannotated` reports **58 unannotated
drivers** and **0 partially unannotated drivers** at every corner. The listed
drivers are the top-level `ena` input, `clkload*` load-buffer outputs, and
`eco_buf_*` outputs. The flow's `filter_unannotated` step records 58
unannotated nets (`timing__unannotated_net__count=58`) and 0 timing-relevant
filtered nets; all actual timing paths are SPEF-annotated (the unannotated
listing is the same one reported by the flow STA step).

## 3. What this proves and does not prove

**Proves:** at the three analyzed PVT corners (slow 1.08 V 125 °C, typ 1.20 V
25 °C, fast 1.32 V −40 °C) with the final `sram_vC` netlist, routed RCX SPEF,
constraints and PDK Liberty models, all setup and hold endpoints meet timing,
TNS is zero, and there are zero max-slew and max-cap violations. The result is
an independent reproduction of the LibreLane post-PnR STA summary.

**Does not prove / limits:**

- Timing signoff covers the analyzed corners and constraints only; it does
  not include additional package/board parasitics, IR-drop/EM analysis,
  mission-mode aging, or silicon measurements.
- The worst hold margin is only **+36.964 ps** at the fast corner. Any extra
  clock skew/OCV or environment not represented by the current 5 % derate and
  0.1 ns clock uncertainty should be checked before relying on a larger
  guardband.
- The 29 max-fanout warnings remain; they do not violate setup/hold/slew/cap
  but should be understood if the library owner treats max-fanout as a hard
  design rule.
- This is STA, not a full-SDF timing simulation. Full-SDF diagnostic smoke is
  in `docs/SDF_VC.md` (known SRAM/`dfrbpq_1` annotation gaps and reset-window
  warnings); functional zero-delay GLS 58/58 is in `docs/GLS_VC.md`.

## 4. Reproduction

From the main WSL working copy (`~/asic/protoemu`, after `bash sync_wsl.sh`):

```bash
bash tools/run_sta_vC.sh
# Runs slow, typ and fast in the LibreLane container with the routed SPEF,
# writes ~/asic/protoemu_g39/build/sta_vC/<corner>/sta.log and prints:
# STA_CORNER=... SETUP_WS=... HOLD_WS=... ... MAX_FANOUT_VIOS=29
# STA_VC_PASS
```

The script requires `podman` and the image
`ghcr.io/librelane/librelane:3.1.0.dev8`; it mounts `$HOME` into the container
and reads the g39 flow artifacts in place. Input hashes are written to
`~/asic/protoemu_g39/build/sta_vC/inputs.sha256`.
