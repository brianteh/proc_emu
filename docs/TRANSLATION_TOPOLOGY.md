# Translation topology — who is master, who sets the clock

> One page, for the common question: "device A speaks SPI, device B speaks
> UART, the chip sits between them — what has to be what?" Details and
> measurements are in `docs/FLOW_CONTROL_STAGES.md`; this is the rule sheet.

## The picture

```text
device A ──SPI──> [engine 0: SPI master] ─bridge─> [engine 1: UART TX] ──UART──> device B
```

The chip is in the middle. Each engine is one endpoint; the bridge moves
bytes from engine 0's RX FIFO to engine 1's TX FIFO.

## The four rules

1. **The chip must be the clock master on the side it receives from**, if
   that side is to be paced. For SPI that means **device A is the SPI
   slave** and the chip is the SPI master: the chip asserts CS and
   generates SCLK, so it alone decides when the next transaction starts.
   All shipped SPI programs (`spi_master`, `spi_master_paced`,
   `spi_master_rdy`) assume this.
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
| Chip role | SPI master | SPI **slave** — `programs/spi_slave.asm` (receive-only, mode 0) |
| Who sets SCLK | **the chip** | device A |
| Can the chip pace A? | **yes** | **no** — A owns the clock |
| Flow control | pacing or ready line | only A's firmware (ready/IRQ pin, bounded bursts) or rate matching |
| Data envelope | any rate A supports | ≈5–10 MHz receive, ≈2–4 MHz full duplex |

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
bidirectional, 13–18 output-only). An SPI master uses all three drive
slots, which is why a ready line usually goes on the consumer side (a UART
transmitter uses only one).

## What not to expect

- A stock MCU **SPI master** will not honour a ready line, and the chip
  cannot stop its clock.
- A UART **receiver** feeding the bridge cannot be paced by the chip;
  refusing to sample loses the bytes on the wire.
- A long pacing gap is fine for CS-framed SPI and an idling UART, but not
  for a device with a maximum CS-high time or a continuous-clock
  requirement.
