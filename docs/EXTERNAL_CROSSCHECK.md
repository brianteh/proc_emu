# External cross-check — decode with somebody else's implementation

> 2026-12-13. `docs/CAPABILITY_TRANSLATOR.md` §2 says a translation pass proves
> agreement between two programs *we* wrote. This note is how to break that
> circle: a protocol decoder, a third-party cocotb VIP, or a real peripheral,
> none of which knows anything about our RTL, our golden model or our peers.
> Three tiers, cheapest first, with the exact commands for this repo.

## The two questions a cross-check answers

| Question | Answered by |
|---|---|
| Does my sender produce bits that my receiver can decode? | our other engine, a second chip, or any decoder |
| Does my sender produce bits the **standard** specifies? | something that did not come from our microcode |

Tier 1 answers the second at the spec level. Tier 2 replaces our hand-written
peers with a third-party implementation. Tier 3 puts a real clock and a real
peripheral on the wire. A second chip answers neither on its own — it answers
the first question under independent timing, which is why it is complementary
rather than redundant.

## Clock arithmetic first — three different clocks

Every timing constant in this repo is in **cycles**, so the baud a decoder must
be told depends on which clock produced the capture:

| Context | Clock | `BP = 521` means |
|---|---|---|
| Simulation benches (`tb_engine.v`, `tb_top.v`: `always #5 clk`) | **100 MHz** (10 ns period) | 191.9 kbaud |
| ASIC harden of record (`src/config.json`, `CLOCK_PERIOD 16.667`) | **60 MHz** | 115.2 kbaud |
| FPGA bench (`fpga/z7010_top.v`, `CLK_HZ 50_000_000`) | **50 MHz** | 96.0 kbaud |

This is the trap that a two-chip test with *identical* constants hides: both
ends compute 96 kbaud, agree, and pass. A PC UART at 115200 is the observer
that does not. Decode a simulation dump at the simulation baud
(`100e6 / BP`), not at the chip baud.

## Tier 1 — sigrok on dumps you already have

No new RTL, no new Python. `libsigrokdecode` is an independent implementation
of UART/SPI/I²C/CAN/JTAG, and `sigrok-cli` reads VCD.

Where the dumps are:

| Bench | Dump | Dumped by |
|---|---|---|
| `verif/engine` | `tb_engine.fst` | `verif/engine/tb_engine.v:92-93` |
| `verif/top` | `tb_top.fst` | `verif/top/tb_top.v:38-39` |
| one kept case | `build/waves/<case>.<sim>.fst` | `tools/wave.sh` |

```bash
# FST -> VCD. fst2vcd declares every module parameter as $var parameter, and
# sigrok's VCD importer rejects that type ("Unsupported signal type:
# 'parameter'"), so a raw `fst2vcd x.fst > x.vcd` decodes nothing.
# tools/fst_to_vcd.py wraps fst2vcd and strips those declarations.
python3 tools/fst_to_vcd.py build/waves/uart_tx.icarus.fst
#  -> build/waves/uart_tx.icarus.vcd  (dropped 59 parameter decls, 59 ids)

# list the channels the VCD actually contains, then copy the exact names
sigrok-cli -i build/waves/uart_tx.icarus.vcd -I vcd --show
```

**Getting a VCD that sigrok will actually read.** `tools/wave.sh` captures
FST (`build/waves/<case>.<sim>.fst`). The sigrok-cli in this dev shell (0.8.0
unstable) refuses the file outright with `Unsupported signal type: 'parameter'`
once it has been converted, because iverilog emits every module parameter as a
`$var parameter`. Two steps are therefore needed, and skipping either one
produces a "protocol bug" that is really an import failure:

```bash
# 1. a VCD without -fst: iverilog writes VCD into tb_engine.fst (the filename
#    is fixed in tb_engine.v), so capture it directly instead of converting.
cd verif/engine && make -B SIM=icarus FST= COCOTB_TEST_MODULES=test_engine \
    COCOTB_TEST_FILTER=test_spi_master_matches_golden
cp tb_engine.fst ../../build/waves/spi.icarus.vcd
# or, from an existing FST: fst2vcd build/waves/spi.icarus.fst -o out.vcd

# 2. strip the parameter declarations (no signal information is lost)
python3 tools/vcd_strip_params.py out.vcd out.clean.vcd
```

Decoder options and channel names are below. Verified 2026-12-14 against fresh
dumps produced this way: UART decodes `A7 53 00`; I2C decodes Start, address
write, data `77`, repeated Start, address read, and the read byte; SPI decodes
both directions at 8 bits per CS window.

