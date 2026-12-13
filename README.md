![](../../workflows/gds/badge.svg) ![](../../workflows/docs/badge.svg) ![](../../workflows/test/badge.svg) ![](../../workflows/fpga/badge.svg)

# Protocol Emulator — Tiny Tapeout / Jane Street competition entry

Open-source, general-purpose **protocol emulator ASIC** for the Tiny Tapeout
IHP CMOS5L shuttle: isolated microcoded engines plus shared protocol-assist
primitives (line codecs, bit-stuffer, DPLL edge-rebase, multi-poly CRC), so
UART, SPI, I²C, JTAG, SWD, PS/2, CAN, low-speed USB — and protocols that
didn't exist at tape-out — are firmware, not silicon.

## Design records

| Document | Contents |
|---|---|
| `docs/ARCH_REVIEW.md` | Review of the idea_*.md architecture documents; adopted build order |
| `docs/ISA.md` | The frozen 32-bit microcode ISA (week-1 scope marked) |
| `docs/W1_MILESTONES.md` | Week-1 milestone record: findings and their criticality to later weeks |
| `docs/W1_SYNTH.md` | Synthesis probe results; program-store and engine-count decisions |
| `docs/W2_PROGRESS.md` | Week-2 record: auto-clock/MSB/stretch/LINE_SPEC/FLAG_SYNC + codec/stuffer/DPLL/CRC, findings F9-F22, mutants, synth budget |
| `docs/W3_PROGRESS.md` | Week-3 record: host SPI + register file + loader, three-engine top, 4×4 bridge + toolchain, zero-host SPI↔UART demo, USB packet chaining, findings F23-F31 |
| `docs/W4_PROGRESS.md` | Week-4 record: TT wrapper, 60 MHz harden of record, flop-vs-SRAM measurement, GL/precheck, findings F32-F48 |
| `docs/W4_MILESTONES.md` | Week-4 one-page timeline, gate summary, numbers, F32-F48 index |
| `docs/LIMITATIONS.md` | Supported envelope and limits of the 2-engine / 64-word flop / FIFO-8 harden, and the SRAM/third-engine path |
| `docs/FLOW_CONTROL_STAGES.md` | Options for rate mismatch: program flow control (stage 0), depth, SRAM, third-engine shim — with costs, risks, the 16-byte route capacity, the conditions for a lossless translation and the reference-project comparison |
| `docs/TRANSLATION_TOPOLOGY.md` | One-page rule sheet: for a protocol A → protocol B translation, who must be master/slave, who sets the clock, when to use pacing vs a ready line |
| `docs/DIFFERENTIATION.md` | Prior-art sweep (competition entries, PIO/PRU, commercial bridges) and the claims this branch can defend — plus what it explicitly does not claim |
| `docs/CPU_PORT.md` | The CPU's own byte port on engine pins (`programs/cpu_port.asm`): interface, rate against the host register bus, measurements, and the ten limitations that decide how it can be wired |
| `docs/DATA_PATH.md` | How a byte actually moves: the two 8-deep FIFOs, `POP_TX`/`SHIFT_OUT`, `SHIFT_IN`/`PUSH_RX`, `SHIFT_IO`, and the crossbar's one-byte-per-destination-per-cycle rule — with cycle counts and RTL line references |
| `docs/HOST_INTERFACE.md` | The host SPI slave: one address-decoded register bus over the three engines — what it can load/configure/route and what it cannot touch |
| `docs/ASSISTIVE_PRIMITIVES.md` | Catalogue of the RTL helpers a new protocol can be built from (`CODEC_CFG`, `SHIFT_*`, `WAIT_COND`, `BR_BIT`, side-sets, stuffer/DPLL/CRC) and their limits |
| `docs/MADEUP_PROTOCOLS.md` | Three invented protocols (S5, A82, E5), the cycle-exact co-sim suite, and bridge translation tests with measured drop behaviour |
| `fpga/README.md` | A7-Lite (XC7Z010) bench port: real GPIO1 pin map, Vivado batch build, host-SPI loader |
| `docs/MANUAL_TESTING.md` | Step-by-step manual verification for Week 1–4, including GTKWave |

Reproduce the whole Week-1/Week-2 state with one command:
`bash tools/verify_w1w2.sh`. Reproduce Week 3 (both suites, both
simulators, all mutants, both synthesis probes) with
`bash tools/w3_build.sh`. Week 4 is the ASIC record: `bash run_rtl_test.sh`,
then `bash run_harden.sh`, `bash run_gl_test.sh` and `bash run_precheck.sh`
(Docker Desktop with the cached LibreLane image is required for the harden).
Capture a waveform and open it in GTKWave with
`bash tools/wave.sh <case>`; validate the save files with
`python3 tools/wave_check.py`. The full manual procedure, expected outputs
and per-signal waveform checks are in `docs/MANUAL_TESTING.md`.

---

*(Template documentation follows.)*

# Tiny Tapeout Verilog Project Template

- [Read the documentation for project](docs/info.md)

## What is Tiny Tapeout?

Tiny Tapeout is an educational project that aims to make it easier and cheaper than ever to get your digital and analog designs manufactured on a real chip.

To learn more and get started, visit https://tinytapeout.com.

## Set up your Verilog project

1. Add your Verilog files to the `src` folder.
2. Edit the [info.yaml](info.yaml) and update information about your project, paying special attention to the `source_files` and `top_module` properties. If you are upgrading an existing Tiny Tapeout project, check out our [online info.yaml migration tool](https://tinytapeout.github.io/tt-yaml-upgrade-tool/).
3. Edit [docs/info.md](docs/info.md) and add a description of your project.
4. Adapt the testbench to your design. See [test/README.md](test/README.md) for more information.

The GitHub action will automatically build the ASIC files using [LibreLane](https://www.zerotoasiccourse.com/terminology/librelane/).

## Enable GitHub actions to build the results page

- [Enabling GitHub Pages](https://tinytapeout.com/faq/#my-github-action-is-failing-on-the-pages-part)

## Resources

- [FAQ](https://tinytapeout.com/faq/)
- [Digital design lessons](https://tinytapeout.com/digital_design/)
- [Learn how semiconductors work](https://tinytapeout.com/siliwiz/)
- [Join the community](https://tinytapeout.com/discord)
- [Build your design locally](https://www.tinytapeout.com/guides/local-hardening/)

## What next?

- [Submit your design to the next shuttle](https://app.tinytapeout.com/).
- Edit [this README](README.md) and explain your design, how it works, and how to test it.
- Share your project on your social network of choice:
  - LinkedIn [#tinytapeout](https://www.linkedin.com/search/results/content/?keywords=%23tinytapeout) [@TinyTapeout](https://www.linkedin.com/company/100708654/)
  - Mastodon [#tinytapeout](https://chaos.social/tags/tinytapeout) [@matthewvenn](https://chaos.social/@matthewvenn)
  - X (formerly Twitter) [#tinytapeout](https://twitter.com/hashtag/tinytapeout) [@tinytapeout](https://twitter.com/tinytapeout)
  - Bluesky [@tinytapeout.com](https://bsky.app/profile/tinytapeout.com)
