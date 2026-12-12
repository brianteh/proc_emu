# Review of the idea_*.md Architecture Documents

> Recorded 2026-12-12, after reading `idea_1.md` … `idea_7.md`,
> `example_implementation_1..4.md`, and `possible_task.md`.
> Status at review time: the smoke design (fixed UART TX) had already passed the
> full local flow — RTL cocotb, LibreLane harden (LVS/DRC clean, timing closed
> every corner at 50 MHz), gate-level simulation, and the Tiny Tapeout precheck
> (10/10, full KLayout SG13CMOS5L DRC). So every claim below is judged against
> a flow that is proven on this machine, not assumed.

## Verdict

**Adopt this architecture.** It replaces the earlier `ARCHITECTURE_PROPOSAL.md`
option C ("bit-cell microsequencer"). The core design — **N isolated microcoded
EFSM engines + shared protocol-assist primitives (line codec, bit-stuffer,
DPLL edge-rebase timer, multi-poly CRC) + per-engine FIFOs with a bridge mux**
— is the right answer to this competition for three reasons:

1. **Differentiation.** "Determinism by isolation" (idea_1's table) is a
   legitimately different machine from the reference's EDF-scheduled shared
   engine, and the protocol-assist primitives directly answer the FAQ's judging
   hint: *"For USB and Ethernet, the more of the protocol work (line coding,
   CRC, clock recovery) your chip does itself, the better."*
2. **The hardware bridge is the unique demo.** SPI↔UART / I²C↔USB conversion
   with zero host involvement (idea_4/idea_6 crossbar) is something neither the
   reference nor RP2040 PIO does. It is the "show us anything your architecture
   makes possible that we haven't thought of" moment.
3. **It fits the judgeable evidence model.** Per-engine isolation makes each
   engine verifiable alone; the primitives are shared blocks whose correctness
   can be pinned with targeted mutation-tested checks.

The side-set + COND/TARGET encoding (idea_6) is a genuinely good ISA: the
WAIT_COND-with-timeout + rebase-in-side-set pair is the reference's best idea
(reactive ARM with fallthrough) rebuilt per-engine where it needs no scheduler.

## What the documents get right

| Element | Assessment |
|---|---|
| 3 isolated microcoded EFSMs (idea_4's sweet spot) | Correct engine count reasoning; matches the 19-pin protocol budget |
| ISA: 16 opcodes, 5-bit COND, side-set, 8-bit TARGET | PIO-proven shape, improved with per-engine timeout/rebase semantics |
| Line codec / bit-stuffer / DPLL / multi-poly CRC primitives | The reason USB-LS and 10BASE-T are feasible at 60 MHz at all (idea_7's division-of-labor tables are correct) |
| 4-wire SPI host on ui_in[2:0] + uo_out[1:0] only | Correctly avoids the uio Pmod-contention trap of the nibble-load alternative; the comparison in idea_3 is sound |
| Hardware pin-class guard + sticky CONFIG_ERR | ASIC-correct; gives a judge-visible safety assertion (open-drain never drives 1) |
| 60 MHz timing math | 40 cyc/bit USB-LS exact; 6 cyc/bit 10BASE-T; 521 for 115.2k baud — all correct |
| "Unseen protocol" test suite (idea_6 §5) | Directly answers the #1 judging criterion; keep it central |
| Pmod honesty (idea_7) | Pull-ups, TCAN332, passive USB resistors, MagJack + comparator — the docs know the chip has no analog, and say so |

## Corrections required before RTL (all applied in `docs/ISA.md` / build)

1. **`example_implementation_3.md` uses the wrong PDK.** It configures the
   SG13G2 macro (`RM_IHPSG13_1P_256x32_c2_bm_bist` from `sg13g2_sram`) and a
   hand-copied `DIE_AREA`. The competition targets **CMOS5L**: the correct
   recipe is Tiny Tapeout's `ttihp-cmos5l-sram-example` with the
   `ExtendPowerStripes` PDN step (idea_2 absorbed the Metal4 caveat correctly —
   but the concrete config in example_3 does not match it). Nothing from
   example_3's config may be copied verbatim; the TT template flow (already
   proven here) computes the die area from `info.yaml`.
2. **Engine count / program-store geometry was undecided and internally
   inconsistent.** idea_4 leans 3 engines; idea_6's ISA assumes a 256-word
   space; the 2-macro/4-engine layout gives 128 words per engine; 3 engines ×
   256 words = **three** macros, not two. Resolution: decide from **synthesis
   data**, not prose (the Week-1 experiment exists for exactly this).
3. **Area estimates are optimistic.** Each engine carries its own
   codec/stuffer/DPLL/CRC instance (idea_2's own table hides this under
   "Included above"), plus 6 × 16-deep FIFOs, SPI slave + register file, bridge
   mux, SRAM keep-out halos. idea_4's own warning (4 engines → 70–78 %
   utilization) is the number to trust. Corollary: FIFO depths are
   synthesis-tunable, not fixed at 16.
