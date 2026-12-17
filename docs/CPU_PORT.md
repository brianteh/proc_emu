# The CPU port — a byte path on engine pins

> **Terminology:** “CPU port” is only a descriptive name used here for one way
> to pass data through the bridge: an engine running `cpu_port.asm` as a
> mode-0 SPI slave on its pins, with bridge routes carrying bytes between its
> FIFOs and other engines or host FIFOs. It is not a dedicated CPU hardware
> port or peripheral; any external SPI mode-0 master can drive the pins.

> 2026-12-13. `programs/cpu_port.asm`: exposes a mode-0 SPI slave on engine
> pins for an external master, full duplex, with a READY line. Built to fix one
> measured problem: the host register bus is a *control* path, 5 bytes of wire
> per payload byte.

## Why it exists

The host SPI bus is address-decoded: one access is `{R/W,A[6:0]}` plus four
data bytes = **40 wire bits per payload byte**. At the tested 7.5 MHz SCLK
that is 187 kB/s raw and **94 kB/s** once the CPU also polls `TX_STATUS`
before each push (it must — a push into a full FIFO is dropped silently).
`docs/HOST_INTERFACE.md` already calls it "control-rate, not streaming".

The CPU-port arrangement charges **8 wire bits per byte** on engine pins instead.

**The host SPI is not the data path.** It exists to load programs and set
configuration at boot, and to read status during bring-up. Payload goes over
the dedicated engine pins below — the external SPI master drives them like
any other peripheral, and after `start_engine` the host bus is idle.

## Interface

```text
CPU_CLK   ──> vpin 0  (ui_in[3])     engine input  CIN
CPU_MOSI  ──> vpin 1  (ui_in[4])     engine input  DIN
CPU_CS    ──> vpin 2  (ui_in[5])     engine input  AIN
CPU_MISO  <── vpin 5  (uio[0])       engine output DATA
READY     <── vpin 13 (uo_out[2])    engine output AUX   (high = FIFO has room)
```

The external master sees an ordinary **SPI mode 0 slave**, so any MCU's SPI
master drives it and READY/OVR are GPIO inputs. Nothing about it is
proprietary: it is just an engine program plus bridge routing, not a dedicated
CPU controller.

Reading the FIFO state from the external-master side, if a driver wants it as well:
engine `RX_STATUS` (`base + 0xC`) is `{16'd0, head[15:8], 2'd0, count[5:1],
full[0]}` — note the fields are **not** where the host-facing `HOST_RX_STATUS`
puts them, a trap a driver will hit once (`test_cpu_port_ready_follows_the_rx_fifo`
had to be corrected for it).

## What it costs

| Resource | Cost |
|---|---|
| Engines | **1 of 3** — leaves one for wire TX and one for wire RX |
| Pins | 5 of the 19 engine vpins (3 in, 2 out) |
| Program store | 54 of 64 words |
| RTL | **none** — no re-harden, no precheck risk; it is a program |
| Boot | still the host SPI (program load + configuration) |

With eng0 = the `cpu_port.asm` byte path (the “CPU port” arrangement), eng1 = wire TX, eng2 = wire RX, the crossbar carries
both directions at once (`ROUTE0: E0 RX → E1 TX`, `ROUTE2: E2 RX → E0 TX`) —
the same arrangement the bidirectional SPI↔UART test proves.

`test_link_ack_byte` puts both ends of a link on one die (eng0 = SPI master,
eng1 = full-duplex slave, their pins joined by a wire model) because the
testbench has one die. On real silicon the pairing is one `cpu_port.asm`
byte-path engine plus one link engine per chip (the third engine is spare),
full duplex through `SHIFT_IO`; the test uses two of the three engines on one
die to prove the protocol in one simulation.

## Rate

One bit is `WAIT_COND` (~3 cycles) + `SHIFT_IN` (BIT_PERIOD) + `SHIFT_OUT`
(BIT_PERIOD). At the tested `BIT_PERIOD = 4` and a 16-cycle bit (SCLK
3.75 MHz) a frame is ~152 cycles:

| Path | Wire bits/byte | Per direction |
|---|---|---|
| host register bus (7.5 MHz, polled) | 40 | **94 kB/s** |
| CPU-port arrangement (3.75 MHz SCLK) | 8 | **~395 kB/s** |

Measured by `test_cpu_port_full_duplex`, which prints cycles/frame. The port
is therefore ~4× the control bus, and still leaves the **wire** as the
bottleneck (~100–150 kB/s for a bit-banged link), which is where it belongs.

## Verified

| Test | What it shows |
|---|---|
| `test_cpu_port_full_duplex` | both directions in one frame: MISO carried the bytes queued for the external SPI master (`0xC3`, `0x3C`) while the byte clocked in (`0xA5`, `0x5A`) was transmitted by *another engine* via the bridge |
| `test_cpu_port_ready_follows_the_rx_fifo` | `READY` goes low and `OVR` high when the 8-deep RX FIFO fills with no consumer, and both return after a drain plus one frame |
| `test_link_ack_byte` | an in-band ACK between two engines on one die: eight `0xAC` while the receiver has room, then `0xFF` from the frame sent into a full FIFO |

## Limitations — read this before wiring it up

1. **READY is per-frame, not live.** The engine has no conditional side-set,
   so the level is computed once, after `PUSH_RX` and before CS is released,
   and held while waiting for the next CS. The external SPI master must sample
   it *after* the previous frame and before asserting CS — which is when a
   master looks at a ready line anyway.
