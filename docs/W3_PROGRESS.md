# Week-3 Progress Record — host bus, bridge, USB chaining

> 2026-12-12. Week 3 is delivered in three verified slices:
> **3a** host SPI slave + register file + program loader + three-engine
> top + pin mux; **3b** 4×4 byte bridge (3 engines + host), the system
> toolchain with the one-subscriber/one-producer/pin-owner rules, and the
> zero-host SPI↔UART bridge demo; **3c** USB packet chaining, which
> removes the inter-instruction bit stretch found as F19.
>
> Reproduce: `bash tools/w3_build.sh` (both simulators, both suites, all
> mutants, both synthesis probes) in WSL.

## State — all green

| Gate | Result |
|---|---|
| Engine suite (9 tests), Icarus | `TESTS=9 PASS=9 FAIL=0` |
| Engine suite (9 tests), Verilator | `TESTS=9 PASS=9 FAIL=0` |
| Chip-top suite (5 tests), Icarus | `TESTS=5 PASS=5 FAIL=0` |
| Chip-top suite (5 tests), Verilator | `TESTS=5 PASS=5 FAIL=0` |
| System toolchain self-test | `SYSGEN_SELFTEST_OK` (valid + 5 refusals) |
| 2b mutants | 4/4 killed (5, 3, 2, 3 failing tests) |
| Week-3 mutants | 4/4 killed (5, 2, 3, 2 failing tests) |
| Engine synthesis | flop store 244,307 µm²; core 91,752 µm² |
| Top synthesis | 819,194 µm² (three flop stores; SRAM is W4) |

## 3a — host SPI, register file, loader, three-engine top

New RTL:

- `src/spi_slave.v` — Mode-0 SPI slave, 5-byte transaction:
  `{R/W, A[6:0]}` then four big-endian data bytes. Three-flop
  synchronizers on CS_N/SCLK; reads capture the register one clk after
  the command byte so a FIFO head can be popped after the capture.
- `src/pe_top.v` — three `pe_engine` instances + one shared `pe_sync`,
  the per-engine register file/program loader, host TX/RX FIFOs, the
  4×4 bridge and the pin resolver.

Pin map (24 pins, 19 engine vpins):

| Pins | Use |
|---|---|
| `ui_in[2:0]` | host SPI CS_N, SCLK, MOSI |
| `ui_in[7:3]` | engine vpins 0..4 (input-only) |
| `uio[7:0]` | engine vpins 5..12 (bidirectional) |
| `uo_out[0]` | host MISO |
| `uo_out[1]` | host IRQ |
| `uo_out[7:2]` | engine vpins 13..18 (output-only) |

Register map (7-bit address; per-engine base `0x10 + 0x10*e`):

| Addr | Register |
|---|---|
| 0x00 | ID = `0x50450001` (RO) |
| 0x01 | STATUS: irq, FIFO flags, bridge active, running bits, pin conflict |
| 0x02 | IRQ_CLEAR (WO) |
| 0x03 / 0x04 | HOST_TX_DATA (push) / HOST_RX_DATA (read pops) |
| 0x05 / 0x06 | HOST_TX_STATUS / HOST_RX_STATUS (count, full, head) |
| 0x07 | BRIDGE_EN (4 bits) |
| 0x08..0x0B | ROUTE0..3: `[2:0]` dest, `[7]` valid |
| 0x0C / 0x0D | PIN_CLASS (19 bits) / PIN_CONFLICT sticky |
| +0x1..+0x8 | the engine config registers (same offsets as the ISA) |
| +0x9 / +0xA | engine TX_DATA (push) / RX_DATA (read pops) |
| +0xB / +0xC | engine TX_STATUS / RX_STATUS |
| +0xD / +0xE | PROG_ADDR / PROG_DATA (write, auto-increment) |
| +0xF | OUT_MAP: DATA[4:0], CLK[9:5], AUX[14:10] (31 = none) |

