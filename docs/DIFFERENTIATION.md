# Differentiation — what already exists, and what this branch adds

> 2026-12-13. A prior-art sweep for the Jane Street protocol-emulator brief,
> and the honest statement of what this branch does differently. Written
> because a judge — and a reader — will ask "who else built this?" before
> "what is new here?". Method and its limits are at the end.

## The brief, and its entries, are public

The competition is [Jane Street's protocol emulator ASIC](https://tinytapeout.com/competitions/jane-street-tt-protocol-emulator/)
(8×4 tiles, IHP CMOS5L, submissions close 18 Jan 2027, fabbed on the March 2027
shuttle). So "a programmable engine that wiggles pins" is the *brief*, not a
novelty, and several entries are public.

GitHub topic [`protocol-emulator`](https://github.com/topics/protocol-emulator)
listed **13 repositories** on 2026-12-13. Descriptions quoted, architectures
only where the repository states one:

| Repository | What it says it is | Relation to us |
|---|---|---|
| `mrnathanhumphrey-droid/protocol-emulator-asic` | table-driven; one engine, five lanes under non-preemptive EDF, SRAM program store, PIT | **the closest relative** — this is the project our `reference_project/` checkout is, and our ISA descends from it |
| `juanmaneo/protocol_emulator` ("Matriochki") | bit-slices → byte lanes → 32-bit CPU, eFPGA + 64×16 SRAM + eTPU; several language implementations | same brief, a CPU-and-fabric answer; no PnR yet by its own status |
| `rajesh963/loom-protocol-emulator` | "4 threads + hardware event scheduler", UART/SPI/I2C/USB-LS/Ethernet-class | threads + event scheduler, i.e. the isolation family |
| `toshalkumbhar8979-design/Proteus` | "8-bit CPU with exact-cycle pin and timing instructions, 256-word program memory, triggered capture buffer" | small CPU + capture, the classic form |
| `shadow30812/tt-pex-jsc` | "firmware-defined I/O engines for UART, SPI, I2C, USB LS, NEC IR, CAN" | firmware-defined engines |
| `pragyaangaur/linecraft` | "learns new wire protocols from software and proves its line codes decode correctly" | inference/learning, not forwarding |
| `pouyahatami/protocol-emulator-asic` | "firmware-programmable deterministic protocol-emulator ASIC" | same family |
| `ColonelToad/janus` | "reprogrammable 32-bit protocol emulator ASIC" | same family |
| `LOVE4KIMCHAEWON/pinscript-asic` | "SPI-programmable 8-pin protocol I/O processor for UART, SPI, I2C" | minimal pin-level processor |
| `OliverKlug/sophos-protocol-emulator` | "UART/SPI/I2C firmware, capture/replay", 6×4 tiles | firmware + capture |
| `AKLN0401/Nuntius` | "Cat on a Chip" | no architectural claim in the description |
| `satyaammu93/jane-street-asic-2026` ("Tempo") | programmable protocol emulator, UART/SPI/I2C firmware | same family |
| `raphaelroshan/jane-street-asic-lab` | "learning-first" | same family |
| `sjrai007/gp_pae` | "General Purpose Protocol ASIC Emulator" | same family |

**Outside the competition**, the same *mechanism* ships in silicon and on
FPGAs, and the same *function* ships as a product:

- **RP2040 PIO** (8 state machines, shared 32-instruction store, per-SM
  dividers) and **TI Sitara PRU-ICSS** (two cacheless 32-bit cores) — the
  isolation family. `reference_project/COMPARISON_RP2040_PIO_SITARA_PRU.md`
  compares them to this architecture axis by axis.
- **Host-driven FPGA tools** — Glasgow Interface Explorer, Bus Pirate 5,
  GreatFET: the same job, with the sequencing in gateware and the policy on a PC.
- **Commercial ASSPs for the bridge itself** — NXP **SC16IS740/750/760**
  (SPI/I²C↔UART, 64-byte FIFOs, 4 Mbit/s SPI, 15 on the 760) and Microchip
  **MAX3100**. Fixed-function: one protocol pair, no reprogramming.

## What this branch actually differs on

Claims that can be checked in this repository, each with its evidence:

1. **Three independent engine slices, one program each**, instead of one
   engine carrying many lanes or threads. `pe_top.v` instantiates `u_e0`,
   `u_e1`, `u_e2`, each with its own store, its own pin maps and its own
   `ENG_CTRL`. Cost and reason: `docs/SRAM_VARIANT.md`; the ISA has no
   multi-lane program format, so an endpoint *is* an engine.
2. **A 4×4 byte crossbar in hardware** — `ROUTE0..3` + `BRIDGE_EN`, one
   source per destination, per-engine 8-deep TX/RX FIFOs
   (`docs/HOST_INTERFACE.md`). The reference explicitly has **no
   engine-to-engine data path**: its lanes coordinate in *time* via flags,
   and every byte goes to or from the host. This is the main architectural
   difference, and it is what makes a zero-host translation possible.
3. **A measured bidirectional bridge**, not just a one-way demo. A
   full-duplex mode-0 SPI slave (`programs/spi_slave_io.asm` — MISO driven by
   `SHIFT_OUT ., 1`, per-bit watchdog with a `RESYNC` path) feeding and
   draining two routes at once; `test_translate_spi_uart_both_directions` and
   `test_translate_spi_slave_resyncs_after_abort` in the top suite (17/17 at
   the time of this run; `MADEUP_PROTOCOLS.md` records 15/15 from an earlier
   one — read `results.xml` for the current count).
4. **An SRAM program store with a synchronous two-port fetch.** The macro is
   `RM_IHPSG13_2P_64x32_c2`, port A fetches, port B loads *and* prefetches
   the chained successor; the fetch gains a cycle (`S_FETCH2`), matched
   cycle-exactly in `tools/golden.py`. Note: **having an SRAM is not unique**
   — the reference has one in v2 (256×32). The difference is the two-port
   arrangement and the prefetch, not the presence of a macro.
5. **A translator, not only an emulator.** Because an endpoint is one engine
   and the payload path is the crossbar, two endpoints plus two routes convert
   protocol A to protocol B with **no host in the payload path** — so the same
   die that emulates one protocol also *checks* one against another. A pass is
   a byte-level differential test across a foreign protocol, which is the
   cheapest way to prove a new protocol image works before any peer hardware
   exists. Recorded in `docs/CAPABILITY_TRANSLATOR.md`; the wiring rules are
   `docs/TRANSLATION_TOPOLOGY.md`.

## What we do **not** claim

- **No analysis layer.** The reference proves worst-case response times with
  pyRTA and Lean over a non-preemptive EDF schedule. This branch has three
  fixed engines and no schedulability argument; its timing claim is the
  harden's STA, not a proof.
- **No protocol inference.** No PIT, no CRC-polynomial recovery.
- **No CRC-32, no parallel PHY.** The CRC LFSR is 16 bits, and the engines
  are 1-bit sequencers: MII/RMII are out of reach by construction
  (`docs/ARCH_REVIEW.md`, `docs/LIMITATIONS.md`).
- **No USB device stack.** Packet-level reflexes only. The signalling half
  (a real J/K/SE0 pair) has a plan in `docs/USB_LS_PAIR_MODE.md`; the
  transaction layer is not designed.
- **No novelty claim on the ISA.** Action words, `POP_TX`/`PUSH_RX`,
  `WAIT_COND`, lanes — this lineage is public in the reference repository and
  we say so.

## Could a competitor build this?

Yes — and that is the point of stating it. The crossbar is one combinational
block and two FIFOs per engine; the duplex slave is 51 program words. The
defensible positions are the *measurements* (the reference's own numbers for
what happens without a crossbar, ours for what happens with one) and the
harden, not the topology alone.

## Method, and what this sweep does not prove

- **GitHub topic only.** This covers repositories that added the topic; an
  entry that never tagged itself is invisible to it (Matriochki, for example,
  was found by a text search, not by the topic list).
- **Tiny Tapeout's own index has nothing to show yet.** The
  [chips page](https://tinytapeout.com/chips/) lists shuttles up to **IHP 26b**;
  the March 2027 shuttle has not been fabbed, so no submission is listed
  there. The public record for this brief is GitHub, a blog series
  ([jessicaruan.com](https://jessicaruan.com/posts/jane-street-asic-design-p1))
  and the competition page.
- **A negative result is not proof of absence.** Absence of a public design
  with three engine slices + an SRAM store + a byte crossbar is what this
  sweep found on 2026-12-13; it is a bounded search, not a claim that nobody
  else has one in private.
