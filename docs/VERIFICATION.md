# Verification architecture

> 2026-12-13. How this design is tested, what each layer actually proves, and
> what none of them prove. The rule the whole structure rests on: **two
> implementations that must agree, and a wire that trusts neither.** Commands
> and installation: `docs/SETUP.md`. A single test's behaviour:
> `docs/MANUAL_TESTING.md`.

## 1. The idea

An emulator has no oracle unless you build one. A program that produces *some*
waveform "looks right" only to the person who wrote it, so every claim here is
checked one of four ways:

1. **Differential co-simulation** — an independent Python model of the same ISA
   (`tools/golden.py`) runs cycle for cycle beside the RTL, and any divergence
   in any observable state aborts the test.
2. **A wire peer that trusts neither** — the test decodes the pin with a third
   implementation (a UART/NRZI/SPI peer written in the test), so two models
   agreeing cannot hide a shared mistake in the frame itself.
3. **Cross-simulator** — the same test runs on Icarus and Verilator; both must
   agree, which catches simulator-specific behaviour.
4. **Outside implementations** — `sigrok` decoders and third-party cocotb VIP
   (`docs/EXTERNAL_CROSSCHECK.md`) check the *standard*, not our model.

The same philosophy goes one level down: a **mutant** is a deliberately broken
RTL, and if the suite still passes, the suite is the bug.

## 2. The layers

```text
        programs/*.asm  ──asm.py──►  build/*.bin + config
                                          │
   ┌──────────────────────────────────────┴───────────────────────────────┐
   │ L0  verif/engine   one pe_engine + pe_sync                          │
   │     tb_engine.v  ↔  harness.py (WireWorld, CoSim)  ↔  tools/golden.py│
   │     17 observables compared every cycle, both simulators            │
   ├──────────────────────────────────────────────────────────────────────┤
   │ L1  wire peers inside the tests: UART frame decoder, NRZI+destuff+   │
   │     CRC, SPI mode-0 slave model, S5/A82/E5 peers                     │
   ├──────────────────────────────────────────────────────────────────────┤
   │ L2  verif/top  tt_um_protoemu = host SPI + register file + loader +  │
   │     3 engines + bridge + pin resolver (harness_top.py models the host)│
   ├──────────────────────────────────────────────────────────────────────┤
   │ L3  tools/fst_to_vcd.py → sigrok-cli decoders; cocotbext VIP         │
   ├──────────────────────────────────────────────────────────────────────┤
   │ L4  run_harden.sh → runs/wokwi/final nl + GDS → run_gl_test.sh (cell  │
   │     models, optional SDF) → run_precheck.sh (KLayout)                │
   └──────────────────────────────────────────────────────────────────────┘
```

| Layer | Runs on | Proves | Cannot prove |
|---|---|---|---|
| L0 | cocotb + Icarus/Verilator | The RTL implements the ISA **exactly**, cycle for cycle, including FIFOs, CRC, sticky flags | That the ISA is the right protocol |
| L1 | the test's own Python | The wire carries a valid frame for that protocol | Timing margins, electrical levels |
| L2 | cocotb | Host bus, loader, routes, bridge, zero-host path work **together** | Anything about a real peer |
| L3 | sigrok / cocotbext | The standard's framing (bit order, baud, stop bits, ACK, mode) | Our internal state; invented protocols |
| L4 | LibreLane + KLayout + GL sim | The *hardened artefact* behaves like the RTL under cell delays | Manufactured silicon |

## 3. L0 — the golden model

`tools/golden.py` (926 lines) is a from-scratch implementation of
`docs/ISA.md` in Python: the same state machine (`FETCH`, `EXEC`, `WAIT_DLY`,
`WAIT_COND`, `SHIFT`, `POP_WAIT`, `HALTED`), the same FIFOs, codec, stuffer,
DPLL and CRC. It knows nothing about Verilog.

`verif/engine/harness.py` drives both sides one clock at a time:

- `WireWorld` models the pin side: who drives which vpin, open-drain, pull-ups,
  contention. This matters because the engine's input is the *resolved* bus,
  not its own output.
- `CoSim.step()` advances the RTL and the model, then calls `compare()`.
- `compare()` checks **17 observables every cycle**: the three drive slots
  (level + enable), `running`, `tx_count`, `rx_count`, five sticky flags,
  `irq`, `pc`, `state`, `isr`, `osr`, `crc`. The first mismatch names the cycle
  and the signal.

