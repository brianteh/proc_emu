# Assistive primitives: what generalises, what was dead, what to add

> **Status:** dated review record (2026-12-13; updated 2026-12-16 block at the
> end; retains eliminations and the additions that were later implemented).
> A generalisation review of the engine's helpers, prompted by the
> question "can these be generalised, or is the CRC just a dead constant?".
> It answers that with RTL, records one primitive that *was* dead and has been
> replaced, and ranks the additions worth the next re-harden.
>
> Companions: `docs/ASSISTIVE_PRIMITIVES.md` (what exists today, by program),
> `docs/ISA.md` (encoding), `docs/DATA_PATH.md` (how bytes move).

## 1. How to judge a primitive

Three tests, in order. A primitive that fails the first is a liability:

1. **Does it turn protocol structure into data?** The P4/RMT lesson (Bosshart
   et al., *Forwarding Metamorphosis*, SIGCOMM'13; *P4*, CCR'14) is that a
   programmable parser is a small engine plus tables the control plane writes.
   A helper that hard-codes one protocol's shape does not generalise; a helper
   that takes a polynomial, a mask, a table entry or a threshold from a
   register does.
2. **Is it exercised by a program *and* a test?** `LINE_SPEC` (below) was
   implemented, documented as five symbols, and used for two of them. The
   unexercised half was neither verified nor honestly documented.
3. **What does it cost the project?** Area is not the constraint — at the time
   of this review the design estimated ~604 kµm² at ~50 % utilisation, and
   these are kµm² apiece; the final signed-off `sram_g38` build is
   705,284 µm² = 58.38 % of core. **Routing** and the re-harden were the
   expensive parts: every RTL change invalidated the harden (a 4–6 h+ DRT run
   plus DRC/LVS/precheck). Batch changes. This batch was signed off as
   `sram_g38` on 2026-12-16 (`docs/SRAM_VARIANT.md`,
   `docs/DRT_CONVERGENCE.md` §18.28).

   **Dated routing log (2026-12-15; final outcome is `sram_g38`, 2026-12-16).**
   **g12 routing evidence (final, `sram_g12` stopped 2026-12-15 05:08,
   `EXIT=137`):** global routing had overflow (`GRT-0115`), 38,872 nets, NDRs
   disabled for the clock nets, and the DRT did not close. `drt-run-0`
   completed its 64 iterations at a floor of **842 violations**; after the
   antenna repair, `drt-run-1` ran 64 more iterations and ended at **1,638
   violations (1,136 Short + 502 Metal Spacing)**; `drt-run-2` was killed
   during track assignment before writing a report. No `final/` DRC/LVS
   signoff exists.

   **g13/g14/g15/g16 generation (current RTL):** the new CRC-32/stuff_thr/
   capture batch grew the netlist +26 % instances / +22 % stdcell area /
   +25 % nets vs g12. `sram_g13` (GRT 0.0/100 + track clearance 0.48) made
   GRT clean (0/0/0, 1 macro-crossing net) but clearance obstructions made
   initial route 122,535 and was dropped. `sram_g14` (halo 10, clearance 0,
   GRT 0.0/100) had initial route 103,466 / pass1 81,422 with the macro class
   gone — the bottleneck became **cell-area M2/M3 shorts** (91.9 %
   signal-vs-signal). `sram_g15` (halo 0) regressed GRT (overflow 2,695, 228
   macro-crossing nets). `sram_g16` restored halo 10 but was stopped at the
   start of its 3rd DRT iteration (`EXIT=137`) after 103,466 / 81,422 / 74,645
   violations; it is not a floor and it predates the 2026-12-15 audit.
   `sram_g17` then ran the audit RTL with halo 5/10, but GRT still had overflow
   (1,149 / 106 macro-crossing nets) and DRT was stopped during pin access;
   the audit did land in the real synthesis: full-top Yosys g14/g16
   527,344.25 µm² / 36,619 gates → g17 **504,811.82 µm² / 34,318 gates**
   (−22,532.4 µm², −4.27 %). `sram_g18` (audit RTL, halo 10/10) still warned
   GRT-0115 (final usage 1,235,883) and was stopped at DRT 0th iteration 60 %
   (45,670 violations); post-CTS/resizer stdcell area 583,765 µm² (28 %
   buffering, hold WNS −0.296 ns), so buffering/hold repair plus floorplan is
   the next tile-fit lever. `sram_g19` tried the CUGR global router but failed
   before routing on a missing `RT_MIN_LAYER` environment variable in
   `grt_cugr.tcl`; `sram_g20` (after the wrapper fix) reached CUGR GRT but DRT
   rejected the guides with `[DRT-0218] Guide is not connected to design`
   (`EXIT=2`) — flow-script issues, not RTL verdicts. `sram_g21`
   (GRT_ADJUSTMENT 0.15, no CUGR) reached DRT 0th iteration 81,306 violations
   then stopped at iteration 1; `sram_g22` uses **SYNTH_STRATEGY AREA 3**
   (synthesis 481,351.6 µm², −23,460 µm² vs DELAY-4, timing clean; post-CTS
   stdcell 560,579 µm², hold WNS −0.122 ns) and reached DRT 0th iteration 70 %
   at 36,898 violations before stopping; `sram_g23` added DRT pin-access
   options and aborted at pin access (`DRT-0073` no access point for two
   nand4 pins with the Metal1 via-in-pin option) — another flow-option
   experiment, not an RTL verdict. The density lesson is recorded in the
   2026-12-15 area/speed audit below: keep the design local/compact and do not
   add wide global structures or waste area.

