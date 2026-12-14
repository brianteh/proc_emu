# Limitations — 2 engines, 64-word flop store, FIFO depth 8

> 2026-12-12. This is the **current ASIC harden candidate** (commit
> `a52f9b6` and later): two engine slices, 64 × 32-bit **flop** program
> stores, 8-byte engine/host FIFOs, 60 MHz, 8×4 tile. The third engine and
> the SRAM program store are intentionally not in this configuration; they
> are the long-term path (see `docs/W4_PROGRESS.md`, F27/F39).
>
> **Configuration note.** This document describes the *2-engine harden of
> record*. The working tree in `src/` builds the *3-engine SRAM* variant
> (`docs/SRAM_VARIANT.md`, ≈50 % area). Both are true of their own
> configuration; see `docs/INDEX.md` §"Which configuration are you reading
> about?" before quoting a number.

This document records what the configuration can and cannot do so the
limitations are not discovered by a future protocol program.

## Current configuration

| Item | Value |
|---|---|
| Engines | 2 (`u_e0`, `u_e1`); `u_e2` removed, its port wires tied 0 |
| Instruction memory | 64 × 32 per engine, **flops** (`reg [31:0] prog[64]`) |
| Program load | host SPI `PROG_ADDR`/`PROG_DATA`, auto-increment; actual `.bin` word count |
| Engine FIFOs | TX/RX depth **8** |
| Host FIFOs | HOST_TX / HOST_RX depth **8** |
| Bridge | 4-entry route table; live sources 0/1/3, live dests 0/1/3 |
| Host SPI | Mode 0, 5-byte transactions (`{R/W, addr}` + 4 data bytes) |
| Clock / tile | 60 MHz target, 8×4 |
| Area | **712,741 µm² = 58.99%** of the 1.208 mm² core (TT-flow synthesis) |
| Top suite | 5/5 on Icarus and Verilator |

## Supported

- **Reprogramming both engines** through the host SPI: halt, load up to 64
  words, write config/OUT_MAP, start. Engines are symmetric; the same
  engine can run UART, SPI, I²C, USB-style, etc.
- **Host SPI ↔ UART, both directions, concurrently**: engine 0 as UART TX,
  engine 1 as UART RX; `ROUTE3` (host TX → engine 0 TX) and `ROUTE1`
  (engine 1 RX → host RX). This is the zero-host demo.
- **Protocol swapping**: reprogram/reconfigure an engine and/or rewrite
  the bridge route registers at runtime.
- **One engine-to-engine route per source** (and one producer per
  destination), within the route table.
- **UART/SPI/I²C/USB-style programs up to 64 words** (largest current
  program: I²C, 35 words).

### Protocol demonstrations, and where each proof stops

Every protocol has its own doc with a "limits and gaps" table; this is the
index, because "the suite is green" means different things per protocol.

- **SPI packet chaining** (`spi_master_multi.asm`, `test_spi_multi.py`,
  `test_spi_chain_cosim.py`): proven that N bytes occupy ONE CS window on the
  same half-bit grid, with the unchained pause kept as the negative control.
  Not proven: a slave that actually decodes multi-byte transactions, and any
  CS-to-CS timing between windows.
- **I2C target/master** (`docs/I2C_ROLES.md`): the peer must hold SDA for ≥6
  cycles after the master's fall; a real device with a shorter hold needs the
  stretch bit. STOP has one bit-period of margin.
- **UART framing** (`docs/UART_FRAMING.md`): 8E1/8O1 at the measured bit-period
  floors, one byte per frame; no break detection, no jitter/skew model beyond
  the measured tolerance curve.
- **MDIO clause 22** (`docs/MDIO.md`): reads only, no write frames; the 60 MHz
  rate is arithmetic from BIT_PERIOD (zero margin at BP=24), not measured;
  preamble is sent although clause 22 permits suppression; no clause 45.
- **1-Wire** (`docs/ONEWIRE.md`): one slave, ROM skip only; presence is a
  single level sample at the documented instant, so a device asserting late is
  reported absent; no SEARCH ROM, CRC-8, overdrive or parasite power; the pull
  -up is an ideal external one, with no RC modelled.
