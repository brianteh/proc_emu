# Roadmap and design notes after `sram_vC` (`sram_g39`)

> **Status:** analysis / working reference (2026-12-17). No RTL, floorplan or
> memory change described here has been implemented or hardened yet; the
> current signed-off design is `sram_vC` / `sram_g39`.
>
> **Purpose:** collect the area, floorplan, program-size, crypto, primitive
> and research analysis from the design discussions so the next revision can
> start from numbers rather than re-deriving them.
>
> Related records: `docs/G39_HARDEN_SIGNOFF.md`, `docs/GLS_VC.md`,
> `docs/GLS_G39.md`, `docs/SRAM_VARIANT.md`, `docs/SHARED_STORE_PROPOSAL.md`,
> `docs/IHP_SRAM_INTEGRATION.md`, `docs/PRIMITIVES.md`,
> `docs/PROTOCOL_INFERENCE.md`, `docs/HOST_INTERFACE.md`, `docs/ISA.md`,
> `docs/EDGE_CAPTURE.md`, `docs/EXTERNAL_CROSSCHECK.md`.

---

## 0. Executive snapshot

- **Current hardened design:** `sram_vC`, the run tag for **`sram_g39`** under
  `/home/twj/asic/protoemu_g39/runs/sram_vC/`. It is a fresh hardening of the
  post-`sram_g38` RTL baseline (`ab84515`), not a reuse of g38.
- **What sram_vC contains beyond sram_g38:**
  - USB low-speed **D+/D− pair mode** (`CODEC_CFG[14]`, `PAIR_EN`)
  - host-visible **sticky overflow/error flags** with global `0x02` clear
  - `FIFO_DEPTH`/`HOST_DEPTH` module parameters (default still 8)
  - g39 floorplan/ECO changes (engine-2 macro top-right, post-route hold ECO)
  - zero-delay GLS: **58/58** top tests pass; 3-corner STA, DRC, LVS, XOR,
    antenna clean.
- **Area headroom in the hardened design:**
  - core `1,208,170 µm²`
  - logic + macros `712,130 µm²` = **58.94 %** (`design__instance__utilization`)
  - stdcell util **52.77 %** on non-macro area (`1,050,307 µm²`)
  - fill cells `347,664 µm²` (50,638 cells)
  - nominal unoccupied (excluding logic/macros) **496,040 µm² = 41.06 %**
  - actual outside all instances even after fill only **148,380 µm² = 12.28 %**
- **Program memory today:** three private `2P_64x32` macros (64 × 32-bit per
  engine). RTL fetch/load address slices are 6 bits; PC and branch target are
  8 bits, so straight linear expansion tops out at **256 words/engine**
  without ISA/paging changes.
- **Larger SRAM options (measured PDK LEF table, see §3):**
  - `2P_256x32_c2_bm_bist`: +43,646 µm² for one engine (mixed 256/64/64) or
    +130,938 µm² for all three (3×256); 3×256 is ~69.8 % core / ~60.3 %
    stdcell density on paper, area-plausible but tight.
  - one 256×32 is **702.83 × 136.97 µm**; it **cannot be rotated vertical**
    (702.83 > 710.64 µm die height). Use all-horizontal 2 bottom + 1 top.
  - shared `1× 512×32` is slightly smaller than 3×64 (−7,213 µm²) but needs a
    shared-store arbiter and conditional prefetch.
- **3×256 leaves limited room for new logic:** roughly **~15–45k µm²** of
  stdcell area before 62–65 % stdcell density; a full fourth engine does not
  fit, a microcode crypto program costs no area, a small accelerated crypto
  block may fit only if compact, and mixed memory (1×256 or 2×256) is the
  recommended path if real crypto hardware is required.
- **Best primitive eliminations/generalizations discovered:**
  - **`BR_BIT` → generalized `MATCH`** (use unused `MATCH IMM[7:1]` for lane/
    source select); frees opcode `0xD`; only current user is `i2c_master.asm`.
  - Reclaim many spare config/immediate bits (see §5) before deleting features.
  - Manchester TX codec and `FLAG_SYNC` are low-use / replaceable candidates,
    but any single primitive removal saves only small area; the real value is
    freeing opcode/config space or adding more general primitives.
- **Research-backed small primitives worth adding (see §6):**
  1. **SRAM table lookup (`LUT`) / table-driven parser** (P4/RMT strategy)
  2. **generalized `MATCH`/field compare** (replaces `BR_BIT`)
  3. **runtime field-length / variable count** (variable headers, TLVs)
  4. **readable timer / edge-time capture** (timed protocols, state learning)
  5. **256-record capture + ring/pretrigger/trigger** reusing engine-2 SRAM
  6. optional glitch filter / fractional bit-period / whitener
- **Research references:** P4/RMT, FSM parser processors, protocol
  reverse-engineering surveys (Netzob/PRISMA/Discoverer), and automata/model
  learning with timers; links in §8.

---

## 1. What `sram_vC` / `sram_g39` can do today

### 1.1 Identity and signoff artifacts

| Item | Value |
|---|---|
| Run tag / signoff | **`sram_vC`** = final **`sram_g39`** |
| RTL baseline | commit `ab84515` (post-`sram_g38` pair mode + sticky flags) |
| Harden workspace | `/home/twj/asic/protoemu_g39/` |
| Final run dir | `/home/twj/asic/protoemu_g39/runs/sram_vC/final/` |
| Netlist | `final/nl/tt_um_protoemu.nl.v` |
| Netlist SHA-256 | `5356e2dc26a90576793c153d54fe028e61cf2f319b4d5049d5b3d8f24fc7df6a` |
| GDS SHA-256 | `d51b92add86fdf438303dcc63624bb21f0847902d45326b8bab0fa245945d611` |
| Final metrics | `runs/sram_vC/final/metrics.json` |
| STA summary | `runs/sram_vC/97-openroad-stapostpnr/summary.rpt` |
| GLS result | **58/58 top tests pass**, zero-delay functional (`docs/GLS_VC.md`) |
| Flow result | RC=0, 2026-12-17 |

### 1.2 Signoff results (sram_g39 / sram_vC)

| Check | Result |
|---|---|
| Setup WNS slow / typ / fast | **+5.1474 / +8.0918 / +9.8377 ns**, 0 violations |
| Hold WNS slow / typ / fast | **+0.1718 / +0.1002 / +0.0370 ns**, 0 violations |
| Max slew / max cap | 0 violations all corners |
| TritonRoute DRC | 0 errors |
| KLayout DRC / XOR | 0 errors / 0 differences |
| Netgen LVS | clear (0 unmatched devices/nets/pins) |
| Antenna | 0 violating nets / 0 pins |
| Known flow warnings | 324 Magic illegal overlaps (same baseline waiver), 342 PSM power-grid warnings (same macro baseline), 1 non-critical disconnected pin, 0 critical |

Floorplan note: g39 moved engine-2's macro to top-right
`[1000.32, 600.0]` with orientation `N` (pins face down into open rows);
e0/e1 remain bottom-left and bottom-right, `FS`. Macro halos
`FP_MACRO_VERTICAL_HALO=43`, `FP_MACRO_HORIZONTAL_HALO=10`; macro
`EXTEND_STRIPES_SRAM_ARRAY_EVERY_OTHER=true`; shared store not used.
Post-GRT repair: 3 `inv_1→inv_2` upsizes, 82 low-slew buffers, 167 delay
cells on 111 endpoints; final pre-route cell count 46,035, cell area
711,372.58 µm². A post-route ECO cell `eco_hold_fix4644` fixes the one fast
hold path.