Channel names are the VCD scopes joined with `.`; a multi-bit vector appears as
one channel per bit. In the engine bench they are `tb_engine.drv_data_lvl`,
`tb_engine.drv_clk_lvl`, `tb_engine.drv_aux_lvl`, and `tb_engine.sync[N]` for
the resolved input bus; in the top bench, `tb_top.dut.u_top.u_e0.drv_data_lvl`
and `tb_top.dut.u_top.raw[N]`. Confirm every name with `--show` rather than
trusting the guess: an unknown channel either errors or decodes nothing, and
both look like a protocol bug from the outside.

```bash
# UART transmitter: the uart_tx case runs at BP=16 -> 100e6/16 = 6.25 Mbaud.
# (Tests scale BIT_PERIOD; the program's own default 521 is the 60 MHz value.)
sigrok-cli -i build/waves/uart_tx.icarus.vcd -I vcd \
  -P uart:rx=tb_engine.drv_data_lvl:baudrate=6250000:data_bits=8:stop_bits=1 \
  -A uart=rx-data

# UART receiver: decode the INPUT line at the mapped vpin (uart_rx.asm:15
# maps DIN to vpin 3, hence sync[3]). The checked-in dump is BP=16 -> 6.25
# Mbaud; the current test uses BP=64, so a regenerated dump is 1.5625 Mbaud.
sigrok-cli -i build/waves/uart_rx.icarus.vcd -I vcd \
  -P uart:rx=tb_engine.sync[3]:baudrate=6250000:data_bits=8:stop_bits=1

# SPI: SCLK edges carry the timing, so no baudrate is needed. MOSI/SCLK/CS are
# driven by the engine; MISO is the test peer's line, so decode it from sync
# at the mapped vpin (spi_master.asm:11-15 maps DIN to vpin 3). Decoder options
# go in the SAME -P spec, colon-separated; a second -P adds a second decoder.
sigrok-cli -i build/waves/spi.icarus.vcd -I vcd \
  -P spi:clk=tb_engine.drv_clk_lvl:mosi=tb_engine.drv_data_lvl:cs=tb_engine.drv_aux_lvl:miso=tb_engine.sync[3]:cpol=0:cpha=0:bitorder=msb-first:wordsize=8

# I2C: decode the resolved bus levels. i2c_master.asm maps SDA to vpin 5 and
# SCL to vpin 6 (programs/i2c_master.asm), so decode sync[5]/sync[6]. vpins
# 0..4 are ui_in reads and cannot be driven (src/pe_top.v:609-622), which is
# why the master's own open-drain lines sit in the uio bank.
sigrok-cli -i build/waves/i2c.icarus.vcd -I vcd \
  -P i2c:scl=tb_engine.sync[6]:sda=tb_engine.sync[5]
```

Verified against this repo's dumps on 2026-12-13 (the outputs are the cases'
own expected bytes, from `tools/wave.sh`):

| Case | Command | Decoded | Verdict |
|---|---|---|---|
| `uart_tx` | UART, 6.25 Mbaud | `A7 53 00`, each with start/stop | pass |
| `uart_rx` | UART on `sync[3]`, 6.25 Mbaud | `3C C3 5A`, one `Frame error` between `C3` and `5A` | pass (error is the stimulus, see below) |
| `spi` | SPI mode 0, 8-bit | MOSI `A5 5A`, MISO `C3 3C` | pass |
| `i2c` | I²C on vpins 4/5 | Start, write `0x50`+ACK, `77`+ACK, Sr, read `0x50`+ACK, `5A`, NACK | pass |
| negative control | `uart_tx` at **115200** instead of 6.25 Mbaud | one start bit, no data | fails as it should |

Two things the first run found, both worth keeping:

- **The `uart_rx` dump is stale relative to its test.** Start bits sit 1.92 µs
  apart, i.e. a 160 ns bit period = `BP 16`, but
  `verif/engine/test_engine.py:69` now uses `BP = 64`. Decode the artifact at
  6.25 Mbaud; a regenerated dump must be decoded at **1.5625 Mbaud**. A dump
  whose `BP` has drifted from the source is indistinguishable from a protocol
  bug until the bit width is measured, which is the same lesson as the clock
  table above, one level deeper.
- **The `Frame error` in `uart_rx` is deliberate.** The stimulus injects a
  `BP/4`-wide false start before the third frame (`test_engine.py:89-92`), and
  `uart_rx.asm` checks the middle of the start bit to reject it. A strict UART
  decoder reports exactly that: start bit, garbage, frame error, resync on the
  real start. Do not "fix" it.

USB is **not** covered by this tier, and one line cannot make it so:
`usb_signalling` requires both `dp` and `dm` (checked with `--show`). The
states are defined on the *pair* — low-speed J is DP=0/DM=1, K is DP=1/DM=0,
SE0 (which carries EOP and reset) is both 0 — so with only DP, J and SE0 are
indistinguishable, and synthesising `dm = ~dp` turns every SE0 into J: symbols
decode, packets never end.