That comparison is the load-bearing part: a test can pass its own assertions
and still fail co-sim, which is exactly what catches a "works for this packet"
implementation.

Cross-simulator: every suite runs with `SIM=icarus` and `SIM=verilator`. Do not
treat a green Icarus run as done; the two disagree on `always @*` sensitivity
(the bridge freeze, finding F64, was one such case).

## 4. L1 — peers that trust neither side

Each protocol test also decodes the pin independently:

- `test_engine.py` — `decode_uart()` (`tools/linecode.py`), SPI mode-0 sample
  on the clock edge, I²C START/ACK/STOP.
- `test_usb.py` — `nrzi_decode_segment()` with segment anchoring, a destuffer,
  and `binascii.crc_hqx` as the CRC oracle (`tools/linecode.py`).
- `test_madeup.py` — behavioural peers for three invented protocols; the point
  is that the peer was written from the protocol description, not from the RTL.
- `test_can.py`, `test_jtag.py`, `test_mdio.py`, `test_onewire.py`,
  `test_ir_nec.py`, `test_ws2812.py`, `test_i2s.py`, `test_ps2.py`,
  `test_midi.py` — each decodes its lane from the pad transitions (frame bytes,
  cell widths, WS/BCLK periods, slot boundaries), and where a test also reads
  a register (`RX_DATA`, IRQ) that read is a *second* check, never the oracle:
  the wire is.

The SPI-edge bookkeeping that the four SPI benches share is **one copy**:
`tools/spi_peer.py` holds `EdgeRecorder` (edge classification, MISO queue,
per-window records) and `RegisterSlave`/`SpiSlavePeer`, used by
`test_spi_modes`, `test_spi_multi`, `test_spi_chain_cosim` and
`test_codec_cpol`; `ModePeer` in the last of those is a subclass that supplies
only its hooks, not a third copy of the shift logic. The two older copies had
genuinely drifted — a cumulative `nbits` that never reset per window, and a
`mosi_change` baseline taken from cycle 0 rather than from CS — so the
consolidation removed two errors, not just lines.

If the RTL and `golden.py` share a mistake, these fail. That is the only reason
they are worth writing.

## 5. L2 — the chip top

`verif/top` runs `tt_um_protoemu`, not a slice: the host SPI slave, register
file, program loader, three engines, 4×4 bridge and pin resolver.
`harness_top.py` bit-bangs the host SPI at pin level (`spi_xfer`), so the
register map is exercised the way a Pico would exercise it.

| Module | Focus |
|---|---|
| `test_top.py` | host SPI transactions, ID/status reads, loader, bridge movement, zero-host loop |
| `test_translate.py` | protocol A → bridge → protocol B, all four sync/async combinations, rate mismatch |
| `test_cpu_port.py` | an engine program acting as the host's byte path, full duplex |
| `test_spi_modes.py` | SPI modes 0-3: SCK idle level, change/sample edge per (CPOL,CPHA), data-valid window, both roles |
| `test_i2c_target.py` | an I2C target against an independent wired-AND master: address ACK/NACK sweep, SDA stability, STOP->START, empty-FIFO liveness |
| `test_uart_parity.py` | 8E1/8O1 against a hand-written parity oracle: parity slot position and value, corruption rejected with recovery, the skew/no-idle floors, 9N1 transmit, and a held-low line asserted in both directions (no fall in front → not attended; a fall in front → the following byte is decoded from mid-frame) |
| `test_codec_cpol.py` | the SPI phasing bits co-simulated cycle-by-cycle against `tools/golden.py` (engine level) |
| `test_parity_cosim.py` | the parity programs against the cycle-exact model, including the width-1 CRC geometry and measured bit-period floors (engine level) |
| `test_spi_multi.py` | packet-chained SPI: N bytes in ONE CS window at the same half-bit grid, with the unchained pause as the negative control |
| `test_spi_chain_cosim.py` | the same claim at engine level against `tools/golden.py`: chained byte-boundary gaps equal the intra-byte gap, unchained ones do not (engine level) |
| `test_match.py` | the MATCH primitive: exact and masked byte compare against `{mask, pattern}` with the branch taken and not taken, so an address/sync filter built from it can be trusted |
| `test_mdio.py` | a clause-22 master against an independent PHY BFM: the 46-bit header judged on the wire, Turnaround release measured from `uio_oe` (not from the level), MDC period stretch, and the no-PHY path's liveness |
| `test_onewire.py` | a 1-Wire master against a DS18B20-shaped wired-AND peer: reset/presence/slot windows, ROM + scratchpad, plus late-presence and push-pull refusals |
| `test_ps2.py` | a PS/2 device in both directions: the 11-clock frame, odd parity, the inhibit rule, and five refusal cases (parity, data bit, odd-weight parity, stop, start) |
| `test_jtag.py` | a JTAG TAP: reset from every state, BYPASS and IDCODE only, an exact IR decode that sends undefined opcodes to BYPASS, and the standard Shift-IR exit (last bit clocked with TMS=1) |
| `test_can.py` | CAN 2.0A on one wired-AND pin: CRC-15 against the published check value, hardware stuffing, the ACK slot driven by the *receiver* in a real two-node exchange, the receiver's sample grid asserted against the engine's own `bit_dly` ticks (101 samples, 2-cycle bound), and refusal cases for SOF/RTR/IDE/r0/DLC/delimiter |
| `test_ir_nec.py` | IR NEC envelope: the 9.000/4.500 ms leader measured from edges, 32 slots classified by SPACE, a peer-built frame decoded, and complement/leader refusals (the bad-complement bytes are pushed and flagged, never silently dropped) |
| `test_midi.py` | MIDI electrical framing at 31250 baud: LSB-first 8N1 on the wire, a peer at ±5 % with an idle bit and contiguous windows, a missing stop bit refused, and a wrong baud not autodetected |
| `test_ws2812.py` | WS2812B cells: every cell exactly `3 × BIT_PERIOD` cycles, GRB order on a non-palindromic pixel, the reset gap from the last falling edge, and push-pull drive with the line idling LOW |
| `test_i2s.py` | I2S from one slice: BCLK recovered from edges, 32 cells per channel with the one-cycle WS→MSB delay, real word values decoded from host bytes, and the delay cell's 73-cycle pause that a continuous-clock receiver cannot frame |