The loader writes `PROG_ADDR=0`, then N `PROG_DATA` words; the top
shadows the config writes for host readback. The pin resolver applies a
per-vpin owner (lowest engine index wins), flags conflicts, and supports
open-drain pins via `PIN_CLASS` (drive-low or release, external pull-up).

## 3b — bridge, toolchain, zero-host SPI↔UART demo

Bridge sources: 0..2 = engine RX FIFOs, 3 = host TX FIFO.
Bridge destinations: 0..2 = engine TX FIFOs, 3 = host RX FIFO.
The table has exactly one route per source, so two engines can never
subscribe to one source. `tools/sysgen.py` additionally refuses:

- two subscribers on one source;
- two producers on one destination (the mux has no arbitration);
- two engines driving one output vpin (one driver per pin);
- out-of-range engines/vpins, self-loops, bad bit periods.

`systems/spi_uart_bridge.sys` is the demo:

```
.engine 0 programs/uart_tx.asm
.engine 1 programs/uart_rx.asm
.bridge 3 0          # host TX -> engine 0 TX
.bridge 1 3          # engine 1 RX -> host RX
```

`tools/sysgen_selftest.py` proves the manifest path and every refusal
(a rule that cannot fail is not a rule).

The top test `test_spi_uart_zero_host_bridge` is the end-to-end demo:
the host writes three bytes over SPI into HOST_TX; the bridge feeds them
to engine 0, which transmits UART on vpin 8; a wire loopback returns the
line to engine 1's RX pin (vpin 3); engine 1 receives and the bridge
moves the bytes to HOST_RX; the host reads the identical three bytes
back over SPI. After configuration the host touches only the two end
FIFOs — the byte path is on-chip.

## 3c — USB packet chaining (removes F19)

`CODEC_CFG[9]` enables chaining. When a shift-like instruction completes
and the **next sequential instruction** is also shift-like, the successor's
first bit is driven/sampled at the completion tick: there is no FETCH/EXEC
gap, so the bit grid does not stretch. Chained kinds: `SHIFT_OUT`,
`SHIFT_IN`, `SHIFT_IO`, `SHIFT_IMM`, and `CRC_OP` append.

Two supporting changes:

- `SHIFT_IMM` now shifts from its own `imm_sh` register, leaving the OSR
  untouched. This lets `usb_tx.asm` preload the payload with `POP_TX`,
  send SYNC/PID as immediates, and still shift the payload from the OSR.
- The successor is prefetched from the flop program store (`prog[pc+1]`),
  so the hand-over is one instruction ahead. The SRAM arm (W4) will need
  a registered prefetch or a one-wait-state hand-over; recorded as F27.

Assembler admission for `.chain 1`: consecutive shift-like instructions
must use `COND=ALWAYS` and `TARGET=PC+1` (their branch fields are bypassed
by the hand-over), and a chained count must be >1.

`usb_tx.asm` is now the chained packet: `POP_TX`, `CRC_OP reset`,
`SHIFT_IMM SYNC`, `SHIFT_IMM PID`, `SHIFT_OUT payload`, `CRC_OP append`.
The CRC is reset before SYNC, so it covers SYNC+PID+payload in this
style (real USB excludes SYNC; that is a later framing increment).

Two new proofs:

- `test_usb_tx_chain_no_stretch` decodes the wire on a **fixed grid**
  (start + k·BP + BP/2) instead of the gap-tolerant segment decoder, and
  asserts every transition falls on a bit boundary. Result: 41 wire bits
  on an exact 8-cycle grid, CRC `0xB00F` (matches `binascii.crc_hqx`).
- `test_usb_rx_chain_no_dpll` uses `usb_rx_chain.asm` with the DPLL
  **off**; the 24+16 receive still verifies, which is only possible if
  the hand-over keeps the sample grid.

## What the process genuinely found (continuing the numbering)