## 2. What already generalises (and the evidence)

### CRC — a parameterised LFSR, not a constant

| Parameter | Register | Range |
|---|---|---|
| polynomial | `CFG_CRC_POLY` 0x5 (low) + `CFG_CRC_HI` 0x0 (high) | any 32-bit poly |
| width | `CFG_CRC_CTRL[5:0]` 0x6 | 1..32 (0 → 1, >32 clamps) |
| shift direction | `CFG_CRC_CTRL[8]` | 0 = left/MSB-first, 1 = reflected/right-shifting, LSB-first |
| init | `CFG_CRC_CTRL[6]` | 0x0000 or all-ones (masked to width) |
| feed enable | `CFG_CRC_CTRL[7]` | on/off per region |
| check value | `CFG_CRC_RESID` 0x8 (low) + `CFG_CRC_HI` 0x0 (high) | compared masked by width |
| operation | `CRC_OP` imm | 0 reset, 1 append, 2 verify, 3 pause/resume |

Reflected mode uses the same recurrence mirrored:
`c' = (c >> 1) ^ (poly if (c[0] ^ b) else 0)`, with `CRC_OP` append shifting
the state out LSB-first. No bit-reversal hardware is needed: the program
supplies the reflected polynomial and shifts data LSB-first
(`CODEC_CFG[4]=0`), exactly as a software CRC-32 routine does.

Two details that make it more general than it looks:

- **`append` shifts the LFSR out through the codec and the stuffer**, so the
  CRC bits are line-coded and stuff-bit-inserted like payload (what USB
  requires). `pe_engine.v` `OP_CRC_OP` imm=1.
- **`verify` compares `crc & mask` against `resid & mask`**, so an xorout folds
  into the residue and needs no separate register: program the residue a good
  frame leaves behind.

In use: `usb_tx`, `usb_rx`, `usb_rx_chain` all set `poly 0x1021`, `ctrl 0xD0`
(width 16, init all-ones, feed on) with the residue supplied by the test —
CRC-16/CCITT as *configuration*, not as silicon.

**What was fixed is now configurable:** the LFSR is 32 bits wide (CRC-32
Land) and the shift direction is a control bit (`CRC_CTRL[8]`, reflected
mode with the mirrored polynomial recurrence). That covers USB CRC5/16,
CAN CRC15, the CRC-8/16/32 MSB-first family, and reflected CRCs including
Ethernet FCS (CRC-32/ISO-HDLC) and CRC-16/ARC. Still fixed: init is limited
to {0, all-ones}, the XOR-out must be folded into `CRC_RESID` (the standard
trick), and reflection is done by supplying the reflected polynomial +
LSB-first data rather than by hardware bit reversal. Koopman's
*CRC Polynomial Selection for Embedded Networks* is the reference for which
polynomials matter at each width.