### 1.3 Functional capabilities

#### Core architecture

- **3 isolated microcoded engines** (`u_e0`, `u_e1`, `u_e2`), each with:
  - private **64×32 two-port SRAM** program store (current design)
  - 64-word 32-bit program capacity
  - own PC/state, configuration registers, TX/RX FIFOs, pin map
- Fetch pipeline: `S_FETCH → S_FETCH2 → S_EXEC` (synchronous SRAM adds one
  fetch stage; golden model matches it).
- Packet **chaining**: `prog[pc+1]` read in `S_FETCH2`, `prog[pc+2]` prefetched
  in `pf_next` for no-grid-stretch chained packets.
- ISA: 32-bit fixed instructions, 16 opcodes, 8-bit TARGET, 8-bit IMM,
  5-bit COND, 7-bit side-set.
- Configurable per engine: `BIT_PERIOD`, `CODEC_CFG`, CRC engine (1–32 bits,
  arbitrary poly, reflected/non-reflected, init/residue/feed),
  `MATCH_CFG`, `IN_MAP`/`OUT_MAP`, `ENG_CTRL` (start/halt/clear FIFOs).

#### Protocol support (all firmware `.asm`)

| Protocol | Programs / features |
|---|---|
| **UART** | TX/RX 8N1, flow-control/ready variants (`uart_tx_rdy`), pacing |
| **SPI** | master modes 0–3, slave modes 0–3, full-duplex `spi_slave_io`, paced/ready masters |
| **I²C** | master open-drain write/read with clock stretch |
| **USB low-speed** | single-line NRZI/stuffer/CRC TX/RX (`usb_tx`, `usb_rx`, `usb_rx_chain`) and **D+/D− pair mode** (`usb_tx_pair.asm`, J/K/SE0 EOP, open-drain D−); external sigrok `usb_signalling` decode passes |
| **Made-up / custom** | S5 sync, async 8N2, external clock, arbitrary microcode |
| **CPU byte port** | SPI mode-0 slave program with READY/OVR, full duplex, ~395 kB/s measured; async two-engine UART variant |
| **Manchester** | fixed Manchester-TX codec probe (`manchester_pair.asm`); no Manchester RX |
| **Line coding / framing assists** | NRZ/NRZI/Manchester-TX, USB/CAN-style bit stuffing with programmable threshold, DPLL, CRC-32/reflected, MATCH, loops, flags, IRQ/halt |
| **Not a USB device stack** | no reset/SETUP/ACK/NAK/endpoints; no CAN/Ethernet fixed controllers |

#### Host interface and data movement

- Host SPI slave: 5-byte transactions, 7-bit address (`{R/W, addr}` + 4 data
  bytes); `SCLK < clk/4`; CS high between transactions; 3-flop synchroniser.
- Global registers `0x00–0x0F`:
  - `0x00` ID = `0x50450001`
  - `0x01` STATUS: irq, host TX/RX non-empty, bridge active, run0..2,
    pin_conflict
  - `0x02` IRQ_CLEAR/STICKY_CLR (any data clears host IRQ, overflow flags and
    engine error stickies; does **not** empty FIFOs)
  - `0x03/0x04` host TX push / host RX pop
  - `0x05` HOST_TX_STATUS + `[6]` `HOST_TX_OVR`
  - `0x06` HOST_RX_STATUS
  - `0x07` BRIDGE_EN; `0x08..0x0B` ROUTE0..3
  - `0x0C` PIN_CLASS (19 bits, open-drain); `0x0D` PIN_CONFLICT
  - `0x0E` BRIDGE_EN readback `[3:0]` + sticky summary:
    `[4] HOST_TX_OVR`, `[10:8] ENG_RX_OVR0..2`, `[13:11] ENG_TX_OVR0..2`,
    `[16:14] ENG_TIMEOUT0..2`, `[19:17] ENG_CONFIG0..2`,
    `[22:20] ENG_STUFF0..2`, `[25:23] ENG_CRCERR0..2`
  - `0x0F` CAP_CTRL write / CAP_STATUS read
- Per engine `base = 0x10 + 0x10*e`:
  - `+0x0..+0x8` config registers (`CRC_HI`, `IN_MAP`, `MATCH_CFG`,
    `BIT_PERIOD`, `CODEC_CFG`, `CRC_POLY`, `CRC_CTRL`, `ENG_CTRL`,
    `CRC_RESID`)
  - `+0x9` TX_DATA push; `+0xA` RX_DATA pop
  - `+0xB` TX_STATUS (count `[5:1]`, full `[0]`, sticky `tx_ovr` `[6]`)
  - `+0xC` RX_STATUS (head `[15:8]`, count `[5:1]`, full `[0]`, sticky
    `[16]` rx_ovr, `[17]` timeout, `[18]` config, `[19]` stuff,
    `[20]` crcerr)
  - `+0xD` PROG_ADDR; `+0xE` PROG_DATA write auto-increment (engine-2 read is
    CAP_DATA); `+0xF` OUT_MAP
- FIFOs: 8-byte engine TX/RX and 8-byte host TX/RX (defaults; RTL has
  `FIFO_DEPTH`/`HOST_DEPTH` parameters in `pe_top`).
- **4×4 bridge:** sources 0–2 engine RX FIFOs + 3 host TX; destinations 0–2
  engine TX FIFOs + 3 host RX; one route per source, one destination per
  route; combinational same-cycle pop/push; buffer-then-drop (no wire
  backpressure); runtime `BRIDGE_EN`/`ROUTE0..3`.
- Sticky overflow/error flags visible; 0x02 clears them without altering FIFO
  contents; engine FIFO clear is `ENG_CTRL[2]`.

#### Pins

- Tiny Tapeout 24 digital pins: host SPI (`ui_in[2:0]`, MISO `uo_out[0]`,
  IRQ `uo_out[1]`), 19 engine vpins:
  - 5 input-only vpins `0..4` (`ui_in[7:3]`)
  - 8 bidirectional vpins `5..12` (`uio[7:0]`), per-pin open-drain via
    `PIN_CLASS`
  - 6 output-only vpins `13..18` (`uo_out[7:2]`)
- Each engine has `DATA`/`CLK`/`AUX` drive slots and `DIN`/`CIN`/`AIN` input
  maps; no direct host pin access; pin conflict sticky.

#### Edge capture and host-side protocol inference (current limits)

- Engine 2 (`CAPTURE=1`) reuses its **64×32** SRAM as a **64-record
  stop-on-full** capture ring while halted:
  - word = `{cycle[15:0], vpin_sync[15:0]}` on vpins 0–15
  - global `0x0F` write `CAP_CTRL` (`[0]` arm, `[1]` clear, `[2]` stop);
    read `CAP_STATUS` (`[6:0]` count, `[7]` full, `[8]` overrun, `[9]` armed)
  - engine-2 `+0x0E` read returns capture data and advances read pointer
  - writes stop at 64 (`cap_wptr < 7'd64`); arm blocks start; program loads
    are blocked while armed by the port-B mux; capture overwrites the low
    program words from address 0; no wraparound/pretrigger/trigger.