Top tests instantiate the real bridge, so they catch integration bugs the
engine bench cannot: route-table mistakes, host/destination collisions, FIFO
back-pressure ending in a silent drop.

## 6. L3 — outside implementations

`sigrok` decodes a converted dump (UART, SPI, I²C; `usb_signalling` needs a
pair this build does not drive yet), and `cocotbext-*` can replace hand-written
peers. Both are optional for a normal change but mandatory before claiming a
protocol is "correct to the standard". Details and exact commands:
`docs/EXTERNAL_CROSSCHECK.md`.

## 7. L4 — the hardened artefact

| Script | What it does |
|---|---|
| `run_rtl_test.sh` | assembles **every** `programs/*.asm`, then runs the top suite |
| `run_harden.sh` | RTL → GDS through LibreLane (`LIBRELANE_TAG=3.1.0.dev8`), inside Docker or podman; `HARDEN_RESUME=1` resumes from `HARDEN_FROM` |
| `run_gl_test.sh` | copies `runs/wokwi/final/nl/*.nl.v` in, runs the top suite against IHP cell models (`GATES=yes`); `run_pls_test.sh` adds SDF |
| `run_precheck.sh` | packages the submission and runs the Tiny Tapeout KLayout precheck in its own pinned venv |

The gate-level run is where a simulation-only design usually dies: the pin
resolver and the bridge are combinational and long, and zero-delay simulation
hid their real delay.

## 8. Mutation and negative controls

`tools/w2_mutants.sh` and `tools/w3_mutants.sh` plant defects and require the
suite to go red:

| Mutant | Which check must kill it |
|---|---|
| USB stuff threshold off-by-one | `test_usb_tx_*` (stuff-bit count) |
| NRZI decode inverted | `test_usb_rx_good_packet` |
| CRC feed inverted | TX CRC vs `crc_hqx`; RX verify |
| Destuffer threshold off-by-one | `test_usb_rx_*` |
| Packet chaining disabled | `test_usb_tx_chain_no_stretch` (bit grid) |
| Bridge route 1 wrong enable | `test_translate_*` |
| Host MISO/IRQ swapped | `test_top` register reads |
| `HOST_RX_DATA` returns zero | `test_top` host RX path |
| `CODEC_CFG[10]` (CPOL) ignored | `test_spi_modes` modes 2/3 **and** `test_codec_cpol` (both must bite) |
| `CODEC_CFG[11]` (CPHA) ignored | `test_spi_modes` modes 1/3 **and** `test_codec_cpol` |
| CPOL trailing-edge level hard-wired | `test_spi_modes` (wire edges) **and** `test_codec_cpol` |
| CPHA launch compensation dropped | `test_spi_modes` (half-bit grid) **and** `test_codec_cpol` |

