# Commit-hash map after the history re-root

> 2026-12-13. The public history was **re-rooted**: the 67 commits inherited
> from the Tiny Tapeout Verilog template were cut off, so the repository has a
> single author. Every commit hash therefore changed. The week records cite the
> **pre-re-root** hashes; this table maps each cited hash to its equivalent in
> the current history. The Apache-2.0 licence and the SPDX headers are
> unchanged.

| Cited | Now | Date | Commit |
|---|---|---|---|
| `06f0294` | `638f3d8` | 2026-12-12 | W4: 40-word flop store (64-word confirmed 101.6% over core) |
| `1784266` | `c6aea78` | 2026-12-12 | docs: record the 2-engine / 64-word flop / FIFO-8 limits |
| `1789fc1` | `62a8965` | 2026-12-12 | W4: TT wrapper, 60 MHz 8x4 config, local harden/GL/precheck flow |
| `223b5e6` | `abe385d` | 2026-12-12 | fpga: declare master handshake signals as wires |
| `398614e` | `4527332` | 2026-12-12 | W4: descope post-layout SDF simulation, record why (F48) |
| `462282b` | `fc66112` | 2026-12-12 | W4: eliminate bridge dsel latch; harden through the LibreLane Docker image |
| `4eecbed` | `2261262` | 2026-12-12 | docs: 2-engine 64/FIFO-8 area 58.99%; DRT container EOF |
| `6be4df3` | `f06e347` | 2026-12-12 | docs: name the IHP KLayout DRC deck correctly |
| `8c6825a` | `0a1b1ee` | 2026-12-12 | W4: record TT wrapper/harden decision and flow |
| `98c1129` | `de91bec` | 2026-12-12 | W4: 40-word store is 81.5% of core; placement target 85 |
| `9a72f9b` | `31e7562` | 2026-12-13 | docs: FPGA header fit, cross-engine routing and its catch |
| `9b9062f` | `7d3f363` | 2026-12-12 | W4: harden completes -- LVS passed, sign-off DRC moves to precheck |
| `9cd39bb` | `9a084db` | 2026-12-12 | W4: precheck PASSES 10/10 -- Week-4 sign-off gates closed |
| `9e2cd9d` | `2522abd` | 2026-12-12 | W4: fix PDK loss in dockerized resume; add HARDEN_RESUME |
| `a2ed25d` | `1fa57da` | 2026-12-12 | W4: 36-word store (40-word sits at the placer free-area limit) |
| `a52f9b6` | `ded9b24` | 2026-12-12 | W4: 2-engine 64-word + FIFO 8 (3-engine flop path exhausted) |
| `ac0c059` | `5baf750` | 2026-12-12 | W4: 40-word store + FIFO depth 8 (~72.6% estimate) |
| `b0b8f47` | `af07944` | 2026-12-12 | fpga: A7-Lite (XC7Z010) bench port + Week-4 milestones |
| `b21488f` | `9d403a6` | 2026-12-13 | docs: record rate matching for bridged protocols (F53) |
| `d6b7d57` | `a793283` | 2026-12-13 | spi_slave: implement the slave role and bridge it to UART |
| `e0b7a62` | `7833408` | 2026-12-12 | docs: record the Week-4 status snapshot (19:15) |

Search by subject if a hash is not listed:
`git log --all --grep="<part of the subject>"`.