- Host-side `tools/capture_infer.py` (no on-chip inference):
  - raw 64-word dump parsing, `CAP_STATUS` masking, unknown-clock handling
    (cycle timestamps authoritative; optional `--clock-hz`)
  - infers UART (5–9 data bits, parity, stop bits, polarity, LSB/MSB), SPI
    modes 0–3, NRZI, USB-stuffed NRZI, Manchester
  - multiple-capture consensus, jitter tolerance, `--selftest`
  - outputs JSON model, ISA config hints, `.sys` emission, VCD for sigrok
  - `docs/PROTOCOL_INFERENCE.md`; 5 real-capture inference tests in
    `test_capture.py`.

### 1.4 Verification snapshot (current tree, 2026-12-17)

| Layer | Current result |
|---|---|
| Engine cocotb | **47/47** Icarus and Verilator |
| Chip-top cocotb | **58/58** Icarus and Verilator |
| rustdv UVM-analog | **4/4** test components, **85** scoreboarded transactions |
| Marlin stress | **7/7** tests (4,932 randomized cases + 19 sticky checks + 2 smoke) |
| SymbiYosys formal | **4/4** (`capture`, `fifo`, `config_crc`, `bridge`) |
| Mutation | **35/35** killed across 7 scripts |
| Testbench audit | static audit + selftest pass (`docs/TESTBENCH_QUALIFICATION.md`) |
| Verilator lint | passes; 22 BLKSEQ, 6 UNUSEDSIGNAL, 1 UNUSEDPARAM |
| External sigrok USB-LS | `SIGROK_USB_SIGNALLING_PASS` via `tools/verify/run_sigrok_usb.sh` |
| GLS (sram_vC) | 58/58 zero-delay functional tests on the final netlist |

`sigrok` note: `tools/verify/run_sigrok_usb.sh` runs only
`test_usb_tx_pair_pins_and_open_drain` on Icarus, extracts the scalar
`usb_dp`/`usb_dm` probes in `verif/top/tb_top.v` (old libsigrok VCD importer
accepts only 1-bit channels), rescales the 80 ns simulation bit
(12.5 Mbit/s) by 25/3 to the 1.5 Mbit/s low-speed rate, runs
`sigrok-cli 0.7.2 usb_signalling`, and verifies SOP + 41 wire bits (40 data +
1 stuff bit) + EOP, SYNC=0x01, PID=0x03, DATA=0xFF, CRC16=0xB00F against
`binascii.crc_hqx`. The packaged libsigrokdecode 0.5.3 `usb_packet` decoder
raises an API signature `TypeError`, so the check uses the `usb_signalling`
annotations rather than the `usb_packet` stack.

---

## 2. Area and headroom in `sram_vC`

Exact values from
`/home/twj/asic/protoemu_g39/runs/sram_vC/final/metrics.json`:

| Metric | Value |
|---|---:|
| Die area `design__die__area` | 1,225,260 µm² |
| Core area `design__core__area` | **1,208,170 µm²** |
| Standard-cell area | **554,267 µm²** (46,169 cells) |
| Macro area (3 × 52,621) | **157,863 µm²** (3 macros) |
| Logic + macros | **712,130 µm²** |
| `design__instance__utilization` | **0.589427 = 58.94 %** |
| `design__instance__utilization__stdcell` | **0.527717 = 52.77 %** |
| Fill cells | **347,664 µm²** (50,638 cells) |
| All instance area incl. fill | **1,059,790 µm²** |
| Nominal area not logic/macros | **496,040 µm² = 41.06 %** |
| Outside all instances after fill | **148,380 µm² = 12.28 %** |
| GPL placed area | 700,362 µm² |
| Final pre-route cell count/area | 46,035 / 711,372.58 µm² |
| Buffer/inverter/clock/etc. area | buffers 98,122.8 µm²; timing repair 15,482.3; clock buffers 14,163.2; sequential 155,588; combinational 240,638 |
| GRT final total congestion | **0/0/0**; resource 784,115, demand 313,574 = **40.06 %** |
| GRT by layer | Metal2 50.42 %, Metal3 55.84 %, Metal4 8.76 %, TopMetal1 28.26 % |
| Routed wirelength / vias | 2,406,233 µm / 328,473 vias |
| Power | 20.57 mW total (17.49 mW internal, 3.05 mW switching) |

Interpretation:

- The **41.06 % nominal unoccupied** number includes distributed whitespace,
  fill cells and blocked/halo/power/routing regions; **fill cells will move**
  if logic is added, but the routable std-cell density is already 52.77 % and
  the design has only 12.28 % outside *any* instance even after fill.
- Routing headroom exists (total GRT 40 %, Metal3 ~56 %), but the macro pin
  faces and `sram_vC` hold margin (+0.0370 ns fast) are the real constraints.
- Any RTL change invalidates the harden; batch primitive/RTL changes into one
  revision and re-run GLS/STA/DRC/LVS/XOR/antenna.

---

## 3. Program-memory expansion (`64 → 256` words per engine)

### 3.1 Current limits in the RTL

- `pe_engine`:
  - `pc` is **8 bits**, branch `TARGET` field is **8 bits**
  - program store addressing uses **6 bits**: `a_addr = pc[5:0]`,
    `b_addr`, `pf_addr[5:0]`, `prog_waddr[5:0]`, `cap_rptr[5:0]`,
    `cap_wptr[5:0]`, `pc[5:0] + 1/2`
  - host `PROG_ADDR` shadow is **8 bits** (`pa0/1/2`), but store write uses
    `prog_waddr[5:0]`
- Therefore:
  - **64 words today** because of the 6-bit store address slices
  - **256 words/engine is the maximum linear program without ISA/paging
    changes** because PC and target are 8 bits
  - **>256 words/engine** requires a bank/page register, wider/relative branch
    fields, or another ISA revision; a larger SRAM alone does not address
    it.
- Shipped programs are well under 64 words today (largest `cpu_port.asm` 54;
  `spi_slave_io.asm` 52; `usb_tx_pair.asm` 12). 64 words only limits larger
  future stacks (full USB device, complex protocol state machines).

RTL changes required for a 256-word private store:

1. New 256×32 SRAM wrapper/macro (see below), including BIST tie-offs and
   `A_DLY`/`B_DLY`.
2. Widen `a_addr`, `b_addr`, `pf_addr`, `prog_waddr` slice and prefetch
   arithmetic from 6 to 8 bits; check PC wrap at 256; chain prefetch
   `pc+1`/`pc+2`; host `PROG_ADDR` already 8 bits.
3. Update `tools/golden.py` and tests for 256-word fetch/chain/host load.
4. Capture: engine 2 currently captures only the low 64 words; keep that or
   add a capture base offset/expanded capture as a separate feature.

### 3.2 Available dual-port macros (PDK analysis table)

From `docs/SHARED_STORE_PROPOSAL.md` §3 (measured from PDK LEFs):

| Macro | Size (µm) | Area (µm²) | Signal pins | Active non-BIST | Faces |
|---|---:|---:|---:|---:|---:|
| `2P_64x32_c2` (current ×3) | 702.83 × 74.87 each | **52,621** each / 157,863 total | 450 | 450 | 3 |
| `2P_256x32_c2_bm_bist` | 702.83 × 136.97 | **96,267** | 372 | **218** (+154 BIST) | 1 |
| `2P_512x32_c2_bm_bist` | 685.49 × 219.77 | **150,650** | 376 | 220 | 1 |
| `2P_1024x32_c2_bm_bist` | 685.49 × 385.37 | **264,167** | 380 | 222 | 1 |

Notes:
- 256/512/1024 exist only as `_bm_bist` variants; 154 BIST pins are tied off
  (tie cells/routing), and `A_DLY`/`B_DLY` tied high.
