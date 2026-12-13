# Week-4 milestones (protocol emulator / Tiny Tapeout IHP 8×4)

> One page, chronological, with the evidence each milestone rests on.  The
> detailed narrative and the formal findings (F32–F48) live in
> `docs/W4_PROGRESS.md`; limits of the shipped configuration live in
> `docs/LIMITATIONS.md`.

## Gate summary

| Gate | Result | Evidence |
|---|---|---|
| RTL suites | 5/5 Icarus, 5/5 Verilator | `verif/top`, `run_rtl_test.sh` |
| Area | 712,741 µm² = **58.99 %** of the 1,208,170 µm² core | `runs/wokwi/final/metrics.csv` |
| Placement / CTS | pass | harden log |
| Detailed routing | **0 violations** (43 k → 0) | `route__drc_errors = 0` |
| Setup (slow, 60 MHz) | **+1.2463 ns** | `report_timing_summary` |
| Hold (fast) | **+0.0494 ns** | same, 0 violations every corner |
| LVS (Netgen) | **pass**, 0 device/net/pin differences | `Checker.LVS` |
| Antenna | 0 nets / 0 pins | metrics |
| Gate-level sim | **5/5** on the hardened netlist | `run_gl_test.sh` |
| Sign-off DRC (KLayout SG13CMOS5L) | **pass, 0 items** (deck 3,656.72 s) | `tt/precheck/reports/` |
| Precheck | **10/10** | `run_precheck.sh` output |

## Timeline

| # | Milestone | Commit |
|---|---|---|
| 1 | TT wrapper `tt_um_protoemu`, 60 MHz / 8×4 config, local harden + GL + precheck flow | `1789fc1` |
| 2 | Bridge `dsel` latch found by LibreLane lint (F32) and fixed; harden runs in the cached LibreLane Docker image | `462282b` |
| 3 | Wrapper/harden decision recorded (flop store vs SRAM) | `8c6825a` |
| 4 | 64-word flop store measured at **101.556 %** of core → `GPL-0301`; loader switched to the actual `.bin` word count (F35, F36) | `06f0294` |
| 5 | 40-word store synthesises at 81.46 %; placement density corrected (F37) | `98c1129` |
| 6 | 36-word store reaches CTS, fails post-CTS DPL (`DPL-0033`) | `a2ed25d` |
| 7 | 40-word + FIFO 8: still fails post-CTS DPL | `ac0c059` |
| 8 | **2 engines + 64 words + FIFO 8**: the flop path closes; third engine becomes the SRAM-arm future (F39) | `a52f9b6` |
| 9 | Supported envelope written down: `docs/LIMITATIONS.md` | `1784266` |
| 10 | Area confirmed 712,741 µm² (58.99 %); first DRT run dies with a container EOF (F40, later resolved) | `4eecbed` |
| 11 | PDK lost through `--dockerized` (F41), host standby + WSL overcommit killed the Docker VM (F42), resume entry point added (F43) | `9e2cd9d` |
| 12 | Status snapshot recorded in `W4_PROGRESS.md` | `e0b7a62` |
| 13 | Harden completes: DRT 0, STA clean, **LVS pass**, final views; IHP sign-off DRC is KLayout (F44); third VM death (F45); side files after a resume (F46) | `9b9062f` |
| 14 | DRC deck named correctly (`ihp-sg13cmos5l.drc`) and `tt/` provenance recorded | `6be4df3` |
| 15 | **Precheck passes 10/10**, DRC 0 items (F47) — Week-4 sign-off gates closed | `9cd39bb` |
| 16 | Post-layout SDF simulation measured and **descoped** with reasons (F48) | `398614e` |
| 17 | FPGA bench port for the MicroPhase A7-Lite (XC7Z010): top, real pin XDC, Vivado batch build, host-SPI loader | `b0b8f47` |
| 18 | First Vivado build used the wrong board's pin file (A7-Lite); switched to the **Z7-Lite** map from the vendor manual (`N18` clock, `P15`/`U12` LEDs, JP1 header) and built a 3-pin self-test bitstream: **3,512 LUTs (19.95 %), 1,715 FFs (4.87 %), WNS +8.945 ns, WHS +0.023 ns** at 50 MHz (F49) | `223b5e6` |
| 19 | Header build closes after fixing the output-delay constraint (5 ns → 2 ns) and false-pathing the asynchronous inputs: **3,431 LUTs (19.49 %), 1,589 FFs (4.51 %), 27 IOB, WNS +1.276 ns**; self-test bitstream flashed over JTAG (F50) | this commit |
| 20 | Recorded the cross-engine translation route table (`ROUTE0=0x81`, `ROUTE1=0x80`, `BRIDGE_EN=0x03`) and its catch: buffer-then-drop with `sticky_rxovr`, need for flow control (F51), plus the FIFO-depth trade-off (F52) | `9a72f9b` |
| 21 | Recorded rate matching: UART 115200 is 11.5 kB/s vs SPI 1 MHz 125 kB/s, so a mismatch drops bytes regardless of depth; remedies are flow control, pacing, ≤depth chunking (F53) | `b21488f` |
| 22 | Recorded the intended UART(A) → SPI(B) translation with the shipped `uart_rx` + `spi_master` and `ROUTE0=0x81`/`BRIDGE_EN=0x01`: works one way, needs no flow control (consumer ~90× faster), but B must be the SPI slave and the reverse direction needs a duplex program (F54) | this commit |