The chip has two drive slots (`DATA`/`CLK`) and two inputs (`DIN`/`CIN`),
and the RTL already detects SE0 (`C_USB_SE0`, `pe_engine.v:347`). What it does
**not** have is per-bit drive of the second line: `tx_drive_bit` writes only
`DATA`, and side-sets apply once per instruction, while a low-speed bit moves
D- between driven-low (K) and released-high (J). The bit stream is also owned
by the hardware stuffer, so a program cannot predict the stuffed bits in order
to drive the pair itself. `LINE_SPEC 2` (USB SE0/EOP) is still a
`sticky_config` halt (`pe_engine.v:938-945`). So USB-LS signalling needs a
small RTL addition (a differential codec mode emitting J/K/SE0) *and* program
work — it is not program-only, as `docs/DIFFERENTIATION.md:94` already says
("No USB device stack. Packet-level reflexes only"). The implementation plan
is `docs/USB_LS_PAIR_MODE.md`. Until then
`nrzi_decode_segment` in `tools/linecode.py` (used by
`verif/engine/test_usb.py`) is the check, and it is ours.

Two harmless messages appear on stderr and are not failures: "Suspiciously
low overall change rate" (the dump is a 1 ps timescale because `fst2vcd` writes
the simulator's precision, so sigrok suggests downsampling) and, under
PowerShell, `NativeCommandError` wrapping those lines. Redirect stderr
(`2>$null`) when piping annotations.

Useful flags: `-L` lists decoder IDs; `--protocol-decoders <id> --show` lists
that decoder's options for your installed version; `-B uart=rx` writes raw
bytes; `--protocol-decoder-meta` prints decoder meta such as the baud it
measured. The UART decoder reports start/stop/parity errors and the sample
point it used — checks our golden model does not implement.

Reading the **receive** side: decode `raw` (or `sync`) at the mapped vpin, not
`drv_data_lvl`, because a received bit was never driven by this engine.

Limits: the decoder assumes ideal sampling at the nominal baud. It validates
framing, bit order, baud, parity and stop bits; it says nothing about our
synchroniser latency or setup/hold margin.

## Tier 2 — a third-party cocotb VIP as the peer

Replaces `Sync5Peer`-style hand-written peers with code nobody here wrote.

| Package | License | Classes | Use |
|---|---|---|---|
| `cocotbext-uart` | MIT | `UartSource`, `UartSink` | Peer for `uart_tx` / `uart_rx`; can inject framing and parity errors |
| `cocotbext-spi` | MIT | `SpiBus`, `SpiConfig`, `SpiMaster`, `SpiSlaveBase` | `SpiMaster` clocks `spi_slave_io`; a `SpiSlaveBase` subclass answers `spi_master` |
| `cocotbext-i2c` | MIT | `I2cMaster`, `I2cDevice`, **`I2cMemory`** | Master for `i2c_master`; `I2cMemory` is a downloadable **EEPROM device model** — the honest test of the emulator role |

Install into the same environment as cocotb 2.1.0:

```bash
pip install cocotbext-uart cocotbext-spi cocotbext-i2c
python -c "import cocotbext.uart, cocotbext.spi, cocotbext.i2c; print('ok')"
```

**Version traps, both real:**

- `cocotb 2.0` removed `cocotb.clock.BaseClock`, and `cocotbext-spi 0.5.0`
  imports it. Use **`cocotbext-spi >= 0.6.2`**, or add the three-line shim at
  the top of the test module. `test/requirements.txt` pins `cocotb==2.1.0`.
- The two SPI APIs differ: `0.3.x` takes `SpiSignals(sclk=, mosi=, miso=, cs=)`;
  `0.6.x` takes `SpiBus.from_entity(dut)` / `from_prefix(dut, "spi0")` plus a
  `SpiConfig(word_width=, sclk_freq=, cpol=, cpha=, msb_first=)`. `cocotbext-uart`
  likewise mixes `baud=`/`baudrate=` and `read`/`recv` between releases. Read
  the installed docstring, do not copy an example from the internet.

Integration: the harness drives pins as integer vectors (`ext_in`/`ext_uio` in
`verif/top/harness_top.py`), while these models attach to *named signals*. The
cheapest bridge is a small bench exposing the engine pins by name:

```verilog
// verif/engine/tb_xcheck.v (sketch): one extra line, merged over the pins the
// cocotb driver already owns, so the existing harness keeps working.
reg         ext_in = 1'b1;                                  // model -> engine
wire [18:0] raw    = pins | (ext_in ? (19'd1 << 3) : 19'd0); // vpin 3 = DIN
wire        uart_tx = dut.drv_data_lvl;                     // engine -> model
```

Then `UartSource(dut.ext_in, baud=6250000)` and
`UartSink(dut.uart_tx, baud=6250000)` in a new `test_xcheck` module, run with
`make COCOTB_TEST_MODULES=test_xcheck`.