- All have functional **2 ports (A and B)** like the current macro. A private
  256×32 per engine keeps the same bandwidth pattern: port A fetch ≤ 1/3
  access/cycle, port B host load + chain prefetch ≤ 2/3 at peak; no shared
  arbitration problem. The 2× port-B problem in `SHARED_STORE_PROPOSAL.md`
  applies only when **one** 256×32 is shared by all three engines.
- **Address width:** 256×32 has 8-bit addresses per port; 32-bit data.

### 3.3 Memory configuration comparison (first-order, logic unchanged)

Baseline g39: stdcells 554,267 µm²; macros 157,863 µm²; core 1,208,170.
`Estimated total = 712,130 + Δmacro`; `util = total / 1,208,170`;
`stdcell density = 554,267 / (core − macro area)` (same definition as
`utilization__stdcell=0.527717`).

| Configuration | Macro area (µm²) | Δ vs current | Est. total (µm²) | Est. core util | Non-macro area (µm²) | Base stdcell density | Nominal free (µm²) |
|---|---:|---:|---:|---:|---:|---:|---:|
| **Current 3×64×32 (`sram_vC`)** | 157,863 | — | 712,130 | **58.94 %** | 1,050,307 | **52.77 %** | 496,040 |
| **1×256×32 + 2×64×32** | 201,509 | **+43,646** | 755,776 | **62.56 %** | 1,006,661 | **55.06 %** | 452,394 |
| **2×256×32 + 1×64×32** | 245,155 | +87,292 | 799,422 | **66.17 %** | 963,015 | **57.55 %** | 408,748 |
| **3×256×32** | 288,801 | **+130,938** | 843,068 | **69.78 %** | 919,369 | **60.29 %** | 365,102 |
| Shared 1×512×32 | 150,650 | −7,213 | 704,917 | 58.35 % | 1,057,520 | 52.41 % | 503,253 |
| Shared 1×1024×32 | 264,167 | +106,304 | 818,434 | 67.74 % | 944,003 | 58.71 % | 389,736 |
| 3×512×32 | 451,950 | +294,087 | 1,006,217 | 83.28 % | 756,220 | 73.29 % | 201,953 |
| 3×1024×32 | 792,501 | +634,638 | 1,346,768 | **111.47 %** | impossible | >100 % | impossible |

These exclude address-widening logic, BIST tie-offs, hold/slew ECO, halo and
corridor row loss. 3×512 is too dense; 3×1024 impossible.

### 3.4 What fits in the 3×256 standard-cell budget?

With 3×256×32 macros, non-macro area = 919,369 µm² and base stdcell density
= 60.29 % before any new logic. Optimistic upper bound for added std-cell
area:

| Density ceiling | Added std-cell area (µm²) | Total core util after |
|---:|---:|---:|
| 60 % | already exceeded (base 60.29 %) | 69.78 % |
| 62 % | ~15,742 | ~71.1 % |
| 65 % | ~43,323 | ~73.4 % |
| 68 % | ~70,904 | ~75.6 % |
| 70 % | ~89,291 | ~77.2 % |

So 3×256 leaves room for **a small-to-medium block (tens of kµm² at most)**
but not a large dedicated accelerator and definitely not a fourth
microcoded engine.

### 3.5 3×256 floorplan geometry

Die/core box: **1,724.16 × 710.64 µm** (die area 1,225,260; core
1,208,170). Current g39 64×32 floorplan: e0/e1 bottom-left/right at
`[20.16, 20.16]` / `[1000.32, 20.16]`, `FS`; e2 top-right
`[1000.32, 600.0]`, `N`; current macro band ends at y=674.87, leaving ~35.8
µm top margin.

#### Vertical 256×32 does **not** fit

- 256×32 rotated 90° = **136.97 × 702.83 µm**.
- Tile height is **710.64 µm**; 702.83 leaves **7.81 µm total** top+bottom even
  at zero placement margin.
- At current `y=20.16`, top edge = 722.99 µm, **12.35 µm outside die**; no
  room for PDN/halo/corridor, and the 372-pin face would run vertically.
- No 702.83/685.49-long macro should be rotated vertical in this tile.

#### Recommended: all three horizontal

256×32 horizontal = **702.83 × 136.97 µm** (same width, +62.10 µm taller than
64×32). Two practical arrangements:

**Option H1 — two bottom + one top-right (minimal PDN change)**

| Macro | Position (µm) | Orient. | Footprint |
|---|---|---|---|
| e0 | `[20.16, 20.16]` | `FS` (pins up) | x 20.16–722.99, y 20.16–157.13 |
| e1 | `[1000.32, 20.16]` | `FS` | x 1000.32–1703.15, y 20.16–157.13 |
| e2 | `[1000.32, ~537.0]` | `N` (pins down) | x 1000.32–1703.15, y ~537–674 |

- top edge `537 + 136.97 = 673.97`, same ~36.7 µm top margin as before;
- open vertical cell area between top and bottom faces **~380 µm**;
- existing bottom-left/right x gap 277 µm remains as route channel;
- keeps existing two macro x-columns (20.16, 1000.32), least PDN churn.

**Option H2 — two bottom + one top-middle**

| Macro | Position (µm) | Orient. |
|---|---|---|
| e0 | `[20.16, 20.16]` | `FS` |
| e1 | `[1000.32, 20.16]` | `FS` |
| e2 | `[~510.72, ~537.1]` | `N` |

- centered width: `(1724.16 − 702.83)/2 ≈ 510.66`, snapped to 0.48 µm grid →
  `510.72`;
- top edge `~674.1`, same top margin;
- top face sees open rows down to bottom row (~380 µm), still large;
- **adds a third macro x-column** for PDN stripe/column alignment; requires
  `odb_stripes`/PDN work vs H1.

Variant: one bottom + two top also geometrically possible, but two bottom
makes balanced facing corridors and uses the existing PDN x positions.

#### Routing/pin-face implications

- Each 256×32 face has **372 total pins** (218 active + 154 BIST tie-off)
  versus 150 on current 64×32; tie-off cells and active escape need
  corridors. H1/H2 provide ~380 µm vertical face corridor, which is generous;
  expect local congestion/tie-cell load near faces.
- Standard-cell density rises to ~60.3 % before new logic; halos (43/10) and
  face corridors remove additional row sites, so real placement density is
  tighter than the denominator suggests.
- All floorplan coordinates are **unrouted proposals**; must be tested by
  full harden (GRT, DRT, antenna, STA, LVS/DRC/XOR, GLS).

### 3.6 Mixed one-256 / two-64 and capture sharing

If one 256×32 macro is used and two engines remain 64×32:

- **Only the engine whose private store is 256×32** gets 256-word programs;
  the other two stay at 64 words. There is no cross-engine program-fetch bus.
- **Capture is hardwired to engine 2** (`u_e2` `.CAPTURE(1)`). To use the 256
  for both a 256-word program and capture, the 256 macro must be on engine 2.
  Otherwise engine 2 capture remains its own 64×32 store (64 records).
- Capture and program **share the same words**, not separate banks. Current
  capture writes from **address 0** up to 64 records, overwriting program words
  0..63; program loads are blocked while capture is armed. After capture the
  program must be reloaded unless capture is moved to a non-overlapping base.
- A capture **base offset** would allow e.g. program 0..191 (192 words) +
  capture 192..255 (64 records) simultaneously; engine 2 program capacity
  would then be 192 while capture is used, or 256 when capture is unused and
  reloaded after capture. This offset is not implemented.