Area cost of the CRC-32 pass (measured with `synth_probe.sh`, IHP SG13CMOS5L
slow 1.08 V 125 °C): the first implementation took core-only `pe_engine`
89,171.8 → 109,047.7 µm² (+19,875.9, sequential 34,880.0 → 37,329.5). The
2026-12-15 area/speed audit replaced the 32-bit mask barrel shifter with a
comparator mask, shared the CRCs next-state terms (`crc_fb0/crc_fb1`) across
TX/RX, removed dead timer/config state and gated chain prefetch: the final
CAPTURE=0 core is **101,996.7 µm²** (a further **−7,696.0 µm²/engine**, −7.0 %;
full engine+store 283,114.7 µm²). This is local to the engine — no new global
mux — but the g13/g14 netlist comparison shows that even local additions add
cell-area density, so the size is tracked against the tile budget.

### The rest of the configuration

| Primitive | How it generalises |
|---|---|
| `BIT_PERIOD` (0x3) + half-bit delay quantisation | any bit rate, and any *sub-bit* timing (1.5 T sampling, start-bit checks) without a second timer |
| `CODEC_CFG` (0x4) | codec (NRZ / NRZI / Manchester-TX), stuffer (USB ones / CAN equal) with programmable threshold 1..15 in [13:10], bit order, DPLL re-anchor, auto-clock, stretch-wait, packet chain |
| `WAIT_COND` + watchdog | 16 conditions (pin level/edge on all three input slots, FIFO flags, CRC_OK, STUFF_ERR, TIMER_EXPIRED); the watchdog is in half-bits, so a wait can become a timeout that branches — the basis of the `RESYNC` pattern in `spi_slave_io`/`cpu_port` |
| `BR_BIT` | any ISR/OSR bit vs a level — bit-banging a byte without a codec |
| `LOAD_CNT`/`DEC_JNZ` | a byte counter for payload lengths and symbol loops |
| `SET_PINS` + side-sets | 3 pins × (level, output-enable) per instruction; the `REBASE` side-set bit is a legacy encoded no-op (delays count from issue) |
| `PIN_CLASS` (global 0x0C) | per-vpin open-drain vs push-pull, 19 bits — "drive high" on an open-drain pin is a release |
| `IN_MAP`/`OUT_MAP` | any engine signal on any of the 19 vpins |
| FIFOs + bridge | 8 bytes in, 8 out, and a 4×4 byte crossbar — the byte path between engines without the host |

All of the above are *image* content or register content: a new protocol is a
new `.asm`, not new silicon. That is the design's actual generalisation claim.

## 3. What was fixed, dead, or missing

| Item | State before this pass | Why it did not generalise |
|---|---|---|
| **`LINE_SPEC` (0xA)** | Docs: 5 symbols. RTL + golden: **2** (drive DATA low/high); values 2–15 halted the lane with `sticky_config` and released the pins | A symbol table that was never a table — and never fully implemented |
| `stuff_thr` | now a 4-bit register in `CODEC_CFG[13:10]` (0 = legacy 6/5 default, 1..15 override) | thresholds other than 5/6 without new RTL per mode |
| CRC shape | 16-bit, left shift only (now fixed: 32-bit + reflected mode) | no CRC-32, no reflected variants |
| line codes | Manchester **transmit** only | no Manchester decode, no 4b5b / 8b10b / Miller |
| pattern match | `BR_BIT` tests one bit | no masked multi-bit compare for sync words/addresses |
| capture | per-lane `now`, watchdogs | no timestamped edge history, so no inference from an unknown bus |
| ISR→OSR | no such move | a received byte cannot be re-sent without going through a FIFO (`docs/ASSISTIVE_PRIMITIVES.md`) |

### The `LINE_SPEC` replacement (done)

Both behaviours that existed were `SET_PINS` with the DATA bits set, so the
opcode was pure naming. `programs/i2c_master.asm` now writes
`SET_PINS ., 0x0E` (SDA low, SCL held high) and `SET_PINS ., 0x0F` (SDA high —
a release on an open-drain pin), and **0xA carries `MATCH`**:

```text
MATCH <target>, <imm8>
  byte  = imm[0] ? OSR[7:0] : ISR[7:0]
  match = ((byte & MASK) == (PATTERN & MASK))
  PC    = match ? TARGET : PC+1
  MASK/PATTERN from config +0x2 = {MASK[15:8], PATTERN[7:0]}, reset 0xFF/0x00
```

Implemented in `pe_engine.v` (`OP_MATCH`, `CFG_MATCH`), `pe_top.v` (config
read/write at engine `+0x2` with a shadow for readback) and `tools/golden.py`
(same semantics), verified by `verif/top/test_match.py`: exact hit, exact
miss, a **field** match on the high nibble (mask 0xF0 — proving the don't-care
bits really are don't-care), and a field miss.

The comparison is the branch condition, as `BR_BIT`'s bit test is; "branch when
different" is the same instruction with the two targets swapped. imm[0] lets a
program filter on what it *sent* as easily as on what it received.

## 4. What the research suggests adding

| Idea | Source | What it would buy |
|---|---|---|
| Parser as a table, not as opcodes | P4 / RMT (Bosshart 2013, 2014); *The Programmable Data Plane* survey (Michel & Keller, 2021) | `MATCH` is the first step; the full version is a table the host writes, matched per byte |
| Programmable CRC width/poly | Programmable-CRC units (e.g. WO2010144539A1); parallel-CRC work (Kennedy & Reyhani-Masoleh); Koopman's polynomial tables | CRC-32 and reflected CRCs — Ethernet FCS, storage, industrial |
| Symbol/slot tables for line codes | RFID line codes (ISO 14443 Miller/Manchester, ISO 15693 pulse-position), IrDA SIR 3/16, DALI, DShot | Manchester/Miller/PPM/PWM in one instruction instead of per-bit side-sets |
| Edge capture + timestamps | Protocol inference (the reference project's PIT; Netzob/Discoverer-class RE) | the only primitive that generalises to protocols **nobody described** |
| Programmable stuffing threshold | CAN-FD-style framing | thresholds other than 5/6 without a new opcode |

## 5. Ranked additions, with cost and verification

| # | Primitive | RTL cost | Unlocks | Test |
|---|---|---|---|---|
| 1 | **`MATCH`** | done: 16 config flops + 8-bit XOR-OR tree | sync words, magic bytes, address filters, frame-boundary search | `test_match.py` (done) |
| 2 | **CRC-32 + reflect bit** | done: 32-bit LFSR, reflect shift-direction mux, 32-bit poly/resid (high halves packed at +0x0), comparator mask + shared `crc_fb0/fb1`; net +12,825 µm² vs pre-CRC core after audit (−7,696 from first implementation), local only | Ethernet FCS, storage, industrial CRCs | `test_crc32.py` (done: binascii oracle 0x340BC6D9, append-zeroes-state, chained append, SHIFT_IO RX-only feed, wrong-residue sticky flag; 5/5 mutants killed) |
| 3 | **Symbol table** (`SYM <idx>`, rejected) | ~16 × 4 slots × (level, half-bits) ≈ 600 bits of ROM, or read from the program store; wide mux/ROM routing on an already density-limited netlist, plus no free opcode | Manchester/Miller/PPM/PWM as data (Manchester-TX already exists) | DALI-like Manchester + one 1-of-4 PPM |
| 4 | **Edge capture ring** **done** (SRAM reuse) | no new RAM: engine 2's existing 64×32 two-port store is a 64 × {cycle[15:0], vpin_sync[15:0]} ring; engine halted while armed; ~78 control flops, latest measured +5,428.5 µm² core vs CAPTURE=0, one host read mux. Capture consumes **0 pins** — it passively taps vpins 0–15 (all 13 input-capable engine pins + 3 output-only); engines 0/1 keep all 19 vpins selectable | protocol inference from an unknown bus | `test_capture.py` 5/5 both sims, `capture_mutants.sh` 5/5 killed (`docs/EDGE_CAPTURE.md` §11) |
| 5 | Small helpers | local | **`stuff_thr`** done: 4-bit field in `CODEC_CFG[13:10]` (0 = legacy 6/5), +2 rle flops, +360 µm² core. **Bit-reverse dropped:** reversing a byte then shifting LSB-first equals shifting the original MSB-first, and the same holds for the RX funnel + `PUSH_RX`; `CODEC_CFG[4]` already selects that bit order, so a separate reverse primitive would be the less capable duplicate. Remaining: COBS/SLIP escape (byte-level, can be built from `MATCH` + FIFO + branches), pulse-width (needs an opcode; all 16 are occupied) | `stuff_thr`: CAN-FD-style threshold, custom rates, legacy default preserved | `test_stuff_thr.py` done: 5 tests, independent USB/CAN stuffer oracles, TX/RX, default fallback; 5/5 mutants killed |

**Tile-fit decision (8×4, from g12–g16):** items #2 and #4 are implemented
because their cost is local to `pe_engine`/one engine and adds no global mux;
#4 reuses engine 2's already placed/DRC-clean 64×32 macro rather than adding a
second RAM or 512 flops (`docs/EDGE_CAPTURE.md` §11). #3 is rejected for this
revision, and #5's remaining items are rejected/dropped below. At this dated
snapshot the g12 run did not close; g13 fixed the macro-guide class but exposed
cell-area density as the bottleneck under the larger netlist; g14/g15/g16
refined the floorplan. The 2026-12-15 area/speed audit recovered ~7.7 kµm² per
engine (~23 kµm² over three engines) to keep the additions inside the tile
budget. The additions were ultimately included in the signed-off `sram_g38`
build (2026-12-16).

**Closure evidence for rejected items (snapshot 2026-12-15):** #3, COBS/SLIP,
pulse-width and bit-reverse add **no RTL**, so they have no lint or area delta
by construction. The baseline they leave untouched was re-verified after the
area/speed audit: engine suite **36/36** on Icarus and Verilator, top suite
**30/30** on both, mutants **26/26 killed**, lint with no WIDTH warnings
(22 BLKSEQ, 21 UNUSEDSIGNAL, 1 UNUSEDPARAM), and the final measured core area
is **CAPTURE=1 107,425.2 µm²; CAPTURE=0 101,996.7 µm²**.

> **2026-12-17 note.** These eliminations/rejections stand unchanged. Later
> verification additions (SPI modes 0..3, UART/I²C/SPI bridge matrix, the
> rustdv UVM-analog testbench, the Marlin stress layer, SymbiYosys proofs +
> two formal-driven RTL fixes) grew the suites to engine 44/44, chip top 49/49
> on both simulators, rustdv 4/4 test components (85 transactions), Marlin 5/5
> tests (4,932 cases), formal 4/4 (see `verif/README.md`). The dated counts
> above are retained as the closure record for the primitive batch.

**Final decisions for the remaining helpers (2026-12-15):**

- **#3 symbol table — rejected for this RTL revision (final).** Two blockers:
  (a) all 16 opcodes are occupied, so `SYM <idx>` would require removing or
  overloading a functional opcode — not a redundancy removal; (b) a ~600-bit
  ROM/mux adds routing where the design has little margin. The earlier
  "`sram_g12` did not close" routing blocker is obsolete since `sram_g38`
  signed off on 2026-12-16, but (a) still decides. If a future revision frees
  an opcode, the symbol table would supersede the fixed Manchester-TX codec;
  until then no RTL.
- **COBS/SLIP — no hardware primitive.** Byte-level escaping is expressible
  with `MATCH`/`BR_BIT` + the FIFO and branch instructions, but it is
  instruction-heavy and there is no free opcode. No RTL was added, so there is
  no lint/area delta to report; revisit only as a codec/stuffer mode if the
  opcode/mode budget changes.
- **Pulse-width — rejected.** Measuring a width needs a result destination and
  an opcode; all 16 are used and none is made redundant by the new primitives.
- **Bit-reverse — dropped** as redundant with `CODEC_CFG[4]` (see the table
  above).

Opcode budget evidence (`programs/*.asm` usage): NOP_DLY 64, WAIT_COND 12,
SET_PINS 17, SHIFT_OUT 23, SHIFT_IN 63, SHIFT_IO 5, SHIFT_IMM 31, POP_TX 9,
PUSH_RX 18, CRC_OP 11, MATCH 1, LOAD_CNT 0, DEC_JNZ 0, BR_BIT 3, FLAG_SYNC 0,
HALT_IRQ 8 — every opcode is assigned; the three currently unused by programs
(LOAD_CNT/DEC_JNZ/FLAG_SYNC) are functional primitives with golden-model
implementations, not duplicates of a new one, so they are not candidates for a
"less capable" removal without a separate decision to drop them.

**Redundancy note:** if #3 (symbol table) is later implemented, the fixed
Manchester-TX codec (`CODEC_CFG[1:0]=2`) becomes the less capable primitive —
a symbol table can express Manchester as data, so the dedicated codec should
be removed at that point. Conversely, CRC-32/reflect and programmable
`stuff_thr` superseded no existing primitive: they generalised the CRC and
stuffer rather than replacing a separate block.

Not worth adding: more protocol-specific opcodes (the `LINE_SPEC` lesson),
parallel/nibble ports (the engine is a 1-bit sequencer and the pin budget is
19), an on-die CPU (a different product).

## 6. Cost model, and why the order matters

Area is cheap here — the five items above together are a few kµm² against the
current signed-off 705,284 µm² design. What was expensive is the **harden**:
the DRT flow and signoff took multiple runs; any RTL edit restarted them,
followed by fill, DRC, LVS, precheck and STA. Two consequences:

- **Batch the RTL changes.** `MATCH` + CRC-32 + the local small helpers were
  batched in `pe_engine.v` and signed off in one harden (`sram_g38`,
  2026-12-16); #3 is rejected and #4 reuses an existing macro, so no new
  global-mux item is queued.
- **Keep the golden model in lockstep.** Every opcode or config field must
  land in `tools/golden.py` in the same commit, or the cycle-exact co-sim
  (the project's strongest evidence) silently stops covering the new silicon.

## 7. Status

| Item | State |
|---|---|
| `LINE_SPEC` retired, `MATCH` implemented and tested | **done** (`ISA.md`, `pe_engine.v`, `pe_top.v`, `golden.py`, `test_match.py`) |
| `docs/ISA.md` no longer claims unimplemented symbols | **done** |
| CRC-32 / reflect | **done** (`pe_engine.v`, `pe_top.v` +0x0 packed highs/readback + `test_top.py::test_crc_hi_config_roundtrip`, `golden.py`, `asm.py` 32-bit, `test_crc32.py` 5 tests incl. chained append and SHIFT_IO RX-only feed, `crc32_mutants.sh` 5/5 killed; lint clean; area audit −7,696 µm²/engine core, final net +12,825 µm² vs pre-CRC core) |
| Symbol table | **rejected for this revision (final)** — no free opcode (all 0x0..0xF assigned) and a ~600-bit ROM/mux is not justified; the earlier g12 routing blocker is obsolete since `sram_g38` signed off 2026-12-16; revisit only if a future revision frees an opcode |
| Edge capture | **done** — engine 2's existing 64×32 program SRAM is a 64-record ring in `CAPTURE=1` mode; global `0x0F` control/status, engine-2 `+0x0E` read, start guard; `test_capture.py` 5/5 both sims, `capture_mutants.sh` 5/5 killed, latest measured +5,428.5 µm² core (`docs/EDGE_CAPTURE.md` §11) |
| programmable `stuff_thr` register (`CODEC_CFG[13:10]`) | **done** (`pe_engine.v`, `golden.py`, `test_stuff_thr.py` 5 tests, `stuff_thr_mutants.sh` 5/5 killed; engine 36/36 both sims, top 30/30 both sims, lint clean, +360.0 µm² core) |
| COBS/SLIP escape, pulse-width, bit-reverse | **bit-reverse dropped** — redundant with `CODEC_CFG[4]`; **COBS/SLIP rejected as hardware** (byte-level, instruction-heavy in software, no free opcode; no RTL/lint/area delta); **pulse-width rejected** (needs an opcode and all 0x0..0xF are occupied; no existing primitive is made redundant) |