2. **Host-side pops do not update READY.** Draining the FIFO through the host
   bus (`RX_DATA`) is invisible to the engine; the level corrects itself only
   at the end of the next frame. The test measures exactly that.
3. **One frame of slack.** A byte may start after the FIFO became full, because
   READY lags by a frame. With 8 entries and a wire several times slower than
   this port it is unreachable in practice, but it is slack, not a guarantee.
4. **Overflow is visible, but only to the party that can fix it.** `OVR`
   (vpin 14) is high while the RX FIFO was full at the end of the last frame;
   it clears by itself. It reports a **dropped byte to the sender** — the
   external master that clocked too fast — and that is the only party with
   standing to act.
   The engine's own `sticky_rxovr` is still not readable: `pe_top` leaves
   `st_ro0/1/2` unconnected, and the **third engine cannot help** — engines
   share only bytes through the bridge, and an overflow happens exactly when
   that byte path is blocked.
5. **The far end cannot learn from a local flag.** A byte dropped on the
   sender's chip never crossed the wire, so from the receiver "everything was
   dropped" and "nothing was sent" look identical. Only an in-band ACK or a
   sequence number can tell it (next section).
5. **Serial only, 3 bits wide at most.** An engine sees 3 inputs and drives 3
   outputs; it cannot sample a parallel bus, and two engines cannot merge into
   one byte because the bridge moves bytes. A nibble port needs RTL.
6. **The external master must own the clock and honour READY.** The chip cannot
   pace a master that ignores its ready line; it can only report.
7. **Clock floor.** Per-bit waits carry a watchdog (IMM=255, half-bit units =
   510 cycles at BP 4). A bit slower than ~118 kHz is indistinguishable from a
   stall, and an aborted frame needs CS high for longer than 510 cycles before
   the next one, or the retry continues the old bit count.
8. **No integrity check.** The port moves raw bytes; there is no CRC or
   framing. Integrity belongs to the wire protocol or the external master.
9. **It does not make the host bus faster.** Bulk *reads* still need this port;
   `RX_DATA` at 94 kB/s remains the bootstrap and debug path.
10. **An engine spent is an engine unavailable.** With a bidirectional wire
    link, all three engines are in use: there is no spare for a third
    protocol at run time.

## The ACK, in band

The link acknowledges inside the frame, on the wire that already carries data:
the slave's returned byte is **0xAC while it has room** and **0xFF once its RX
FIFO is full**. A master that reads MISO (any SPI master does) therefore learns
per frame whether the far end accepted the byte — the one piece of information
no local OVR pin can give it.

Mechanism, for the record: one instruction, `NOP_DLY IDLE_TX, 0, RX_FULL` on
frame entry, reusing the slave's existing 0xFF idle pattern. No extra pin, no
extra wire, no RTL.

Two honest limits:

- **0xFF is ambiguous** between "full, had to drop" and "nothing queued to
  send". From the sender's side both mean "not acknowledged", which is the
  useful reading; a protocol that needs to distinguish them should carry an
  explicit status byte as the payload.
- **The dropped byte is still gone.** ACK reports the drop, it does not undo
  it: a retry needs the sender to keep a copy (the external master does; the
  engine's OSR was consumed by the shift).

Measured by `test_link_ack_byte`, which wires two engines together inside the
die — the same topology as two chips on a board — sends eight payloads with the
slave drained, then a ninth into a full FIFO, and requires the master's RX FIFO
to hold `0xAC` eight times and `0xFF` once.

## The asynchronous “CPU port” arrangement: two engines, and a measured comparison

Again, “CPU port” is just a name for a bridge data-passing setup, not a
dedicated hardware CPU port. The arrangement above is **bidirectional and
synchronous**: one clock, so one engine
can share the sample instant between the two directions. Remove the clock and
that trick disappears — `SHIFT_OUT` blocks for eight bit periods while
`WAIT_COND` waits for a start edge, and one program cannot be in both places.
An asynchronous duplex port is therefore **two engines**, which spends the
third one that the link would otherwise have:

```
eng0 uart_rx       external master -> chip   (8N1, no clock wire)
eng1 uart_tx       chip -> external master   (8N1, no clock wire)
eng2 spi_slave_io  the wire end  (clocked by the far end)
```

No new program is needed — the asynchronous port is a *configuration* of two
programs that already existed. `test_async_cpu_link_uses_three_engines` runs the
whole chain in one exchange: a UART frame from the external master (`0xA5`)
must appear on the link's MISO, and the byte clocked in on the wire (`0x5A`)
must come out of
the UART transmitter.

| | Clocked arrangement (1 engine) | Async arrangement (2 engines) |
|---|---|---|
| Master pins | CLK, MOSI, CS, MISO, +READY/OVR | TX, RX, +status |
| Engines | 1 | 2 — **no spare left** for a second link |
| Rate | set by the master's SPI divisor (395 kB/s measured at 3.75 MHz) | set by `BIT_PERIOD` (375 kB/s at BP 16, 11.5 kB/s at 115200) |
| Constraint | none beyond the bit-period floor | master baud within ~±2 % of `60 MHz / BP` |
| Clock wire | required | not required |

The trade is explicit: the asynchronous port buys two pins and removes the
clock wire, and pays an engine. Since pins are plentiful (19, of which the
clocked port uses 5) and engines are not (3), the clocked port is the better
default; the asynchronous one is for an external master whose clock cannot be
routed (long cable, isolation) or that has no usable SPI.