- Idle-SRAM borrowing by another engine is **not supported** and would be a
  shared-store/cross-engine-program architecture, not a simple macro swap.

### 3.7 Shared-store option (for reference)

`docs/SHARED_STORE_PROPOSAL.md` proposes:
- one shared `2P_256x32_c2_bm_bist` for all three engines (or 512×32 for more
  words), address `{engine, window}`; 256×32 saves 61,596 µm² and 2 pin faces
  but gives only 64 words/engine if symmetric (or requires asymmetric 128/64/64
  windows).
- Port bandwidth: at peak 3 engines × (A 1/3) = **1.0 A access/cycle** (exact
  capacity), and 3 × 2/3 B = **2.0 B accesses/cycle** vs 1 B port = 2×
  oversubscribed. Fix requires conditional `pc+2` lookahead, per-engine
  instruction buffer/arbitration, golden-model arbiter, window isolation and
  new tests; BIST tie-offs and one dense face also cost.
- Shared `1× 512×32` is nearly the same macro area as current 3×64 (−7,213
  µm²) and could allocate e.g. **128/128/256** or **128 each + 128 spare**
  (512 total), but requires the same shared-store redesign and port arbitration.
- Not implemented; lower priority than private 1×/2×/3×256 experiment.

---

## 4. Encryption engine / additional logic budget

Question: after 3×256×32, is there room for a programmable encryption engine
or anything else?

Three interpretations:

| Approach | Extra area | Feasibility after 3×256 |
|---|---|---:|
| **Encryption in microcode on existing engines** | 0 hardware; uses 256-word program store | **Yes**; limited throughput (bit/byte ISA, 3-cycle fetch); good for tiny ciphers/custom transforms |
| **Small dedicated crypto block** sharing host/FIFO/register interface | Only tens of kµm² available at 62–65 % stdcell density (see §3.4); ~15k µm² per 300 flops at ~49 µm²/flop before S-boxes/rounds/control | **Maybe only if very compact**; 128/256-bit state+key alone ~15–25k µm² in flops; full AES-class datapath likely tight/exceeds comfortable budget |
| **Fourth microcoded `pe_engine` slice** | ~102,000 µm² logic (`CAPTURE=0` core) + 52,621 µm² (64×32 macro) or 96,267 (256×32) | **No, not comfortably** with 3×256: total ~998k µm² = **82.6 % core**, stdcell ~75.7 %; plus 5th bridge source/route and extra hold/ECO |

Recommendation if crypto is a real requirement:

- **Do not** lock in 3×256; use a mixed memory config:
  - **1×256 + 2×64:** 62.56 % core, 55.06 % stdcell density; ~50k µm² extra
    stdcell area before 60 % density, ~100k before 65 %.
  - **2×256 + 1×64:** 66.17 % core, 57.55 % stdcell density; ~24k µm² before
    60 %, ~72k before 65 %.
  - Or keep 3×64 and spend current ~496k nominal free area / 75k–128k stdcell
    density headroom on the accelerator (accept 64-word programs).
- Alternatively **shared 1×512×32** at ~58.35 % core leaves the most logic
  room but requires shared-store arbitration.
- Put crypto only in existing microcode if performance requirement is modest;
  otherwise synthesize the specific block first and decide memory config from
  its actual area.

Flop cost reference: g39 sequential area 155,588 µm² / 3,176 sequential cells
≈ **49 µm² per sequential cell average**; a 128-bit cipher state+key+control
(~300 flops) ≈ 15k µm² before combinational rounds/S-boxes/interface.

---

## 5. Primitives: elimination, replacement and free bits

### 5.1 Current primitive inventory

- 16 opcodes (all assigned):
  `NOP_DLY`, `WAIT_COND`, `SET_PINS`, `SHIFT_OUT`, `SHIFT_IN`, `SHIFT_IO`,
  `SHIFT_IMM`, `POP_TX`, `PUSH_RX`, `CRC_OP`, `MATCH`, `LOAD_CNT`,
  `DEC_JNZ`, `BR_BIT`, `FLAG_SYNC`, `HALT_IRQ`.
- Current usage counts across `programs/*.asm` (2026-12-17):
  - NOP_DLY 95 (38 files), WAIT_COND 21 (9), SET_PINS 19 (5),
    SHIFT_OUT 27 (12), SHIFT_IN 69 (19), SHIFT_IO 7 (7), SHIFT_IMM 33 (6),
    POP_TX 10 (10), PUSH_RX 26 (24), CRC_OP 15 (8), MATCH 1 (match_probe),
    LOAD_CNT 7 (7 SPI mode programs), DEC_JNZ 7 (7 SPI mode programs),
    BR_BIT 3 (1 file: i2c_master), FLAG_SYNC 4 (1 file: misc_probe),
    HALT_IRQ 10 (10).
- CRC engine already general (1–32-bit, arbitrary 32-bit poly, reflected
  direction, init 0/all-ones, programmable residue, append/verify).
- `MATCH` general byte0 masked compare; `BR_BIT` tests any bit 0..31 of
  ISR/OSR; `LOAD_CNT`/`DEC_JNZ` now load-bearing for SPI mode 1–3 programs;
  `FLAG_SYNC` only misc probe; threshold stuffer configurable.

### 5.2 Elimination / replacement candidates

| Primitive | State / use | Generalization / replacement | What it frees | Risk |
|---|---|---|---|---|
| **`BR_BIT` (0xD)** | Only `i2c_master.asm` 3× (`ISR[0]==1` ACK/NAK) | **Generalize `MATCH`**: use unused `MATCH IMM[7:1]` to select byte lane/source across ISR/OSR; `MATCH_CFG` mask bit selects any bit. `i2c_master` becomes `MATCH` + `MATCH_CFG=0x0101`. | **One opcode (0xD)** + 32-bit bit-select mux/decode | Low; `BR_BIT`/i2c tests/board config update; verify no test needs bit >7; lane select covers all 32 bits. |
| **Manchester-TX codec (`CODEC_CFG[1:0]=2`)** | Only `manchester_pair.asm` test probe; no production protocol | **Table/LUT symbol generator** (PWM/PPM/Miller/Manchester) or microcode side-set bit-banging | Codec mode 2, `man_bit`, `mid_active`, 16-bit `mid_dly`, mid-tick branch | Medium: symbol table needs opcode (0xD available via BR_BIT) + table storage/mux; removing without replacement loses capability; software Manchester slower. |
| **`FLAG_SYNC` (0xE) + 8 flags** | Only `misc_probe.asm`; no production | Low-use general state primitive. Retire if opcode needed; or fold wait modes into spare `WAIT_COND` conditions `0x16–0x1F` + a small general register/ALU; or keep | 1 opcode, 8 flag flops, `S_WAIT_FLAG` state | Medium: loses convenient program state; test/ISA update. |
| **`CRC_OP` pause/resume mode 3** | No program/test uses mode 3; bits `IMM[7:2]` unused | Reclaim mode/immediate bits for CRC seed load or other CRC op | One mode + 6 IMM bits (no opcode) | Low. |
| **Stuff mode 3 / auto-clock bit 7** | Codec stuff `[3:2]=3` functionally off; `cd_autock = |codec_cfg[7:6]` so bit7 duplicates bit6 | Collapse auto-clock to one bit; use bit 7 + mode 3 for generic run-length stuff rule (count ones/zeros/equal, insert 0/1/complement, threshold) | Free config bit; more general stuffing | Low-medium; config/test updates. |
| **PAIR_EN** | tiny complementary output on CLK; general-ish | Keep; already a general “complement DATA slot” control; not worth eliminating | — | — |
| **`LOAD_CNT`/`DEC_JNZ`** | used by 7 SPI programs | Keep; general loop primitive | — | Don’t remove |
| **Symbol table ROM (separate)** | rejected previously: ~600 bits ROM/mux + no free opcode | Use **program-SRAM table + LUT opcode** (see §6) instead of separate ROM; if BR_BIT freed, opcode exists | — | Table shares 256-word program space; routing/read arbitration |

