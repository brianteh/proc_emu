# GPU involvement trial for sram_g39

## Outcome in one line

GPU DREAMPlace detailed placement was genuinely run on the GPU and produced a
**legal, GRT-clean local improvement** on the intermediate F1 placement basis
(OpenROAD HPWL -3.66 %, GRT wirelength -2.50 %, GRT demand -2.72 %, congestion
0/0/0), but it was **not adopted into the final signed-off sram_g39 netlist**:
the F1 placement basis was superseded after DRT convergence testing, and the
signed-off `sram_vC` flow used stock CPU OpenROAD global placement.  The GPU
trial is preserved as a measured, positive-but-not-integrated experiment, not
as a claim about the final netlist.

## Environment / GPU execution

- Host: WSL2, NVIDIA GeForce RTX 4050 Laptop GPU (6 GB), CUDA 12.4 / driver
  runtime via `/usr/lib/wsl/lib` and `/home/twj/cuda`.
- DREAMPlace 4.3 built at `/home/twj/tmp/DREAMPlace/install` with CUDA enabled
  (`CUDA_FOUND: TRUE`, `CUDA_TOOLKIT_ROOT_DIR=/home/twj/cuda`), running with
  `gpu: 1`.
- The LibreLane container 26Q4 OpenROAD reports `+GPU` in `-version` but has no
  CUDA/Kokkos runtime symbols in its executable and no `/dev/nvidia*` inside
  the container; GPU placement was therefore run natively on the WSL host with
  the DREAMPlace CUDA build, not inside the LibreLane container.
- The first GPU attempt on sram_g38 full placement was **rejected**: GPU
  placement ran in ~18.6 s and cut approximate origin HPWL ~18 %, but OpenROAD
  integration failed legalization/repair (`DPL-0033`, 40 overlaps after
  561 s; legalized HPWL +32 %).

## New GPU trial on the sram_g39 F1 placement basis

Input was the routed-placement basis at step 31:
`/home/twj/asic/protoemu_g39/runs/sram_f1/31-openroad-detailedplacement/tt_um_protoemu.def`
(45,046 components, top-right e2 floorplan).  DREAMPlace was run in
detailed-placement-only mode on GPU:

```json
{
  "def_input": ".../runs/sram_f1/31-openroad-detailedplacement/tt_um_protoemu.def",
  "gpu": 1,
  "global_place_flag": 0,
  "legalize_flag": 0,
  "detailed_place_flag": 1,
  "num_bins_x": 512,
  "num_bins_y": 512,
  "dtype": "float32",
  "num_threads": 4
}
```

Logs/work files: `/home/twj/tmp/dp_g39_dp31/` (`dp.json`, `dp.log`,
`tt_um_protoemu/tt_um_protoemu.gp.def`).  GPU placement/ABCDPlace path logged
`ABCDPlace input legal flag = 1`; K-Reorder / independent-set matching /
global-swap ran with CUDA kernels; `detailed placement takes 4.158 seconds`,
total placement 7.862 s.

To compare with the flow, the GPU placement was loaded into the F1 step-31
ODB and legalized with OpenROAD DPL (negotiation legalizer + mirroring), then
checked; results: `/home/twj/tmp/dp_check.log`,
`/home/twj/tmp/eval_dp_dp31_legal.log`, `/home/twj/tmp/dp_dp31_legal.odb`.
Raw DREAMPlace output had 19 OpenROAD `In_rows_failures` (row-segment edge
cells); after OpenROAD DPL (311 moves, 1.14 s) and mirroring the placement was
legal (`check_placement` clean) and its HPWL was **1,854,400.4 um** versus
**1,924,869.8 um** for the F1 step-31 baseline (**-3.66 %, -70,469 um**).

GRT was then re-run with the same flow GRT setup on both step-31 ODBs
(`/home/twj/tmp/grt_base31/grt.log` vs `/home/twj/tmp/grt_gpu31/grt.log`):

| Metric | F1 step31 (CPU OpenROAD placement) | GPU DREAMPlace detailed placement |
|---|---|---|
| OpenROAD legal placement HPWL | 1,924,869.8 um | **1,854,400.4 um (-3.66 %)** |
| GRT total congestion (max H/max V/total) | 0 / 0 / 0 | **0 / 0 / 0** |
| GRT demand | 298,463 | **290,340 (-2.72 %)** |
| GRT wirelength | 2,843,071 um | **2,772,108 um (-2.50 %)** |

## Why it is not in the final signed-off netlist

While this GPU trial was positive as a placement-refinement metric, the flow
results on the same F1 placement basis were not acceptable end-to-end: F1 used
the GRT-driven `Project.GlobalPlacementOpts` placement, and its DRT convergence
was very slow (74,685 initial violations after GPL area inflation stopped at
+8.89 %; still ~23k after 4 iterations).  A controlled comparison
(`sram_vC`, final) showed stock OpenROAD RUDY placement on the same top-right
e2 / halo 43/10 floorplan converges DRT to 0 and completed all antenna, DRC,
LVS, setup/hold/slew/cap signoff checks.  Because the final placement basis
changed from F1 to `sram_vC`, the GPU-refined F1 placement cannot be claimed
for the final netlist; adopting GPU placement would require a new full
DRT/antenna/streamout/LVS/STA run on a GPU-refined `sram_vC` placement.  The
signed-off sram_g39 artifacts therefore remain the CPU `sram_vC` flow
(`docs/G39_HARDEN_SIGNOFF.md`), and GPU placement is documented as an optional
future lever only if a GPU-refined `sram_vC` placement is proven through full
signoff with better critical metrics.