## Numbers worth quoting

| Quantity | Value |
|---|---|
| Die / core | 1,724.16 × 710.64 µm (1,225,260 µm²) / 1,208,170 µm² |
| Standard-cell instances | 51,368 (+51,634 fill; 103,002 total) |
| Flip-flops | 5,931 (4,096 of them the two 64×32 program stores) |
| Power | 28.8 mW total |
| IR drop | 0.275 mV worst (0.02 %) |
| LVS devices per side | 51,372 |
| KLayout DRC runtime | 3,656.72 s, single-threaded, 4.42 M polygons |
| Magic DRC | skipped: not an IHP sign-off gate (F44) |

### Area ladder (why 64 words × 3 engines does not fit)

| Configuration | Synthesis area | vs core |
|---|---|---|
| 3 engines, 64 words | 1,226,966 µm² | 101.556 % (`GPL-0301`) |
| 3 engines, 40 words | 984,226 µm² | 81.46 % (`GRT-0010` at the placer limit) |
| 3 engines, 40 words + FIFO 8 | — | post-CTS `DPL-0033` |
| 3 engines, 36 words | — | post-CTS `DPL-0033` |
| **2 engines, 64 words, FIFO 8** | **712,741 µm²** | **58.99 % (shipped)** |

## Formal findings added in Week 4

| Id | One line |
|---|---|
| F32 | Combinational latch in the bridge passed both simulators; LibreLane lint caught it |
| F33 | Generated user config must be regenerated inside the harden, not synced |
| F34 | Local LibreLane venv lacks pyosys; Docker image is the supported path |
| F35 | The yosys probe under-counted flow area by ~50 % |
| F36 | `.hex` is padded; the loader must use the `.bin` word count |
| F37 | Placement density target must sit above actual utilisation |
| F38 | FIFO depth is the cheapest area lever (16 → 8) |
| F39 | The 3-engine flop top cannot close on 8×4; 2 engines + 64 words does |
| F40 | DRT converged 43 k → 0; the EOF was environmental, not routing |
| F41 | `--dockerized` forwards only arguments after it → `--pdk` was dropped and sky130 tools ran on the IHP layout |
| F42 | Host standby every ~30 min plus WSL memory overcommit killed the Docker VM |
| F43 | `tt_tool --harden` wipes `runs/`; a resume entry point is required |
| F44 | IHP sign-off DRC is KLayout via precheck, not Magic |
| F45 | Third VM death at the end of Magic DRC under host memory pressure |
| F46 | A resumed run must recreate `pdk.json` / `commit_id.json` |
| F47 | Precheck passed 10/10 on the first correct-PDK attempt |
| F48 | Post-layout SDF sim measured, descoped, and why |
| F49 | The A7-Lite 7010 pin table is the 7020 map; self-test build (3 pins) added, header bench waits on the 7010 schematic |
| F50 | Header build timing miss was an over-tight output delay (5 ns → 2 ns, inputs false-pathed); final +1.276 ns |
| F51 | Cross-engine A↔B translation works; the catch is buffer-then-drop with `sticky_rxovr`, not wire backpressure |
| F52 | FIFO depth is burst tolerance, not throughput; 8 is the ASIC fit, 32 is nearly free on the FPGA |
| F53 | Sustained byte-rate mismatch loses bytes at any depth; UART 115200 = 11.5 kB/s vs SPI 1 MHz = 125 kB/s; pace, handshake or chunk |
| F54 | UART(A) → SPI(B) works with shipped `uart_rx` + `spi_master` (`ROUTE0=0x81`); no flow control needed that way, B must be the SPI slave, reverse needs a duplex program |

## Still open / deliberately not done

- **Magic DRC** has no report: skipped as a non-sign-off gate. To run it
  anyway, use a full flow run with `ERROR_ON_MAGIC_DRC: 0` (or in CI).
- **Max-slew 175 / max-cap 198** checker warnings remain; no setup/hold
  violations. First lever if timing margin is ever needed.
- **Bench witnesses** need the FPGA board: `fpga/` is the port for the
  A7-Lite (XC7Z010), with a real pin map, Vivado batch build, and a host-SPI
  loader that rescales `BIT_PERIOD` from the 60 MHz program convention to the
  board's 50 MHz.