### 5.3 Existing free/redundant bits (harvest before deleting features)

| Location | Free / redundant |
|---|---|
| `MATCH` immediate | `IMM[7:1]` unused → byte/lane/source select; directly subsumes `BR_BIT` |
| Side-set field | bit 6 `REBASE` is a legacy encoded no-op in every instruction |
| `CODEC_CFG` | `[15]` reserved; `[7]` duplicate of auto-clock; `[1:0]=3` reserved; `[3:2]=3` unused/off |
| `CRC_CTRL` | `[15:9]` ignored |
| `CRC_OP` | `IMM[7:2]` unused |
| `SET_PINS` | `IMM[7:6]` unused |
| `FLAG_SYNC` | `IMM[7:5]` unused |
| `WAIT_COND` | condition codes `0x16–0x1F` (10 codes) unused |
| `IN_MAP` / `OUT_MAP` | bit 15 unused |
| `ENG_CTRL` | `[7:3]` unused |
| `CAP_STATUS`/`0x0F` read | bits [31:10] free; `CAP_CTRL` write bits [7:3] free |
| Host status/flags | various upper bits free (`0x06` bits [31:16], etc.) |

### 5.4 Opcode-merging options (ISA encoding revision, not needed for small additions)

- **Merge `SHIFT_OUT`/`SHIFT_IN`/`SHIFT_IO`** into one `SHIFT` opcode using
  unused `IMM[7:6]` for direction (count fits `IMM[5:0]`, 0⇒32). Frees **2
  opcode values**; `SHIFT_IMM` stays separate (IMM is literal byte). Requires
  reassembling all programs, updating RTL/golden/chain admissions/tests; `.asm`
  mnemonics can stay.
- **Merge `POP_TX`/`PUSH_RX`** into one FIFO op with direction/mode bits in
  their unused IMM bits; frees **1 opcode**; same datapath.
- **`SET_PINS` + side-sets** not cleanly mergeable: side-sets lack explicit
  DATA/CLK release (only AUX `Z`), and 7-bit side-set space is only 7 bits;
  keep `SET_PINS`.
- A **general register/ALU** opcode could subsume `FLAG_SYNC`/`LOAD_CNT`/
  `DEC_JNZ`/`BR_BIT`, but is a larger ISA redesign than a single elimination.

### 5.5 Area reality of primitive removal

Removing small primitives saves very little area relative to the memory
problem. Measured reference deltas: `stuff_thr` +360 µm²; edge capture
+5,428.5 µm²; CRC net +12,825 µm². Removing `BR_BIT`/Manchester/`FLAG_SYNC`
likely saves at most a few thousand µm² — not enough to fund 3×256
(+130,938 µm²) or a real crypto block. The value is **opcode/config space and
generality**. Batch any such changes with the next RTL/harden revision.

---

## 6. Research-backed small primitives for unknown complex protocols

All assume **3×256×32 private SRAMs** and must fit in the remaining ~15–45k
µm² stdcell headroom; prioritize small additions and batch them.

### 6.1 Research strategies and translation to this chip

| Research thread | Key idea | Chip strategy |
|---|---|---|
| **RMT / P4** — Bosshart et al., SIGCOMM 2013 & CCR 2014 | Protocol-independent parser = state machine + host-written tables; fields/actions are data; parser graph separates protocol structure from fixed datapath | **SRAM table lookup (`LUT`)**: host loads table words alongside program; parser transitions, symbol maps, dispatch/action tables become data. Also generalize `MATCH` to any byte lane/bitfield. |
| **FSM / custom parser processors** — Graham 2014; “A custom processor for protocol-independent packet parsing”; PrismParser 2024 | Parser as FSM/DAG; variable header lengths computed from received fields; table/graph-driven | **Runtime field-length / variable count** (load shift/loop count from ISR/OSR byte), plus LUT table dispatch. |
| **Protocol reverse engineering** — Kleber 2018 survey; Computer Communications 2021/22 survey; Wiley 2018 survey; Netzob; PRISMA; Discoverer | Passive/active inference needs message traces, multiple captures, field/format inference, state-machine inference; richer captures improve results | **256-record capture in engine-2 SRAM**, configurable base/depth, ring/pretrigger/trigger; host `capture_infer.py` already infers UART/SPI/NRZI/stuffed-NRZI/Manchester; deeper capture feeds format/state inference. |
| **Automata / model learning** — Vaandrager et al. CACM 2022; Active Learning of EFSMs 2012; timed Mealy learning 2024; StateInspector 2021 | Unknown protocols learned via queries/observations; real protocols are **timed**; timers and output traces matter | **Readable free-running cycle timer + edge-time latch/compare**; spare `WAIT_COND` condition codes for timer/timeout; deterministic microcode already allows query/response. |
| **Programmable I/O / tiny state machines** (engineering example: RP2040 PIO; not a paper) | Tiny deterministic state machines + shift registers + side-set + FIFOs + clock dividers handle many protocols | Confirms current architecture direction (shift/side-set/FIFO/DPLL/auto-clock); remaining gaps are tables, variable length, timing/capture depth. |

### 6.2 Recommended primitives (ranked)

#### P0 — `LUT` / SRAM table lookup + generalized `MATCH`

**LUT**:
- Store tables in spare words of each engine’s 256×32 program SRAM (e.g.,
  fixed table region or configurable `TABLE_BASE` in a config register; host
  loads via existing `PROG_ADDR`/`PROG_DATA`).
- New instruction (opcode from `BR_BIT` fold or merged shifts): read 32-bit
  entry at `base + index`, where `index` is an 8-bit `ISR`/`OSR` byte or
  `LOOP_CNT`; write result to `OSR` or a small result register; one/two cycle
  fetch/table read. Must arbitrate table read with program fetch/chain
  prefetch (port A extra cycle or port B when not chaining/loading).
- Uses: parser state/action tables, host-generated dispatch for inferred
  protocols, symbol/PWM/PPM/Manchester line-code tables, byte/bit mapping,
  escaping tables, CRC/GF/S-box tables, protocol translation tables.
- Area: no new SRAM; address mux + 32-bit result latch/mux + control,
  roughly low single-digit kµm² per engine plus arbitration logic; fits if
  batched and measured. Code/table share 256 words.

**Generalized `MATCH`**:
- Use `IMM[7:1]` for byte lane + ISR/OSR source; `MATCH_CFG` 8-bit
  mask/pattern gives any bit/field compare on a 32-bit register.
- Replace `i2c_master` `BR_BIT ... 0x60` with `MATCH` + `MATCH_CFG=0x0101`;
  frees opcode `0xD` for `LUT`/new primitive. Near-zero area, high value for
  sync words, TLV/types/lengths, ACK/NAK, headers.

#### P1 — Runtime field length / variable-count shift