Limits: ideal timing (nominal baud, zero jitter, zero clock offset). It checks
our implementation against another implementation, not against the physics.

## Tier 3 — someone else's implementation on real hardware

| Tool | Cross-checks | Notes |
|---|---|---|
| USB-UART adapter + `pyserial` | UART framing, stop bits, baud | The observer that catches the 60/50 MHz constant trap |
| RP2040/Pico (`uart`, `spi`, `i2c` SDK examples, PIO) | Real SPI/I²C master or slave with its own clock | Best value per board: a real peripheral, not a model |
| Pi `spidev`, `i2c-tools`, `can-utils` + MCP2515/CANable | SPI, I²C (ACK, clock stretching), CAN | `i2cdetect`/`i2ctransfer` are independent of our program |
| A Verilog peer core in simulation | RTL-vs-RTL on the wire | `ayoub-ac/spi-fpga-core` is **GPL-3.0** — check before shipping; Forencich's `verilog-uart`/`verilog-spi` are MIT |

This is the only tier that exercises clock offset, wire delay and turnaround —
the three things a single-die loop idealises (`docs/FLOW_CONTROL_STAGES.md:312`:
"One clock domain. Both engines share the 60 MHz clock").

## Coverage honestly

| | Tier 1 (decoder) | Tier 2 (VIP) | Tier 3 (hardware) | second chip |
|---|---|---|---|---|
| Framing / bit order / baud | **yes** | yes | yes | no |
| Our RTL vs an independent implementation | no | **yes** | yes | no |
| Clock offset and wire delay | no | no | **yes** | yes |
| Turnaround / back-pressure | no | partly | **yes** | yes |
| Protocols nobody modelled (S5, A82, E5, 10BASE-T TX) | no | no | no | yes (self-consistency only) |

No tier covers invented protocols at the spec level; for those the cross-check
is a decoder written from the datasheet by someone who did not write the
program, or a second chip plus a logic analyser and an argument.

## Checklist

1. Tier 1 on an existing dump **before** writing a new test: `fst2vcd`, then
   UART or SPI at `100e6 / BP`. If it disagrees with `tools/golden.py`, one of
   them is wrong — read the datasheet before changing either.
2. Tier 2 only after Tier 1 agrees: `I2cMemory` for the emulator role,
   `SpiMaster` for the slave, `cocotbext-uart` for the UART pair.
3. Tier 3 before any claim about interoperability: 115200 from a real adapter
   at the 60 MHz constant, not `BP` that both of our ends happen to share.
4. Record which clock every number was decoded at. Three clocks are in play;
   a baud without a clock is not a measurement.

## Environment

State verified in this workspace on 2026-12-13:

| Component | Where | Notes |
|---|---|---|
| `sigrok-cli` 0.8.0-git | `C:\Program Files\sigrok\sigrok-cli\sigrok-cli.exe` | from the official nightly `x86_64-release-installer.exe`; the install directory is on the **user** `PATH` (a new shell picks it up) |
| libsigrokdecode 0.6.0-git | bundled with the above | decoders `uart`, `spi`, `i2c`, `can`, `jtag` present; input formats include `vcd`; embedded Python 3.4.4 for decoders |
| `fst2vcd` 3.3.104 | WSL Ubuntu 22.04, `/usr/bin/fst2vcd` | `apt-get install -y --no-install-recommends gtkwave`; `tools/fst_to_vcd.py` finds it on `PATH` |
| `tools/fst_to_vcd.py` | this repo | wraps `fst2vcd` and strips `$var parameter`, which this sigrok build rejects |

Decoder option names for this build, read from `--show` rather than copied from
a README: UART `baudrate`, `data_bits`, `stop_bits`, `parity`, `bit_order`,
`format`, `sample_point`; SPI `cs_polarity`, `cpol`, `cpha`, `bitorder`,
`wordsize`; I2C `address_format`, plus channel options `scl`/`sda`.

Practical consequences:

- The Windows build embeds Python 3.4 for decoders, so a decoder release that
  needs a newer interpreter is simply absent — `-L` is the authority for what
  this install can do.
- WSL Ubuntu has `fst2vcd` now but **no iverilog/vvp and no cocotb**: the FSTs
  in `build/waves` were produced elsewhere (OSS CAD Suite or the repo's Docker
  image). Converting them needs only the one binary.
- Pin the cocotb toolchain (`test/requirements.txt`: `cocotb==2.1.0`) and add
  `cocotbext-spi>=0.6.2`; the combination that works is the one where
  `import cocotbext.spi` succeeds before any test runs.
- First run of any new install: `sigrok-cli -L`, then
  `sigrok-cli -i <dump>.vcd -I vcd --show`, before believing decoder output.