- **PS/2** (`docs/PS2.md`): odd parity only; the device generates the ACK
  clock, where a real 8042 supplies the 11th clock; a frame whose start bit
  reads 1 is refused as an *aborted* frame, not drained.
- **JTAG** (`docs/JTAG.md`): BYPASS and IDCODE only, everything else falls to
  BYPASS as 1149.1 requires; there is no resume after Exit2 (the register
  re-enters through the dispatch) and no boundary-scan register, so
  SAMPLE/PRELOAD is legitimately absent.
- **CAN 2.0A** (`docs/CAN.md`): deliver-then-judge — a frame is pushed and the
  host IRQ flags it invalid, rather than the bytes being withheld; standard
  identifiers only (no extended frames, no remote frames); the receiver
  classifies by the space length, so a peer with a different bit period than
  the transmitter will not decode; no error frames, no overload frames, no
  arbitration.
- **IR NEC** (`docs/IR_NEC.md`): the mark/space envelope only — no 38 kHz
  carrier, so a real receiver's demodulated output is assumed; 32-bit NEC is
  the only frame type (no repeat codes, no extended NEC, no toggle bits); the
  receiver pushes the four bytes and flags a bad complement through the host
  IRQ instead of withholding them, and the leader bounds beyond the short-mark
  case are unexercised.
- **MIDI** (`docs/MIDI.md`): electrical framing only — one character at a
time, 8N1 at 31250 baud, LSB first; no running status, no multi-byte
message parsing, no DIN current loop or opto, and the ±5% tolerance holds
only with an idle bit between characters (contiguous characters are
correct at the nominal rate).
- **WS2812** (`docs/WS2812.md`): one pixel string, GRB order, no RGBW; the
  cell is 1.2 µs where the datasheet's nominal is 1.25 µs; no DMA refresh,
  so the host feeds the string; the 100 MHz bench is out of spec on all four
  edges, which is why the numbers quoted are the 60 MHz ones.
- **I2S** (`docs/I2S.md`): a frame stream from one slice with 50 % WS duty —
but not a textbook-continuous BCLK, because the one-cycle delay cell must be
a `NOP_DLY` pause and BCLK has a hole there; 16-bit only, no MCLK, no TDM,
no clock-role negotiation, and 48 kHz is unreachable exactly at 60 MHz
(28,169 Hz is the shipped rate).

## Not supported / constrained

### Engines and toolchain

- **No third engine.** Engine 2's register addresses still decode (0x30
  block), but reads return 0 and writes go nowhere. Its RX/TX counts are 0,
  so a route touching engine 2 can silently drop bytes.
- **`tools/sysgen.py` does not yet know `N_ENG=2`.** It still accepts
  `.engine 2` and bridge endpoints 2. There is no toolchain refusal for the
  dead slice yet; do not use them.
- **No simultaneous three-way bridge.** With 2 engines, host TX can feed
  only one destination at a time, and host RX can have only one producer.
  Host↔UART and host↔SPI cannot both be active simultaneously; switch the
  route at runtime.

### Full duplex

- **Host SPI ↔ UART** is full duplex at the byte level (two independent
  routes; the host SPI transactions themselves are half duplex).
- **SPI-engine ↔ UART-engine is not full duplex with the current
  programs.** `uart_tx` and `uart_rx` are separate unidirectional
  programs. A true bidirectional engine-to-engine bridge needs either a
  full-duplex UART program or a third engine (SPI + UART TX + UART RX).
- A single engine is a single sequencer; it cannot run two independent
  line protocols at once.

### FIFO depth 8

FIFO depth is burst/latency tolerance, not protocol semantics. At 115200
8N1 a byte is ~87 µs, so 8 bytes ≈ 0.7 ms of buffering. The host SPI
5-byte transaction is 40 SCLK cycles (e.g. 40 µs at 1 MHz), so the host can
keep up with 115200; it cannot keep up with multi-Mbps streams.

Overflow/underflow behaviour:

| Event | Behaviour |
|---|---|
| Engine RX full | `PUSH_RX` drops the byte and sets `sticky_rxovr` |
| Engine TX full | bridge waits; a **direct host push to `+0x9` is silently ignored** (no sticky flag yet) |
| Host RX full | bridge stops; the source engine RX FIFO backs up and can overflow |
| Host TX empty | UART TX underruns; the line goes idle between bytes |
| Host TX full | host push is dropped (no engine-visible flag) |

Future protocols:

- **Flow-controlled** protocols can pause the engine when a FIFO is full;
  depth 8 is workable but tight.
- **Streaming / high-rate** protocols need either a deeper FIFO, a faster
  host interface (streaming/DMA instead of 5-byte transactions), or
  protocol-level flow control.
- Depth is a parameter. With 2 engines the area margin could allow 16
  (~+9% core, ~67%) or 32 (~+18%, ~76%), but the top currently hard-codes
  `5'd8` in the bridge/status comparisons; changing it requires
  parameterising those comparisons.

### Bridge

- **One subscriber per source, one producer per destination.** No fanout,
  no multicast, no byte duplication to a monitor and a destination.
- The route table is writable at runtime; the hardware only prevents two
  routes from taking the same destination in the same cycle. The toolchain
  validates static `.sys` files, not arbitrary host writes.
- Engine 2 routes are dead (source count 0; destination has no engine).

### Engine-to-engine translation (protocol A ↔ protocol B)

The bridge can translate one engine's protocol into the other engine's
protocol, in both directions at once. The direction is always
**source.RX FIFO → destination.TX FIFO**: a byte received on engine A's pins
is pushed into engine B's transmitter, which then sends it on B's protocol.

| Register | Source | Write | Effect |
|---|---|---|---|
| `0x07` `BRIDGE_EN` | — | `0x03` | enable sources 0 and 1 |
| `0x08` `ROUTE0` | engine 0 RX | `0x81` | A.RX → B.TX |
| `0x09` `ROUTE1` | engine 1 RX | `0x80` | B.RX → A.TX |

Destination encoding is `route[2:0]`: `0/1/2` = engine 0/1/2 TX FIFO, other =
host RX. `route[7]` is the valid bit. The two routes are legal
simultaneously because they use different sources and different destinations.

- **A TX FIFO cannot be read by the bridge.** It is drained by its own
  engine's transmitter; there is no "TX → other RX" path.
- **The catch: pressure is buffer-then-drop, not wire backpressure.**
  `dst_ok()` requires the destination TX FIFO to have room, so when the
  consumer is slower the bridge simply stops moving bytes. Nothing throttles
  the incoming wire: the UART keeps sampling and the SPI slave keeps
  shifting. The source RX FIFO fills (8 bytes), and the next received byte
  sets `sticky_rxovr` and is **dropped**. In the other direction the
  consumer's TX FIFO runs dry and its line idles between bytes.
- **Depth 8 is the whole budget:** ~0.7 ms at 115200 baud, ~64 µs at
  1 Mbit/s SPI. A rate mismatch therefore overflows quickly; a deeper FIFO
  only delays the overflow (see below).
- **Full-duplex translation needs duplex programs.** The shipped demos are
  unidirectional (`uart_tx` *or* `uart_rx`), and each engine is one
  sequencer, so those give one direction at a time. The ISA can express
  both paths; that is a program-authoring task, not an RTL change.
- Real backpressure must be protocol-level: assert a "ready"/XOFF vpin from
  the consumer and honour it in the producer's program.

### FIFO depth

Depth buys **burst tolerance**, never throughput. The sustained limit is
`min(producer, consumer)`; a deeper FIFO only delays the overflow.

| Depth | Buffer @115200 (87 µs/byte) | Buffer @1 Mbit/s SPI (8 µs/byte) |
|---|---|---|
| 8 (shipped) | 0.70 ms | 64 µs |
| 16 | 1.39 ms | 128 µs |
| 32 | 2.78 ms | 256 µs |

It absorbs host scheduling jitter (USB round-trip is milliseconds), short
protocol turnarounds, and N-byte bursts with N ≤ depth. It does **not** add
flow control, and it does not raise sustained throughput.

Cost on the ASIC (measured 16→8 delta was ~1,024 flops ≈ 107k µm²):