- Allow shift or loop count to come from a received byte (`ISR`/`OSR`) rather
  than an immediate; e.g., `LOAD_CNT` source select or `SHIFT` count source
  using unused `IMM[7:6]` or a new opcode.
- Unlocks length-prefixed frames, TLV, variable header lengths, padding and
  arbitrary payload lengths without bit-loop code explosion; pairs with
  `MATCH` (extract length field) + `LUT` (dispatch) + timer.
- Cost: small count mux/control register; ISA/toolchain/golden changes; no
  new memory.

#### P2 — Readable timer / edge-time measurement

- Add a free-running 16-bit cycle counter readable by program (shared chip
  counter or per engine) plus optional **edge timestamp latch** on selected
  mapped input; compare/timeout via spare `WAIT_COND` condition codes
  `0x16–0x1F` or a timer-compare register.
- Unlocks variable timeouts, inter-frame gaps, pulse-width/slow protocols,
  baud/period measurement, timed state machines; supports timed Mealy model
  learning and timing inference.
- Cost: ~16-bit counter + ~16-bit capture per relevant engine + edge mux;
  low single-digit kµm² total; read needs freed opcode or condition-based
  wait.

#### P3 — 256-record capture + ring/pretrigger/trigger

- Widen capture pointer/count to 8/9 bits using engine-2 256×32 SRAM; allow
  up to 256 records (or partition e.g. 192 program + 64 capture / configurable
  base).
- Add ring/circular mode and pretrigger/post-trigger around a trigger
  (pin level/edge/pattern/count); update `CAP_STATUS` count/full/overrun
  fields (spare bits in `0x0F` read; host/test/formal updates).
- Directly improves unknown-protocol inference (more edges/messages, capture
  around interesting state transitions); mostly control flops, reuses
  existing SRAM; small area, high value for reverse engineering.

#### P4 — Optional small helpers

| Helper | Benefit | Cost/notes |
|---|---|---|
| Input glitch/min-pulse filter (2–3 flop majority/N-cycle stability per selected vpin) | Noisy/slow/unknown buses, debounce, pulse protocols | A few kµm² if global/selected; common MCU programmable I/O feature; optional |
| Fractional bit-period accumulator / NCO | Arbitrary/incommensurate baud rates beyond integer `BIT_PERIOD` | Tiny adder; changes timing/golden/tests; only if required |
| Generic additive scrambler/whitener | Protocols using LFSR whitening (not CRC-only) | Small LFSR/mux; LUT + microcode covers many cases; lower priority |
| Symbol line-code table | Manchester/Miller/PPM/PWM without fixed codecs | Enabled by P0 LUT + side-sets; no separate block |

#### Avoid adding

- More protocol-specific opcodes/blocks (the `LINE_SPEC` lesson).
- COBS/SLIP or dedicated escape hardware (byte-level; `MATCH`/branches/LUT
  suffice; no free opcode historically).
- Separate symbol ROM (~600-bit ROM/mux) instead of tables in program SRAM.
- Wide parallel parser/CPU/DMA — far beyond remaining area budget.
- A 4th hybrid engine while keeping 3×256 — exceeds practical density/routing.

### 6.3 Suggested implementation batches

1. **Batch A — near-free ISA/config generalization (low risk)**
   - Generalize `MATCH` lane/bit compare; remove `BR_BIT`; replace i2c's
     `BR_BIT` with `MATCH` + config; free opcode `0xD`.
   - Reclaim config/immediate bits: collapse auto-clock bit7, use stuff mode
     3 or bit15 for generic stuffing rule; CRC seed/op fields; side-set bit6
     `REBASE` as modifier; spare `WAIT_COND` conditions.
   - Update `docs/ISA.md`, `tools/asm.py`, `tools/golden.py`, tests; no memory
     change.
2. **Batch B — memory/floorplan experiment (choose config)**
   - First try **1×256×32 on engine 2 + 2×64×32** with new floorplan and
     capture base offset/reload policy; ~62.6 % core, ~55 % stdcell density;
     lowest risk and tests 256×32 macro/BIST/face closure.
   - If needed, try **2×256×32 + 1×64×32** (~66.2 % core, ~57.6 % density)
     or **3×256×32** (~69.8 % core, ~60.3 % density) using all-horizontal
     H1/H2 floorplan (§3.5); full harden needed.
   - Each config: widen address paths per engine; update golden/tests;
     GLS/STA/DRC/LVS/XOR/antenna; re-run all mutations.
3. **Batch C — unknown-protocol primitives (with or after Batch B)**
   - Add `LUT` table lookup using spare program words; runtime field-length
     count; readable timer/edge latch; 256-record capture/ring/pretrigger.
   - Keep total new stdcell area within the §3.4 budget (measure synthesis;
     at 3×256 aim ≤ ~20–40k µm² total additions; with 1×256/2×256 more
     margin).
   - Formal properties for capture/FIFO/config unchanged; new tests for LUT
     table integrity/window, timer monotonicity/saturation, variable count,
     capture ring/pretrigger.
4. **Batch D — optional crypto/accelerator**
   - Prefer microcode on existing 256-word engine if performance allows.
   - For hardware accelerator, first synthesize the specific block; if
     >~20–30k µm² choose **1×256 or 2×256 mixed memory**, not 3×256; do not
     add a full fourth engine on top of 3×256.
   - Re-evaluate shared 1×512×32 only if a dedicated shared-store arbiter +
     conditional prefetch prototype proves port-A/B peak demand and window
     isolation.

---

## 7. Verification and harden gates for any future revision

Before claiming a new signoff:

- Update `tools/golden.py` cycle-exactly for any opcode/config/capture/arbiter
  change.
- Engine tests (`verif/engine`) cycle-exact co-sim + wire peers; top tests
  (`verif/top`) host/loader/bridge/capture/inference.
- `tools/verify/run_all.sh` gates:
  - lint (`run_lint.sh`) no errors/width/latch/multi-driver/loop/case
  - engine + top cocotb on Icarus and Verilator
  - rustdv 4 tests (Icarus VPI)
  - Marlin stress (`cargo test --release`)
  - SymbiYosys formal 4 harnesses (`capture`, `fifo`, `config_crc`, `bridge`)
  - mutation suites (35 mutants/7 scripts now; add mutants for new features)
  - testbench audit `python3 tools/verify/verify_testbenches.py` + manifest
    `verif/testbench_manifest.json`
  - synthesis probes (`w1_build.sh --synth`, top synth)
- External checks where applicable: `tools/verify/run_sigrok_usb.sh`,
  `tools/capture_infer.py --selftest`, VCD/VCD-inference.
- Fresh harden for any RTL/memory/floorplan change: GDS/LEF/DEF/ODB,
  post-route hold ECO if needed, 3-corner STA, TritonRoute/OpenROAD DRC,
  KLayout DRC/XOR, Netgen LVS, antenna, power-grid checks, zero-delay GLS
  (and SDF if claimed), new artifact hashes and GLS record.
- Keep changes batched to avoid repeated harden cost. Preserve dated
  rationale/elimination records (`PRIMITIVES`, `RTL_AUDIT`,
  `DRT_CONVERGENCE`, `HISTORY`, `W*`).

---

## 8. Key files, artifacts, commands

