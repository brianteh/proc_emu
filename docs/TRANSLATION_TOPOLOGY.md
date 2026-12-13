# Translation topology — who is master, who sets the clock

> One page, for the common question: "device A speaks SPI, device B speaks
> UART, the chip sits between them — what has to be what?" Details and
> measurements are in `docs/FLOW_CONTROL_STAGES.md`; this is the rule sheet.

## The picture

One direction:

```text
device A ──SPI──> [engine 0: SPI master] ─bridge─> [engine 1: UART TX] ──UART──> device B
```

The chip is in the middle. Each engine is one endpoint; the bridge moves
bytes from engine 0's RX FIFO to engine 1's TX FIFO.

Both directions at once (built and measured 2026-12-13):

```text
UART wire  ──> [E1 uart_rx] ──RX FIFO──> ROUTE1 ──> [E2 TX FIFO] ──> [E2 spi_slave_io] ──> MISO
SPI MOSI   ──> [E2 spi_slave_io] ──RX FIFO──> ROUTE2 ──> [E0 TX FIFO] ──> [E0 uart_tx] ──> UART wire
```

E2 samples MOSI and drives MISO on the same SCK edges; the two UART arrows are
the same physical wire, one direction each.

Three engines, because **one program is one engine** — there is no
multi-lane program format, so UART TX, UART RX and the SPI slave each need
their own slice. The crossbar enables both sources at once (`BRIDGE_EN`
bits 1 and 2), each destination has its own 8-deep TX FIFO, and the two
routes use different sources *and* different destinations, which is the only
combination the toolchain accepts.

Measured by `test_translate_spi_uart_both_directions`
(`verif/top/test_translate.py`, top suite 16/16): each round drives a byte
into the UART wire and clocks one 1 MHz SPI frame; from that same frame MISO
carried the UART byte (`0xA5`, `0x3C`) while the frame's MOSI byte (`0x5A`,
`0xC3`) came out of the UART transmitter. Every MISO bit is also checked for
`uio_oe`, so a released pin cannot pass as a driven one.

## The four rules

1. **The chip must be the clock master on the side it receives from**, if
   that side is to be paced. For SPI that means **device A is the SPI
   slave** and the chip is the SPI master: the chip asserts CS and
   generates SCLK, so it alone decides when the next transaction starts.
   All shipped SPI master programs (`spi_master`, `spi_master_paced`,
   `spi_master_rdy`) assume this.
   **The corollary:** being able to *transmit* on a slave side does not
   confer pacing. `spi_slave_io` sends MISO, but the master still owns
   SCLK, so when that side is the producer the flow-control answer is
   unchanged — the far end must pace itself or honour a ready line.
