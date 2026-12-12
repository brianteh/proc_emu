# Week-2 Progress Record — increment 2a

> 2026-12-13. Week 2 is delivered in verified increments; this records the
> first. Scope of 2a: the protocol-assist machinery the SPI and I²C
> programs need — auto-clock (per-bit clock with mode-0 phasing),
> MSB-first mode, open-drain clock-stretch wait, LINE_SPEC (I²C START /
> STOP), FLAG_SYNC — plus the SPI and I²C master programs and behavioural
> peers. NRZI / bit-stuffer / DPLL / CRC are increment 2b.
> Reproduce: `bash tools/w1_build.sh` (Icarus) then
> `make SIM=verilator` in `verif/engine/`.

## State — all green on BOTH simulators (Icarus + Verilator, 4/4 each)

| Test | Verifies |
|---|---|
| uart_tx / uart_rx (W1 regression) | The no-feature path is cycle-identical to week 1 — the W1-compatibility constraint held through a major datapath rewrite |
| spi_master | Mode-0 full duplex against a behavioural responder: engine sends `A5 5A`, receives `C3 3C`, MSB-first, CS on AUX, auto-clock SCLK |
| i2c_master | Full controller transaction: START, addr W `0xA0`, write `0x77`, ACKs checked, repeated START, addr R `0xA1`, read `0x5A`, master-ACK, STOP — against a behavioural I²C target that ACKs, stretches one clock, and drives the read byte |

## What the process genuinely found (continuing W1_MILESTONES.md numbering)

### F9 — Both implementations forgot the same state transition

- **Defect:** the auto-clock EXEC branch of `SHIFT_OUT/IN/IO` and
  `SHIFT_IMM` never entered the SHIFT state — both RTL and golden looped
  re-executing the instruction forever.
- **Why the co-sim could NOT see it:** the two implementations were
  written minutes apart by the same mind and shared the blind spot —
  they agreed, cycle for cycle, on the wrong behavior.
- **What caught it:** the wire-level peer (the SPI responder captured
  nothing). Same lesson as W1-F1, now as a named rule: **co-simulation
  proves two implementations agree; only a check that trusts neither —
  the wire decode or the peer model — proves they are right.** Every
  opcode must land with one.
- **Criticality: CRITICAL as methodology.** Every future test inherits
  the peer-or-wire-check requirement.

### F10 — Double decrement of the bit counter

- **Defect:** `shift_mid_rx` decremented `bit_cnt` and its caller
  decremented it again. In Verilog the second nonblocking assignment
  *overwrites* the first (net −1); in Python both execute (−2). The
  golden finished an 8-bit shift after 4 mids.
- **Caught by:** the RTL/golden co-sim itself (pc mismatch at cycle 33) —
  the methodology working exactly as designed.
- **Fix:** sample helpers only sample; the caller owns the decrement.
- **Criticality: MEDIUM, but note the tool lesson.** This is the exact
  class of RTL/golden asymmetry (nonblocking-overwrite vs sequential
  execution) the co-sim exists to catch. Rule: state updates live at ONE
  site per state.

### F11 — The receive-byte convention: PUSH_RX always reads isr[7:0]

- **Defect:** my ISA notes said MSB-first pushes `isr[31:24]`; the actual
  funnels assemble the byte at `isr[7:0]` in BOTH modes (they differ only
  in bit order). MSB-mode PUSH_RX pushed zeros.
- **Caught by:** the golden's received bytes vs the responder's sent
  bytes, with the debug trace showing the byte correctly assembled in the
  low byte.
- **Criticality: HIGH.** Fixes the byte contract for every future
  receive program AND the W3 crossbar stream. ISA.md updated.

### F12 — SHIFT_IMM MSB load was one bit-position low

- **Defect:** the remaining-7-bits load was `imm[6:0] << 24` (31 bits
  wide!) instead of `<< 25`; `tx_bit` read one bit early. The address
  `0xA0` went out as `0x90`.
- **Caught by:** the I²C slave's captured address vs the expected one —
  again a peer check, and Verilator had flagged the width form earlier
  (the W1 policy of Verilator-lint-everything is what kept this class
  visible).
- **Criticality: MEDIUM.** Single-site fix; the SPI path (POP_TX load)
  was correct and untouched.

### F13 — The assembler sent every SHIFT_IMM back to address 0