| Path | Purpose |
|---|---|
| `src/pe_engine.v` | engine ISA, fetch/chain, TX/RX, CRC, capture, sticky flags |
| `src/pe_top.v` | top, host registers, host FIFOs, bridge, pin resolver, flags |
| `src/pe_sram_256x32.v` | current 64×32 two-port wrapper / behavioural model |
| `src/config.json`, `src/config_C.json` | flow/floorplan config (g39 snapshot in `protoemu_g39`) |
| `tools/golden.py` | cycle-exact engine model |
| `tools/asm.py` | assembler; `.asm` directives (`.codec`, `.map`, `.crc_*`, `.chain`) |
| `tools/capture_infer.py` | host protocol inference from raw capture dumps |
| `tools/sigrok_usb_pair.py`, `tools/verify/run_sigrok_usb.sh` | external sigrok USB-LS pair decode |
| `verif/engine/test_usb.py`, `verif/top/test_top.py` | pair mode / sticky flags tests |
| `verif/engine/test_misc.py`, `verif/top/test_match.py` | loop/flag and MATCH tests |
| `verif/top/test_capture.py` | capture + 5 inference tests |
| `docs/G39_HARDEN_SIGNOFF.md` | sram_vC/g39 signoff record + hashes |
| `docs/GLS_VC.md`, `docs/GLS_G39.md` | sram_vC gate-level 58/58 result |
| `docs/SRAM_VARIANT.md` | current SRAM config and verification counts |
| `docs/SHARED_STORE_PROPOSAL.md` | macro options + shared-store port analysis |
| `docs/IHP_SRAM_INTEGRATION.md` | macro geometry/pins/floorplan guidance |
| `docs/PROTOCOL_INFERENCE.md` | host inference method and limits |
| `docs/PRIMITIVES.md` | primitive review/eliminations/decisions |
| `docs/VERIFICATION.md`, `verif/README.md` | verification map/counts |
| `/home/twj/asic/protoemu_g39/runs/sram_vC/final/` | final g39 artifacts (Kali WSL) |
| `/home/twj/asic/protoemu_g39/runs/sram_vC/final/metrics.json` | exact g39 area/timing/power metrics |
| `/home/twj/asic/protoemu_g39/runs/sram_vC/97-openroad-stapostpnr/summary.rpt` | STA summary |
| `/home/twj/gls_vC_full.log`, `/home/twj/gls_vC_results_saved.xml` | GLS log/results |

Useful commands (WSL/Linux working copy):

```bash
bash tools/verify/run_all.sh                         # full verification + probes
python3 tools/verify/verify_testbenches.py --selftest
bash tools/verify/run_cocotb.sh all both
bash tools/verify/run_rustdv.sh
bash tools/verify/run_marlin_stress.sh
bash tools/verify/run_formal.sh
bash tools/verify/run_mutants.sh
bash tools/verify/run_sigrok_usb.sh                  # external USB-LS decode (needs sigrok-cli)
python3 tools/capture_infer.py --selftest
```

PowerShell/WSL note: `sram_vC` artifacts currently live in the `kali-linux`
WSL distro under `/home/twj/asic/protoemu_g39`; test/signoff scripts use the
`~/asic/protoemu` working copy synced by `sync_wsl.sh`.

---

## 9. Open questions / decisions to resolve before implementation

1. **Which memory config is the target?** 1×256 (lowest risk, gives one engine
   256 words), 2×256, or 3×256 (uniform 256, ~69.8 % core / ~60.3 % stdcell
   density)? Decide based on whether all engines need larger programs and
   whether a crypto block must also fit.
2. **Capture/program sharing policy for engine 2:** preserve program with a
   fixed capture base offset (e.g., 192 program + 64 capture), or allow full
   256 program/256 capture with reload after capture? What is the desired
   capture depth (64/128/256)?
3. **Which new primitives are in the next RTL batch?** Recommended minimum:
   generalized `MATCH` (drop `BR_BIT`) + `LUT` table read + runtime length;
   then timer/256-capture. Confirm opcode assignments and ISA encoding
   (`MATCH IMM[7:1]`, side-set bit6, `SHIFT` merge if needed).
4. **Port arbitration for LUT table reads:** extra fetch cycle vs port-B time
   multiplexing; must update golden model and chain prefetch behavior.
5. **AES/crypto target:** throughput/size/key width; decide microcode vs
   accelerator and whether to reduce memory config to make room.
6. **Floorplan experiment order:** 1×256 on engine 2 first, then 2×256 or
   3×256 with H1 (top-right, existing PDN columns) vs H2 (top-middle, third
   PDN column); verify pin-face/BIST tie-off corridors and stdcell density.
7. **Any change to the documented “frozen ISA v0” contract** must be recorded
   explicitly in `docs/ISA.md`, `docs/PRIMITIVES.md` and golden/assembler
   tests; keep elimination/rationale history.

---

## 10. References / research links

1. P. Bosshart et al., **“Forwarding Metamorphosis: Fast Programmable
   Match-Action Processing in Hardware for SDN”**, SIGCOMM 2013.
   https://conferences.sigcomm.org/sigcomm/2013/papers/sigcomm/p99.pdf
2. P. Bosshart et al., **“P4: Programming Protocol-Independent Packet
   Processors”**, ACM SIGCOMM Computer Communication Review, 2014.
   https://arxiv.org/html/1312.1719
3. R. D. Graham, **“Finite State Machine Parsing for Internet Protocols”**,
   IEEE Security & Privacy Workshops, 2014.
   https://www.ieee-security.org/TC/SPW2014/papers/5103a185.PDF
4. **“A custom processor for protocol-independent packet parsing”** (paper
   record). https://www.semanticscholar.org/paper/286a81e14ceba3dbd17c81115e94f9ea9bb05a8d
5. P. Mashreghi-Moghadam et al., **“PrismParser: A Framework for Implementing
   Efficient P4-Programmable Packet Parsers”**, 2024.
   https://www.mdpi.com/1999-5903/16/9/307
6. J. Kleber, **“Survey of Protocol Reverse Engineering Algorithms”**, 2018.
   https://d-nb.info/1174251840/34
7. **“Protocol Reverse-Engineering Methods and Tools: A Survey”**, Computer
   Communications, 2021/2022.
   https://www.sciencedirect.com/science/article/pii/S0140366421004382
8. **“A Survey of Automatic Protocol Reverse Engineering Approaches, Methods,
   and Tools on the Inputs and Outputs View”**, Wiley, 2018.
   https://onlinelibrary.wiley.com/doi/10.1155/2018/8370341
9. **Netzob** — protocol reverse engineering, modeling and fuzzing.
   https://netzob.org/overview , https://github.com/netzob/netzob
10. F. Vaandrager, **“Model Learning”**, Communications of the ACM, 2022.
    https://cacm.acm.org/research/model-learning/
11. F. Vaandrager et al., **“Active Learning of Extended Finite State
    Machines”**, 2012.
    https://link.springer.com/chapter/10.1007/978-3-642-34691-0_2
12. **“Active Learning of Mealy Machines with Timers”**, arXiv:2403.02019,
    2024. https://arxiv.org/html/2403.02019
13. **“The Closer You Look, The More You Learn: A Grey-box Approach to
    Protocol State Machine Learning”** (StateInspector), arXiv:2106.02623,
    2021. https://arxiv.org/html/2106.02623v2
14. **ParserHawk: hardware-aware parser generation** (2025).
    https://par.nsf.gov/servlets/purl/10625462

---

*End of roadmap reference. All proposed primitives, floorplans and memory
configurations are design options pending RTL implementation, verification and
a fresh harden; `sram_vC` / `sram_g39` remains the current signed-off
baseline.*