2. **The chip sets both rates.** `BIT_PERIOD` on the SPI engine
   (`BP = 60 MHz / f_SCLK`, chosen from device A's `f_max`) and the baud
   on the UART engine (what device B expects). Both are set at load time,
   not at runtime.
3. **The slower byte rate governs.** A UART 8N1 byte is 10 bits, an SPI
   byte is 8, so a 1 MHz SPI feeding a 115200 UART is ~11× too fast. The
   SPI master paces down to the UART rate: the frames are unchanged, the
   CS-high gap grows.
4. **One CS assertion per byte** is what the programs do and what every
   SPI slave accepts. Gaps between CS assertions are legal and are where
   pacing acts.

## If device A is the master instead

| | Device A = SPI slave | Device A = SPI master |
|---|---|---|
| Chip role | SPI master | SPI **slave** — `programs/spi_slave_io.asm` (full duplex, mode 0); `spi_slave.asm` is the cheaper receive-only variant (21 vs 48 words, no MISO) |
| Who sets SCLK | **the chip** | device A |
| Can the chip pace A? | **yes** | **no** — A owns the clock |
| Flow control | pacing or ready line | only A's firmware (ready/IRQ pin, bounded bursts) or rate matching |
| Data envelope | any rate A supports | ~1.4 MHz duplex at BP 8 (1 MHz measured), ~1.5 MHz receive-only, ~2.5 MHz duplex at BP 4 |

The envelope is the slave's *instruction* cost, not a transistor limit: one
bit is `WAIT_COND` (~3 cycles of synchroniser + edge latency) plus the shifts
themselves, so the master's half period must exceed roughly
`3 + SHIFT_IN + SHIFT_OUT` cycles. `spi_slave_io` at BP 8 spends ~20 cycles
per bit, hence a half period comfortably above 20 cycles at 60 MHz; BP 4
halves the two shifts and raises the ceiling. Only the 1 MHz point has been
measured end to end.

The floor is set the other way, by the per-bit watchdog (IMM=255, and the
watchdog counts half-bit units: `IMM × BIT_PERIOD / 2` = 1020 cycles at
BP 8): a bit slower than ~59 kHz is indistinguishable from a stalled frame
and ends it. Both ends are program constants, not RTL.



## Both directions are not symmetric

| Direction | Wire rates | Verdict |
|---|---|---|
| UART → SPI | ~11.5 kB/s in (BP 521), ~125 kB/s out at 1 MHz | safe; the SPI side idles |
| SPI → UART | ~125 kB/s in, ~11.5 kB/s out | needs pacing or a ready line: 8 + 8 bytes ≈ 1.4 ms of buffer at that ratio |

Same bridge, same 16-byte budget, opposite conclusion — because the UART
cannot be back-pressured and the SPI slave's master will not slow down on
its own.

## Which flow-control mechanism

| Situation | Mechanism |
|---|---|
| Chip is the master on the producer side, want maximum throughput | **Pacing** — `WAIT_COND ., 0, RX_NOT_FULL` at the loop top; 16 bytes in flight |
| Want low latency / FIFOs empty / per-byte coordination, consumer has a spare pin | **Ready line** — consumer drives the pin, producer waits; 1 byte in flight |
| Producer is a receiver or an external master | Neither works; **match the rates**, or use an RTS/ready the far end honours |

## The numbers that matter

- In-flight budget per route: **16 bytes** = source RX 8 + destination TX 8.
- Loss-free iff `produced − consumed ≤ 16` at all times.
- Paced throughput = the slow side; latency ≤ 16 consumer byte times
  (1.39 ms at 115200, 128 µs at 1 MHz SPI).
- A ready line is stop-and-wait: throughput = one round trip, but latency
  is low and the FIFOs stay empty.

## Pins

Each engine has **3 drive slots** (`DATA`/`CLK`/`AUX`) and 3 input maps
(`DIN`/`CIN`/`AIN`) over 19 shared vpins (0–4 input-only, 5–12
bidirectional, 13–18 output-only).

| Role | Drive slots | Input maps |
|---|---|---|
| SPI master | 3 (`DATA` MOSI, `CLK` SCLK, `AUX` CS) | 1 (`DIN` MISO) |
| SPI slave, receive-only | 0 | 3 (`DIN` MOSI, `CIN` SCLK, `AIN` CS) |
| SPI slave, full duplex | 1 (`DATA` MISO) | 3 (as above) |
| UART TX / RX | 1 | 1 |

So a ready line usually goes on the **consumer** side: the master case has no
drive slot left, while the full-duplex slave has two spare and the UART
transmitter has two. The duplex slave releases MISO between frames
(`SET_PINS ..., 0x00`), so a shared MISO bus sees the master's idle level
there, not a driven one.

## What not to expect

- A stock MCU **SPI master** will not honour a ready line, and the chip
  cannot stop its clock.
- A UART **receiver** feeding the bridge cannot be paced by the chip;
  refusing to sample loses the bytes on the wire.
- A long pacing gap is fine for CS-framed SPI and an idling UART, but not
  for a device with a maximum CS-high time or a continuous-clock
  requirement.
- MISO on the duplex slave is **released between frames** and driven high
  (idle pattern 0xFF) only **while CS is asserted**.  A master that expects a
  float during its own turnaround therefore sees one; a master mid-frame sees
  a driven high, not a float.
- **One SPI slave per CS.**  An idle frame *is* driven (`0xFF`), so two
  slaves sharing one CS would fight (one pad high, one low).  Separate CS
  lines, or the receive-only program, avoid it.
- The per-bit watchdog in `spi_slave_io` sets a **minimum master clock**: one
  bit must arrive within 2040 cycles (about 29 kHz at BP 8), because the
  slave cannot distinguish a slow clock from a stalled frame.  An aborted
  frame also needs CS high for longer than that before the next one, or the
  retry continues the old bit count.