- **Defect:** SHIFT_IMM encodes no target operand; the assembler wrote
  TARGET=0, and the universal completion rule ("TARGET if COND true else
  PC+1", with COND=ALWAYS) branched the program back to 0 after every
  literal send — the I²C transaction restarted forever.
- **Caught by:** the pc trace showing a full restart after the address
  phase.
- **Fix:** no-target instructions assemble TARGET=PC+1; assembler also
  gained range validation. **Criticality: HIGH** — this is toolchain
  trust: an assembler silent error corrupts every program that uses the
  opcode. The timing-admission-control work (W2b) inherits the lesson:
  the assembler must refuse, not mis-encode.

### F14 — The I²C peer pulled its ACK while SCL was still high

- **Defect:** my slave model started its ACK pull at the 8th bit's
  rising edge; with SCL high, the pull's own SDA falling edge matched the
  START condition — the slave reset itself mid-transaction. Per the bus
  spec the receiver pulls during the low phase before the 9th clock.
- **Caught by:** tracing `pull_sda`/`mode` across the ACK window after
  the NAK path fired.
- **Criticality: LOW for the chip, HIGH as evidence.** This was a
  *peer-model* bug, and the engine was right — which is worth recording:
  when a peer check fails, the defect is in one of three places (engine
  RTL, golden, or peer), and the discipline is to trace before assuming
  which.

### Design decision — auto-clock completion timing

- The mid tick always advances the bit counter (whether or not the shift
  receives); the start tick after the last mid delivers the final falling
  edge and completes at exactly issue+CNT·BIT_PERIOD. This gives TX-only
  shifts a defined completion (an earlier draft keyed completion to RX
  samples and never terminated a TX-only shift) and full-width clock
  periods. Recorded in ISA.md.

## Synthesis re-probe (worst corner)

| Variant | Area | Δ vs W1 |
|---|---|---|
| engine + 64-word flop store | 213,091 µm² | +2.4k µm² (autock/flags/LINE_SPEC logic) |
| engine core (store removed) | 68,931 µm² | **+7.5k µm² (+12%)** (half-tick machinery, MSB muxes, stretch state) |

3 cores ≈ 207k µm² — the W1 engine-count decision (3 engines + 3 SRAM
macros) still holds with room for the 2b codecs and the W3 host bus.
**Policy: every datapath increment re-runs the probe.**

## Increment 2b — codec, stuffer, DPLL, CRC (complete)

> All seven suites green on BOTH simulators (Icarus + Verilator):
> UART TX/RX regression, SPI, I2C, usb_tx (wire decode checked against
> binascii.crc_hqx — a third, independent CRC implementation), usb_rx
> good (bit-exact 40-bit funnel, CRC verified, loops to re-arm) and
> usb_rx corrupt (sticky_crcerr, halt). Four mutants planted, four
> killed: stuff-threshold off-by-one, NRZI decode inverted, CRC feed
> inverted, destuffer threshold off-by-one (tools/w2_mutants.sh). The
> harness verifies each edit actually applied and counts kills from
> `results.xml` (F22), so a "killed" line now means a real failing run.

### What landed

- CODEC_CFG line codes: NRZ, NRZI (transition-based decode), Manchester
  TX; bit stuffer/destuffer (USB 6x1, CAN 5x), run-length persistent
  across the instruction stream; DPLL re-anchor on receive edges;
  multi-poly serial CRC (cfg 0x5/0x6/0x8) with feed-on-data-bits,
  append-through-codec+stuffer, verify-vs-residue; COND CRC_OK /
  STUFF_ERR live; sticky_stuff / sticky_crcerr outputs.
- PUSH_RX gained an IMM[1:0] ISR byte-lane select (MSB-mode multi-byte
  single-shift receives push lanes 3..1; lane 0 is the 2a convention).
- usb_tx.asm / usb_rx.asm: an NRZI packet with SYNC, PID, payload 0xFF
  (forcing stuff events), CRC-16/CCITT, DPLL lock on the sync, and
  residue verify; usb_rx receives in two logical-count shifts
  (stuffed wire bits auto-extend them — the counter counts LOGICAL
  bits, single-site decrement).

### What the process genuinely found (continuing the numbering)

- **F15 — NRZI decode must be TRANSITION-BASED, not level-comparison.**
  A level-comparison decode (sample == previous sample) silently
  mis-decodes any transition that lands in an inter-instruction gap —
  the SYNC pattern's hold bit and the PID's first bit were eaten, and
  the whole packet shifted by one. The engine now tracks `edge_seen`
  CONTINUOUSLY (even outside shifts) and decodes a bit as 0 iff a
  transition was observed since the previous sample. This is also the
  correct DPLL semantic: transitions define bit boundaries.
  **Criticality: CRITICAL.** Every NRZI/CAN receive program depends on
  it; the gap-proof property is what makes instruction-granular shifts
  viable at all.
- **F16 — shifts count LOGICAL bits; the stuffer extends them.** A
  discarded stuffed sample must NOT decrement the counter, or the
  payload's last bit is never sampled (found via a funnel-spy trace:
  the stuffed bit counted and the CRC shifted one bit early). The
  decrement is now single-site, on consumed_data only.
  **Criticality: CRITICAL** — this is what lets a 24-bit logical shift
  absorb a 25-wire-bit payload and land the next shift on-grid.