4. **"1-cycle deterministic execution" will in practice be a fetch→execute
   pipeline.** SRAM-read → decode → execute in one 16.67 ns cycle at the slow
   corner is the design's critical loop; the reference needed prefetch
   buffering for exactly this. Steady-state throughput is still one instruction
   per cycle. The ISA doc must promise that, not single-cycle *fetch*.
5. **The "crossbar" is a mux.** Two engines subscribing to one RX source is a
   pop conflict with no arbitration in the sketched RTL. Resolution: **one
   subscriber per source, enforced statically by the assembler/loader**, with a
   named error. (Cheap, sound, and a nice "toolchain refuses impossible
   configurations" write-up point.)
6. **10BASE-T RX is the weakest electrical claim.** Differential Manchester
   through ~10 ns pads into 3-cycle half-bit sampling is plausible but
   unproven, and the demo board crystal measured +92 ppm vs Ethernet's ±100
   ppm. Resolution: **demonstrate TX + physical loopback** (idea_7's own
   full-frame loopback test is the right primary config), document the
   comparator (TLV3502-class) Pmod path as the real-cable configuration, keep
   the optional ±50 ppm oscillator input on ui_in[7].
7. **The FPGA prototype stage was missing entirely.** We have a board; the
   reference's recorded bench witnesses (logic-analyser captures re-checked in
   CI) were among its most persuasive artifacts. Week-4 of the build plan
   reserves real time for bench evidence.
8. **Verification plan mis-weighted for 5 weeks solo.** UVM+RAL is heavyweight;
   the judge-relevant core is: cocotb with behavioural peers written from
   datasheets, the unseen-protocol test, GLS (already proven in this flow),
   X-propagation check, the open-drain SVA — plus the reference's two *method*
   ideas which are free to adopt: every check must fail on a deliberately
   broken design, and two simulators compared cycle-exact (Icarus + Verilator,
   both installed). UVM is demoted to "optional stretch".
9. **Missing: a golden model.** The docs lack an independent executable model
   of the ISA. A cycle-accurate Python engine model doubles as the assembler's
   test oracle and as the second implementation the RTL is co-simulated
   against — added to Week 1.
10. **Missing: timing admission control in the toolchain.** The assembler
    should *refuse* any program whose per-engine loops cannot meet their own
    BIT_PERIOD, naming the offending instruction — "reprogrammable within its
    timing" becomes something a judge can run, not take on trust. Added to the
    toolchain backlog (post-Week-1 once the golden model exists).
11. **Minor:** idea_1's 96–100 MHz clock was correctly superseded by 60 MHz in
    idea_2 — audit anything downstream for stale >60 MHz assumptions.
    `SET_PINS`'s "jump to TARGET (= PC+1)" idiom is redundant with side-set on
    other opcodes; kept for I²C-style multi-pin atomic updates.

## Adopted build order (from this review)

| Week | Milestone | Exit condition |
|---|---|---|
| 1 | ISA freeze (docs/ISA.md), assembler + golden model, engine-0 RTL (core opcodes, no codec), synthesis experiment | UART TX/RX programs co-sim RTL vs golden, cycle-exact; mapped-cell data decides engine count / SRAM-vs-flops / FIFO depths |
| 2 | Codecs, stuffer, CRC, DPLL; UART/SPI/I²C programs; cocotb suites + mutation-tested checks | Three protocols green in sim on all engines |
| 3 | Host SPI slave + FIFOs + bridge mux; SPI↔UART bridge demo; USB-LS program | Bridge demo runs without host; USB-LS packet reflexes in sim |
| 4 | FPGA bench witnesses; JTAG or CAN program; first full harden of record @ 60 MHz (SRAM macros + ExtendPowerStripes); GLS | Timing closed, precheck clean, bench captures recorded |
| 5 | 10BASE-T TX + loopback if area allows; write-up, Pmod docs, README | Repo public, submission form in |

The reference (`../reference_project/`) remains exactly that: a source of
*methods* (mutation-tested gates, two-simulator traces, registered macro
inputs, recorded bench witnesses) and never of design.