- **F23 — the SPI CS edge detector was inverted.** The synchronizer's
  rise/fall formulas were swapped for CS, so `cs_fall` never fired and
  the slave stayed in S_IDLE; the first ID read returned zero. Found by
  the top ID test. Fix: `cs_fall = ~cs_s[1] & cs_s[2]`.
  **Criticality: CRITICAL** — the host bus is otherwise dead.
- **F24 — SHIFT_IMM must preserve the OSR.** The old implementation used
  the OSR to hold the remaining seven immediate bits, which clobbers a
  payload preloaded for a chained packet. Introduced `imm_sh` (the OSR is
  untouched). **Criticality: CRITICAL for packet TX.**
- **F25 — an uninitialized FIFO head leaked X through MISO.** Reading
  `RX_STATUS` when the FIFO was empty returned the memory head (X); the
  SPI slave latched it and shifted X onto MISO, breaking the bus. Status
  reads now gate the head with the count. **Criticality: HIGH** — any
  host polling of an empty FIFO would have hit it.
- **F26 — host command-byte composition (test harness).** The first
  reads passed only the address, so R/W=0 and the slave treated them as
  writes. Fixed in `spi_xfer` by composing `{R/W, A}`. A test bug, caught
  by the ID check. **Criticality: MEDIUM as a test lesson.**
- **F27 — chaining prefetches from the flop store.** The hand-over reads
  `prog[pc+1]` combinationally. The W4 SRAM arm needs a registered
  prefetch or a one-wait-state hand-over; the timing budget must include
  the macro read. **Criticality: HIGH for W4.**
- **F28 — the fixed-grid decoder's NRZI polarity was inverted (test).**
  The new check decoded transitions as 1s; the co-sim was green and the
  wire check red, which is the point of the wire check. Fixed to
  “transition = 0”. **Criticality: MEDIUM as a test lesson.**
- **F29 — route address typo in the bridge tests.** Route 1 is global
  0x09, not 0x0A (route 2); the RX bridge tests never configured the
  intended route. Fixed. **Criticality: LOW (test).**
- **F30 — the system rules are now executable.** `sysgen` refuses two
  subscribers on a source, two producers on a destination, and two
  engines on one pin; the self-test proves each refusal.
  **Criticality: HIGH as the architecture guardrail** — the mux has no
  arbitration, so these are design-time rules, not runtime recovery.
- **F31 — chaining costs 7.35k µm² of core.** Core 84.4k → 91.75k
  (+8.7%); flop-store engine 228.8k → 244.3k. The three-engine task still
  fits the 8×4 budget with SRAM macros, but the SRAM arm is now the
  gating W4 item (F27). **Criticality: HIGH for the budget.**

## Synthesis re-probe (worst corner)

| Variant | Area | Δ vs 2b |
|---|---|---|
| engine + 64-word flop store | 244,307 µm² | +15.5k |
| engine core (store removed) | 91,752 µm² | +7.35k (+8.7%) |
| three-engine top (flop stores) | 819,194 µm² | 54.0% sequential |

The top is a simulation/integration measurement, not the harden target:
the three flop stores dominate it. The ASIC replaces each with an
`RM_IHPSG13_1P_256x32` macro (W4). Core-only three engines ≈ 275k µm²
plus three macros (~90k with halos) plus the host/bridge logic — still
inside the ~1.0M µm² 8×4 tile area, with the SRAM read timing as the
open W4 question.

## What Week 4 inherits

1. SRAM program-store arm (`MEM_TYPE`-style select, registered fetch,
   macro PDN recipe) and the timing check at 60 MHz.
2. Put `pe_top` behind the Tiny Tapeout pin wrapper (`project.v`),
   update `info.yaml`, and run the harden of record + gate-level sim +
   precheck.
3. Bench witnesses: the zero-host SPI↔UART bridge is the natural first
   FPGA demo; the chained USB packet is the second.