| Depth | Area (est.) | vs core |
|---|---|---|
| 8 | 712,741 µm² | 58.99 % |
| 16 | ~820,000 µm² | ~68 % |
| 32 | ~927,000 µm² | ~77 % |

On the FPGA it is nearly free (LUTRAM): the whole design uses 300 LUTs of
distributed RAM for both program stores and all FIFOs, so depth 32 is a
bench-only parameter, not an ASIC change.

### Rate matching (why a mismatch loses bytes)

Byte rate, not bit rate, decides whether a bridged pair works. For the
master/slave and mechanism decision in one page, see
[`TRANSLATION_TOPOLOGY.md`](TRANSLATION_TOPOLOGY.md).

| Link | Byte time | Byte rate |
|---|---|---|
| UART 115200 8N1 | 10 bits / 115200 = 86.8 µs | **11.5 kB/s** |
| SPI at 1 MHz | 8 SCLK per byte = 8 µs | 125 kB/s |
| SPI at 500 kHz | 16 µs | 62.5 kB/s |
| SPI at ~92 kHz | 87 µs | 11.5 kB/s (matches UART) |
| Host SPI frame (5 bytes) at 1 MHz | 40 µs | 25 kB/s |

So a 1 MHz SPI engine feeding a 115200 UART is ~**11× too fast**: it fills
the 8-byte FIFO in ~64 µs and then drops ~90 % of the bytes.

| Regime | Result |
|---|---|
| Sustained rates match, bursts ≤ depth | works; the FIFO absorbs jitter |
| Rates match on average, burst > depth | works only if the burst pauses long enough to drain |
| Producer sustained rate > consumer | FIFO fills, `sticky_rxovr` set, bytes **dropped** |

A mismatch does not kill the link — it silently shortens the stream. With a
CRC or length check the transfer fails; without one it looks like plausible
garbage. On the other side (consumer faster than producer) the line simply
idles between bytes, which UART tolerates.

Survivable options, in order of strength:

1. **Flow control**: the consumer asserts a ready/XOFF vpin; the producer's
   program honours it. The bridge has no backpressure of its own.
2. **Pace the fast side**: insert delays in the program so its average byte
   rate matches (timer states, `BIT_PERIOD`-relative counts scale cleanly).
3. **Chunk at ≤ depth**: send at most 8 bytes, then wait longer than the
   drain time (8 × consumer byte time).
4. **Depth** only helps bursts/jitter, never a sustained mismatch.

### Caveat on pacing: the peer must tolerate gaps

Pacing works by **not clocking** — it converts a rate mismatch into a longer
inter-frame gap (CS high for a sync link). That is fine for any CS-framed
protocol, which is the normal case (SPI, the made-up S5, I²C with a STOP,
UART simply idling).

It is **not** usable where the far end requires an uninterrupted clock or a
continuous bit stream: a device that expects a fixed SCLK for a multi-byte
burst, a synchronous serial link with no framing, or a protocol with a
response timeout shorter than the stall. For those, pacing must be replaced
by a **ready/stretch line** (the peer drives a vpin the producer reads with
`WAIT_COND`) — or the rates must be matched by construction. The engine
itself can drive the reverse case (it can hold SCL low for I²C clock
stretching), but as a *producer* it cannot speed the consumer up; it can
only stop.

The stall is also visible to the peer as latency, and the worst-case added
delay is `D × T_consumer` with `D = 16` bytes (8 RX + 8 TX).

One asymmetry: **this only protects a master.** Pacing means "do not start
the next frame", which works for SPI and I2C (the engine owns the clock)
but not for a UART/I2C *receiver* feeding the bridge — refusing to sample
does not stop the far-end sender, it just loses those bytes on the wire. A
receiver-side producer needs an RTS-like ready line driven back to the
peer, or the peer must pace itself.

Detection: `sticky_rxovr` in the engine status is the hard signal. A direct
host TX push into a full host FIFO is dropped **without** a sticky flag —
that is one of the documented silent gaps in the host path.

### Worked scenario: UART device A → SPI device B

This is the intended shape of a translation, and it works with the programs
that already exist:

```text
device A --UART--> E0 pins --uart_rx--> E0.RX FIFO
                                          |
                                    bridge (ROUTE0 = 0x81)
                                          v
device B <--SPI--- E1 pins <--spi_master-- E1.TX FIFO
```

