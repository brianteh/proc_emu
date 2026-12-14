# Assistive primitives: what generalises, what was dead, what to add

> 2026-12-13. A generalisation review of the engine's helpers, prompted by the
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
3. **What does it cost the project?** Area is not the constraint — the design
   is ~604 kµm² at ~50 % utilisation and these are kµm² apiece. **Routing**
   and the re-harden are: every RTL change invalidates a 4–6 h DRT run plus
   DRC/LVS/precheck. Batch changes.

## 2. What already generalises (and the evidence)

### CRC — a parameterised LFSR, not a constant

| Parameter | Register | Range |
|---|---|---|
| polynomial | `CFG_CRC_POLY` 0x5 | any 16-bit poly |
| width | `CFG_CRC_CTRL[5:0]` 0x6 | 1..16 (0 → 16, >16 clamps) |
| init | `CFG_CRC_CTRL[6]` | 0x0000 or all-ones |
| feed enable | `CFG_CRC_CTRL[7]` | on/off per region |
| check value | `CFG_CRC_RESID` 0x8 | compared masked by width |
| operation | `CRC_OP` imm | 0 reset, 1 append, 2 verify, 3 pause/resume |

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

**What is fixed is the shape, not the parameters:** 16 bits maximum, and a
left-shifting (non-reflected) LFSR — `crc_step = {c[14:0],1'b0} ^ poly`. Init
is limited to {0, all-ones}. That covers USB CRC5/16, CAN CRC15 and the whole
CRC-8/16 MSB-first family; it cannot compute CRC-32 (Ethernet FCS, storage,
PCIe) or a reflected CRC (CRC-16/ARC, iButton, most storage). Koopman's
*CRC Polynomial Selection for Embedded Networks* is the reference for which
polynomials matter at each width, and the reason 16 vs 32 is a real boundary
rather than an implementation detail.

### The rest of the configuration

| Primitive | How it generalises |
|---|---|
| `BIT_PERIOD` (0x3) + half-bit delay quantisation | any bit rate, and any *sub-bit* timing (1.5 T sampling, start-bit checks) without a second timer |
| `CODEC_CFG` (0x4) | codec (NRZ / NRZI / Manchester-TX), stuffer (USB 6-ones / CAN 5-equal), bit order, DPLL re-anchor, auto-clock, stretch-wait, packet chain, SPI clock phasing (`[10]` CPOL / `[11]` CPHA, auto-clock only) |
| `WAIT_COND` + watchdog | 16 conditions (pin level/edge on all three input slots, FIFO flags, CRC_OK, STUFF_ERR, TIMER_EXPIRED); the watchdog is in half-bits, so a wait can become a timeout that branches — the basis of the `RESYNC` pattern in `spi_slave_io`/`cpu_port` |
| `BR_BIT` | any ISR/OSR bit vs a level — bit-banging a byte without a codec |
| `LOAD_CNT`/`DEC_JNZ` | a byte counter for payload lengths and symbol loops |
| `SET_PINS` + side-sets | 3 pins × (level, output-enable) per instruction, plus `REBASE` to restart the timed origin |
| `PIN_CLASS` (global 0x0C) | per-vpin open-drain vs push-pull, 19 bits — "drive high" on an open-drain pin is a release |
| `IN_MAP`/`OUT_MAP` | any engine signal on any of the 19 vpins |
| FIFOs + bridge | 8 bytes in, 8 out, and a 4×4 byte crossbar — the byte path between engines without the host |

All of the above are *image* content or register content: a new protocol is a
new `.asm`, not new silicon. That is the design's actual generalisation claim.

## 3. What was fixed, dead, or missing

| Item | State before this pass | Why it did not generalise |
|---|---|---|
| **`LINE_SPEC` (0xA)** | Docs: 5 symbols. RTL + golden: **2** (drive DATA low/high); values 2–15 halted the lane with `sticky_config` and released the pins | A symbol table that was never a table — and never fully implemented |
| `stuff_thr` | 3-bit constant chosen by the stuffer mode (6 for USB, 5 for CAN) | arbitrary thresholds need RTL |
| CRC shape | 16-bit, left shift only | no CRC-32, no reflected variants |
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
| 2 | **CRC-32 + reflect bit** | 32-bit LFSR, shift-direction bit, input/output bit reversal | Ethernet FCS, storage, industrial CRCs | golden Ethernet-FCS vectors + a CRC-32 made-up protocol |
| 3 | **Symbol table** (`SYM <idx>`) | ~16 × 4 slots × (level, half-bits) ≈ 600 bits of ROM, or read from the program store | Manchester/Miller/PPM/PWM as data | DALI-like Manchester + one 1-of-4 PPM |
| 4 | **Edge capture ring** | small RAM (e.g. 64 × {cycle, levels}) + host read port | protocol inference from an unknown bus | capture a deliberately odd waveform and classify on the host |
| 5 | Small helpers | trivial | `stuff_thr` register, COBS/SLIP escape, pulse-width opcode, bit-reverse | one test each |

Not worth adding: more protocol-specific opcodes (the `LINE_SPEC` lesson),
parallel/nibble ports (the engine is a 1-bit sequencer and the pin budget is
19), an on-die CPU (a different product).

## 6. Cost model, and why the order matters

Area is cheap here — the five items above together are a few kµm² against a
~604 kµm² design. What is expensive is the **harden**: DRT alone is 64 passes
of 4–6 h, and any RTL edit restarts it, followed by fill, DRC, LVS, precheck
and STA. Two consequences:

- **Batch the RTL changes.** Add `MATCH` + CRC-32 + the symbol table in one
  edit of `pe_engine.v` before the next harden, not three.
- **Keep the golden model in lockstep.** Every opcode or config field must
  land in `tools/golden.py` in the same commit, or the cycle-exact co-sim
  (the project's strongest evidence) silently stops covering the new silicon.

## 7. Status

| Item | State |
|---|---|
| `LINE_SPEC` retired, `MATCH` implemented and tested | **done** (`ISA.md`, `pe_engine.v`, `pe_top.v`, `golden.py`, `test_match.py`) |
| `docs/ISA.md` no longer claims unimplemented symbols | **done** |
| CRC-32 / reflect | proposed, not implemented |
| Symbol table | proposed, not implemented |
| Edge capture | proposed, not implemented |
| `stuff_thr` register, COBS, pulse-width | proposed, not implemented |