- **F17 — packet framing is alignment-critical.** The SYNC must be
  edge-first (0x01: transition on bit 0) so the WAIT edge and the first
  sample agree; a hold-first sync (0x80) shifts the whole packet. The
  natural dispatch (completion tick + 2) lands the next shift's first
  sample past the transition strobe — a half-bit walk OVERSHOOTS.
  **Criticality: HIGH** — every receive program's framing depends on
  these rules, now encoded in usb_rx.asm as the canonical construction.
- **F18 — the corrupt-packet test must verify against the GOOD
  residue.** My first corrupt test computed the residue over the
  flipped-CRC stream, so the "corrupt" verify trivially passed. The
  residue is now always the good packet's; only the wire differs.
  **Criticality: MEDIUM as a test-correctness lesson** (a check that
  cannot fail is worse than no check).
- **F19 — TX packet gaps stretch bits.** The engine's
  inter-instruction dispatch (2-4 cycles) stretches the bit period at
  every shift boundary — fine for I2C/SPI (clocked by the same
  engine) and for the wire decode (the check's segment-anchored
  decoder absorbs it), but NOT for real USB, where the host's DPLL
  tolerance is ±1.5% and 3/40 cycles is 7.5%. **Criticality: HIGH —
  a real architectural finding for the USB week:** contiguous packet
  TX needs a chaining mode (back-to-back shifts without a dispatch
  gap, or one multi-source shift per packet section). Recorded as the
  USB increment's first design item.
- **F20 — plain-Verilog portability.** Block-local reg declarations
  (SystemVerilog) passed under Icarus -g2012 and Verilator but broke
  yosys's Verilog-2005 frontend — caught by the synthesis probe, not
  the simulators. Declarations moved to module scope.
  **Criticality: HIGH for the harden** — the real flow's synthesizer
  is exactly this yosys.
- **F21 — the sed-shuffle dropped `crc_app <= 1'b1`.** Restoring the
  append flag fixed a CRC divergence the co-sim caught immediately
  (cycle 221). Lesson re-confirmed: mechanical line edits on generated
  code need the suite green immediately after.
- **F22 — the mutation harness could report a kill without mutating.**
  Found while re-running the Week-1/2 verification. Two defects: the sed
  delimiter clashed with the `//` in the stuff-threshold pattern, so the
  first mutant was never applied; and "killed" was decided by grepping
  the log for `FAIL`, which matches the `FAIL=0` summary printed by every
  *passing* run, so the unmodified design "killed" the mutant. Fixed:
  exact-string replacement through Python with an explicit
  pattern-occurrence assertion (a missing/ambiguous pattern aborts the
  run), and failures counted from `results.xml` `<failure>`/`<error>`
  children — cocotb's JUnit XML has no `failures=` attribute. Re-run with
  the corrected harness: the four mutants fail 3, 2, 1 and 2 tests
  respectively; all four are genuinely killed.
  **Criticality: HIGH as a methodology lesson** — a mutation check that
  reports a false kill is worse than no mutation check: it certifies an
  untested design.

### Synthesis re-probe (worst corner, both variants)

| Variant | Area | Δ vs 2a |
|---|---|---|
| engine + 64-word flop store | 228,798 µm² | +15.7k µm² |
| engine core (store removed) | 84,400 µm² | +15.5k µm² (+22%) |

3 cores ≈ 253k µm² + 3 SRAM macros (~90k incl. halos) + the W3 host
bus — still inside the 8×4 budget with the codecs in, but the
headroom consumed by 2a+2b (~23k µm²) confirms the W1 call to
measure every increment. The chain: W1 core 61.4k → 2a 68.9k → 2b
84.4k µm².

### Timing-admission control (prototype, in the assembler)

`tools/asm.py` now refuses: TIMED delays whose (IMM x BIT_PERIOD) < 4
(unschedulable), shift counts > 32, targets out of range, and SET_PINS
side-sets on SHIFT_IMM. The deeper per-loop analysis (prove each loop
can meet its own BIT_PERIOD, one-subscriber-per-source for the W3
bridge) is deferred to the W3 toolchain with the loader in the loop.