| Register | Value | Meaning |
|---|---|---|
| `0x08` ROUTE0 | `0x81` | E0.RX → E1.TX |
| `0x07` BRIDGE_EN | `0x01` | enable that route |
| E0 block `0x10+` | `uart_rx` cfg | IN_MAP/BIT_PERIOD/OUT_MAP for the UART pins |
| E1 block `0x20+` | `spi_master` cfg | MOSI/SCLK/CS/MISO vpins |

`programs/spi_master.asm` is the consumer half: `POP_TX` takes the byte the
bridge pushed, `SHIFT_IO` clocks 8 bits with auto-clock, `PUSH_RX` saves the
MISO byte, CS is driven on the AUX slot. One SPI frame is emitted per UART
byte that arrives, byte-for-byte transparent.

**This direction needs no flow control**: the consumer is ~90× faster.

| Side | Rate |
|---|---|
| UART 115200 8N1 | 11.5 kB/s |
| SPI master, `BIT_PERIOD = 6` at 50 MHz | ~1 MB/s |

The SPI TX FIFO is usually empty and `POP_TX` simply waits, so frames appear
only when data arrives and CS is deasserted between them. Gaps are correct.

Constraints and the reverse case:

- **Device B must be the SPI slave.** The shipped `spi_master` drives
  SCLK/CS. If B must be the master clocking bytes out of us, use
  `programs/spi_slave.asm` — a mode-0, CS-framed, **receive-only** slave
  that samples MOSI on each external `CLK_RISE` (`SHIFT_IN ., 1`). It is
  verified at the engine level and end to end into the UART bridge. The
  envelope is a few MHz: each edge costs ~3–4 cycles of synchroniser +
  `WAIT_COND` latency, so 1 MHz SCLK has wide margin and 10–25 MHz does
  not. MISO is not driven in that program, and a slave cannot pace the
  master (see `docs/TRANSLATION_TOPOLOGY.md`).
- **B → A is the hard direction.** `ROUTE1 = 0x80` (E1.RX → E0.TX) works, but
  E0 must run a duplex `uart` program (the shipped `uart_rx` only receives),
  and SPI outruns UART ~90×, so this path *does* need flow control or
  ≤8-byte chunking.
- **Engine 2 is not part of this**, and a route destination of `2` silently
  eats the source bytes.



### Instruction memory

- **64 words is the flop capacity.** Complex future framing (full USB,
  CAN, Ethernet, or a long protocol state machine) may exceed 64
  instructions per engine.
- The store is **flops, not SRAM**. The three-engine 64-word flop top does
  not fit the 8×4 core (1,226,966 µm² vs 1,208,170 µm²); 3-engine flop
  variants failed placement/post-CTS. The SRAM arm (256 × 32 per engine)
  and the third engine are the future path (F27/F39 in
  `docs/W4_PROGRESS.md`); that path needs a synchronous fetch/prefetch and
  a chain-prefetch redesign.

### Host interface

- **5-byte transactions, no streaming/DMA.** Host throughput is bounded by
  the SPI clock and transaction framing; this is often the real limit for
  high-rate protocols, not the FIFO.
- The host must poll status/FIFOs; there is no descriptor engine or
  interrupt-per-byte.
- Engine 2's registers are visible but dead.

### Protocol coverage, and exactly where each proof stops

Each of these is *proven inside its stated envelope and nowhere beyond it*. The
distinction matters because "UART parity works" and "I2C target works" are both
true and both incomplete.