Firmware defects are now planted by a **script**, not by hand:
`tools/w3_mutants.sh` rewrites ten `programs/*.asm` files with exact-string
replacement (CAN receiver and transmitter, JTAG IR decode and TAP routing,
MDIO turnaround release, 1-Wire read sample, MIDI stop check, WS2812
byte-boundary cell, IR leader bound, I2S delay cell), runs the owning module
against each, and requires it to fail. The table below is the older hand-made
set: each row names the one assertion that must fail, and it is still a true
statement about those checks — `make mutants` is the machine-checked version
of the same claim for the scripted ten.

| Program defect | Which check must kill it |
|---|---|
| `uart_parity_tx` parity branch inverted | `test_uart_parity` parity slot value |
| `uart_parity_tx` append hold removed | `test_append_needs_the_hold` (3-cycle pulse, no edge at `10*BP`) |
| width-<16 CRC state left unmasked | `test_parity_cosim` (`crc` diverges from the model) |
| `i2c_target` STOP watchdog `IMM=8` | `test_target_stop_then_start_after_half_a_bit` |
| `i2c_target` `POP_TX ., 0` on an empty FIFO | `test_target_read_with_empty_tx_fifo` |

Rules learned the hard way (F22) and enforced by the scripts: the mutation is
applied by **verified exact-string replacement** (a pattern that does not occur
aborts the run), and "killed" is read from `results.xml`, not by grepping the
log — every passing run contains the text `FAIL=0`.

Negative controls elsewhere: `tools/sysgen_selftest.py` proves the toolchain
*refuses* illegal routes and pin maps; the corrupt-packet test asserts
`sticky_crcerr` and a halt; the UART dump decoded at the wrong baud produces
no data.

## 9. What is proven, and what is not

| Claim | Evidence | Not covered |
|---|---|---|
| RTL matches the ISA | 17-signal co-sim, two simulators | intention behind the ISA |
| A protocol program produces a valid frame | wire peer + CRC oracle | electrical conformance |
| Host, loader, bridge, routes work together | top suite | a real host's bus timing |
| Translation A→B preserves bytes | `test_translate`, all 4 class pairs | behaviour beyond the 16-byte budget |
| The hardened netlist behaves | GL sim, optional SDF | silicon |
| The standard's framing | sigrok / cocotbext | invented protocols |
| Timing closes | STA in the harden (`WNS`) | dynamic behaviour |
| Tests are not vacuous | 22 scripted mutants (4 in `w2`, 18 in `w3`), 10 of them program defects, plus refusals and corrupt inputs | mutants you did not think of |

Not used, deliberately: UVM, a commercial simulator, formal property checking.
Behavioural coverage is named tests plus the wire peers; there is no code
coverage number, and none is quoted.

## 10. Running it

```bash
# in WSL, after `source env.sh`
bash tools/verify_w1w2.sh          # engine suites + 4 mutants + synth probe
bash run_rtl_test.sh               # assemble every program, top suite
bash run_harden.sh                 # GDS + STA  (hours; needs the image)
bash run_gl_test.sh                # gate-level
bash tools/wave.sh uart_tx         # one FST + GTKWave
python3 tools/fst_to_vcd.py build/waves/uart_tx.icarus.fst
sigrok-cli -i build/waves/uart_tx.icarus.vcd -I vcd --show
```

## 11. Adding a test

1. Add the program to `programs/` and to `run_rtl_test.sh`'s assembly loop is
   automatic (`programs/*.asm`); the engine bench loads from `build/`.
2. Write the test against `load_and_start` + `CoSim` so every cycle is compared
   — never against the RTL's pins alone. In the chip-top bench, use
   `harness_top.eng_base(eng)` for the register base and
   `rx_count(sim, eng, ext_in=...)` / `rx_count_from(status)` for the RX FIFO
   depth: the base (`0x10 + 0x10*eng`) and the `{head[7:0], 2'b0, count[5:1],
   full}` layout of `+0xC` are now defined once, in the harness, and a
   hand-rolled `(status >> 1) & 0x1F` is the drift this removed (the top's
   FIFO is 8 deep, so the count saturates below the field width).
3. Add a wire peer for the frame, not just byte assertions.
4. Run both simulators.
5. If the change is to the datapath, add a mutant that the new test must kill.
6. If the change is visible on the wire, add the `sigrok` decode to
   `docs/EXTERNAL_CROSSCHECK.md` and run it once.