- **SPI, one byte per CS window on the *unchained* path.** The auto-clock path
  supports packet chaining (`CODEC_CFG[9]`, `src/pe_engine.v` "auto-clock
  packet chain"), and `programs/spi_master_multi.asm` emits four bytes inside
  one CS window with it (`test_spi_multi.py`, `test_spi_chain_cosim.py`). What
  remains unsupported is the *hand-over* limit: the chain re-arms the
  successor from the TX FIFO at the hand-over tick, so the host must have the
  next byte queued before the current one retires, and there is no CS-to-CS
  timing. Widening the window backwards is what the unchained path cannot do.
  Modes 0-3 are otherwise complete, including the pre-CS park rule that every
  program now follows.
- **SPI mode is fixed at load time** by `CODEC_CFG[11:10]`; a program cannot
  change mode mid-frame, and there is no CS input, so the part is a controller
  only. `spi_slave_io.asm` covers the target role with a *different* mechanism
  (bit-watchdog + `RESYNC`), not by reusing the phasing bits.
- **UART parity: 8O1 is proven at BP=64 only.** 8E1 is proven at the shipped
  BP=521 and at BP=64; odd parity has no shipped-bit-period test. The parity
  bit is emitted through the width-1 CRC (`0x0001`), which is why a failed
  verify is not used - and why the construction depends on the hold
  instruction that follows the append.
- **Injected jitter and skew exist, but only for UART framing.**
  `verif/top/test_uart_parity.py` now drives an exact `(level, cycles)`
  waveform, so an accumulating skew, a non-accumulating per-boundary jitter,
  an early start edge and a held-low line are real stimuli, and the measured
  breakpoints are quoted in `docs/UART_FRAMING.md` §4.3/§5. Every *other*
  bit-period floor in the tree is still measured against an ideal bit list, so
  for those protocols the floors remain necessary-but-not-sufficient for a
  real link.
- **There is no break detector.** A UART receiver resyncs on a data falling
  edge, so a line held low is never reported as a break: with no falling edge
  in front of it, nothing happens at all and the receiver stays armed
  (`test_low_line_is_attended_only_from_a_falling_edge`, first half); with one
  in front of it, the frame after the low is decoded from the middle of its
  own bits (`0xCB` in 8E1, `0xEB` in 8O1, never the transmitted byte). The
  receiver does not wedge — it is still waiting, and the byte after the low
  is either replaced or lost depending on the stop sample. Reporting a break
  to the host would need a different mechanism, which the microcode does not
  implement.
- **I2C target assumes a >=6-cycle (100 ns) peer SDA hold.** The discriminator
  needs ~6 engine cycles after the SCL fall before it can read SDA reliably;
  `t_HD;DAT` minimum in standard/fast mode is 0 ns, so a conformant master that
  changes SDA exactly at the falling edge loses the data byte (measured: 6
  cycles pass, 5 fail). The target self-recovers, but the byte is gone. This is
  a demand on the peer, documented in `docs/I2C_ROLES.md`.
- **I2C target: STOP escape has one bit period of margin.** The watchdog that
  escapes a missed STOP is a full bit period against a STOP's SCL-high phase,
  so a master whose SCL high time approaches a whole bit period has no margin
  left. Only one address (0x52) is proven, in both directions.
- **The I2C target's empty-FIFO abort is silent.** A master read with nothing
  queued sees the bus released and reads `0xFF`; there is no NACK to the master
  and no sticky error to the host.

## Workarounds / next levers

1. **Stay within supported use:** host SPI ↔ UART bridge, two engines,
   ≤64-word programs, protocols with flow control, FIFO ≤8 buffering.
2. **Parameterise `FIFO_DEPTH`/`HOST_DEPTH`** and restore 16 if the
   2-engine harden area allows (~67%); 32 is marginal (~76%).
3. **Add `N_ENG=2` to `sysgen`** and refuse engine 2/routes 2.
4. **Add a sticky host-TX-overflow flag** (and make direct host pushes
   respect the full condition).
5. **Full-duplex engine-to-engine translation:** write a combined
   full-duplex UART program, or use a third engine.
6. **Third engine + 256-word SRAM** for future capacity: the SRAM arm
   from `docs/W3_PROGRESS.md` F27, with the fetch/prefetch and chain
   redesign and the TT SRAM PDN recipe.

## Verification status

- Top suite: **5/5 on Icarus and Verilator** with the 2-engine/64-word/
  FIFO-8 RTL.
- Harden of record: the 2-engine 64-word + FIFO-8 configuration is the
  current candidate; placement/routing/timing/DRC/LVS results are in
  `docs/W4_PROGRESS.md` as they complete.
- 3-engine flop variants are recorded there as failed density/CTS/
  post-CTS experiments; they are not the supported configuration.
