# How a byte moves: FIFOs, shifts, and the bridge

> 2026-12-13. The data path end to end, with the cycle-level behaviour of each
> stage and the place in the RTL that implements it. Read `docs/ISA.md` for the
> instruction encoding and `docs/HOST_INTERFACE.md` for the register map; this
> document is about *movement*.

## The picture

```text
                    ┌─────────────────────── engine ───────────────────────┐
 host TX_DATA ─┐    │                                                      │
 bridge dest ──┴──► tx_mem ──► POP_TX ──► OSR ──► codec/stuffer ──► DATA ──┼──► pin
                    │  8 deep        (loads)                                 │
                    │                                                      │
                    │ rx_mem ◄── PUSH_RX ◄── ISR ◄── defunnel ◄── decode ◄──┼── DIN
                    │  8 deep        (isr[7:0])                             │      (pin)
                    └───────┬───────────────────────────┬──────────────────┘
                            │ rx_head (combinational)   │ tx_full / rx_full
                    bridge source                 condition codes
```

Two 8-deep queues per engine, one instruction pair that moves a byte between a
queue and a shift register, and a crossbar that moves a byte between queues of
different engines — or between a queue and the host.

## 1. The two queues

| | `tx_mem` (transmit) | `rx_mem` (receive) |
|---|---|---|
| Written by | host `TX_DATA`, or the bridge (`b_tx_pushN`) | the program's `PUSH_RX` |
| Read by | the program's `POP_TX` | host `RX_DATA`, or the bridge (`b_rx_popN`) |
| Depth | `FIFO_DEPTH = 8` (`pe_top.v:62`) | same |
| Count | `tx_count_q` (`pe_engine.v:1246`) | `rx_count_q` (`pe_engine.v:1258`) |
| Flags | `tx_full` (`:306`) | `rx_full` (`:308`) |
| Visible head | — | `rx_head = rx_mem[rx_rd_ptr]` (`:309`), **combinational** |

Three details matter:

- **The counts are updated in exactly one place** (`pe_engine.v:1240-1262`).
  A push is counted only when the queue is not full; a pop only when it is not
  empty. There is no second increment site to disagree with it.
- **`rx_head` does not consume the byte.** It is a wire off the read pointer,
  which is what lets the bridge read and pop in the same cycle.
- **A push into a full queue is dropped.** In `RX` that sets `sticky_rxovr`, a
  flag `pe_top` leaves unconnected — the overflow is invisible unless a
  program reports it (`docs/CPU_PORT.md`). In `TX` the host push is dropped
  with no flag at all.

## 2. Transmit: `POP_TX` then `SHIFT_OUT`

`POP_TX` (`pe_engine.v:903`) is the only way into the OSR:

```verilog
if (tx_count_q != 0) begin
  if (cd_msb) osr <= {tx_mem[tx_rd_ptr], 24'd0};   // byte at OSR[31:24]
  else        osr <= {24'd0, tx_mem[tx_rd_ptr]};   // byte at OSR[7:0]
  pop_tx_now = 1; pc <= cond_true_r ? f_target : pc+1;
end else if (f_imm != 0) pc <= f_target;           // branch instead of stalling
else state <= S_POP_WAIT;                           // stall here
```

Note the two fields doing different jobs: with a byte available the PC follows
**COND**; only the empty case reads **IMM**. `POP_TX ., 0` is "stall until
data"; `POP_TX idle, 1, NEVER` is "take the byte and continue, else jump to
the idle path". That trap cost a test iteration once — it is written up in
`docs/ISA.md`.

`SHIFT_OUT` then walks the OSR onto the pin, one bit per `BIT_PERIOD`:

| Cycle | What happens |
|---|---|
| issue | `tx_drive_bit(osr[31])` — **the first bit lands at the issue cycle** |
| +1 bit period | bit 1, OSR shifted |
| … | … |
| +CNT·BIT_PERIOD | last bit; PC advances (target if COND) |

`tx_drive_bit` (`:432`) also feeds the CRC, tracks the stuffer's run length,
and applies the line code: NRZ drives the level, NRZI toggles on a 0, Manchester
splits the bit into two halves. With the auto-clock enabled (`CODEC_CFG[7:6]`)
the CLK pin is pulsed too: data changes at the bit start, the peer samples at
mid.

## 3. Receive: `SHIFT_IN`

Each bit, in order:

1. **`DIN` pin → synchroniser → `din_lvl`.** Two flops, so the sample is a
   delayed but stable level; edge detect gives `din_rise`/`din_fall`.
2. **`rx_sample_bit()`** (`:503`) decodes the line code, runs the destuffer
   (USB 6-ones, CAN 5-equal), and calls `rx_funnel`.
3. **`rx_funnel()`** (`:406`) shifts into the ISR:
   MSB mode `isr <= {isr[30:0], bit}`, LSB mode `{isr[31:8], bit, isr[7:1]}`.
4. **`PUSH_RX`** takes `isr[7:0]` (lane 0 by default) and writes `rx_mem`.

Timing is where the modes differ, and it is the whole reason for the two
programming patterns in the repo:

- **The engine owns the clock** (`SHIFT_IN` with auto-clock): sample k lands at
  issue + k·BIT_PERIOD. A UART receiver walks the whole bit period — start
  edge, half-bit check, then `SHIFT_IN ., 8` samples all eight centres.
- **The peer owns the clock** (`CODEC_CFG` auto-clock off): `SHIFT_IN ., 1`
  samples at its *issue*, so the program waits for the peer's edge with
  `WAIT_COND CLK_RISE` and issues a one-bit shift. That is `spi_slave_io`'s
  loop, and it costs ~3 cycles of edge latency plus the shift's completion.

With DPLL enabled, an observed edge re-anchors `bit_dly` to half a bit, which
is how a clock-recovered receiver tracks a peer whose clock drifts.

## 4. `SHIFT_IO`: one instant, both directions

Same tick handler (`pe_engine.v:1180`): `tx_drive_bit(osr[31])`, shift the OSR,
**and** `rx_sample_bit()`. One instruction, one bit period, both directions —
the full-duplex primitive. `spi_master` is `SHIFT_IO ., 8` between CS edges.

## 5. The bridge: one byte per destination per cycle

`pe_top.v:474-566`. It is combinational and evaluated every cycle:

```text
sources        0..2 = engine RX FIFOs (rx_head)     3 = host TX FIFO
destinations   0..2 = engine TX FIFOs               3 = host RX FIFO
control        BRIDGE_EN[n] enables source n
               ROUTEn = {valid[7], dest[2:0]}
```

Per cycle, for each enabled source in order (0, 1, 2, 3):

1. the source has a byte (`rx_count != 0`),
2. the host is not popping that same FIFO this cycle (`!h_rx_popN`),
3. the destination is not already serving another source this cycle
   (`!dst_taken[dsel]`),
4. the destination has room — `dst_ok` checks `tx_count != 8` for an engine and
   `hrx_count != 8` for the host, **and** that the host is not pushing into that
   same engine this cycle (a double write is refused rather than raced),

then: pop the source, push the destination — **in the same cycle**.

Consequences worth knowing before debugging:

- **It never drops.** If the destination is full, nothing moves and the byte
  stays in the source FIFO. Backpressure propagates backwards through the
  chain until it reaches whatever cannot be slowed down — a CPU, or a peer
  that owns the clock. That is where loss actually happens.
- **The throughput is one byte per destination per cycle**, so four
  destinations can move four bytes in one cycle — but only if their sources
  differ. Two sources aimed at one destination are refused by the toolchain
  (`tools/sysgen.py`), and in the RTL the lower-numbered source wins that cycle
  while the other waits (no loss, just order).
- **It stores nothing.** There is no bridge FIFO; the 8+8 bytes of the two
  endpoint queues *are* the buffer.
- **`bridge_active`** (status bit 3) is the OR of every strobe, so the host can
  see that something moved in the cycle it sampled.

## 6. The host side: a register bus, not a data path

| Register | Meaning |
|---|---|
| `0x03` / `0x04` | host TX push / host RX pop |
| `0x05` / `0x06` | host TX status (count, full) / RX status (count, full, head) |
| `0x07` | `BRIDGE_EN`, bit *n* = source *n* |
| `0x08..0x0B` | `ROUTE0..3` = `{valid, dest[2:0]}` |
| engine `+0x9` / `+0xA` | `TX_DATA` / `RX_DATA` |
| engine `+0xB` | `TX_STATUS` = `{26'd0, count[4:0], full}` |
| engine `+0xC` | `RX_STATUS` = `{16'd0, head[15:8], 2'd0, count[5:1], full[0]}` |

The last line is a trap: **`RX_STATUS`'s fields are not where `HOST_RX_STATUS`'s
are** — count at `[5:1]`, full at `[0]`, head at `[15:8]`. A driver written
against one and run against the other reads a plausible wrong number.

Each access is a 5-byte SPI transaction = 40 wire bits per payload byte, which
is why the CPU port (`docs/CPU_PORT.md`) exists: 8 wire bits per byte on engine
pins, 395 kB/s against ~94 kB/s.

## 7. Three timelines, with cycles

**A bridge move:** 1 cycle. `rx_head` is read and the pop asserted together, so
source pop and destination push complete in the same cycle as the decision.

**A CPU-port frame at 3.75 MHz SCLK** (measured 152 cycles, `395 kB/s`):

| Phase | Cycles |
|---|---|
| CS setup: `POP_TX` + `SHIFT_OUT` bit 7 | ~6 |
| 8 bits × (WAIT edge ~3 + SHIFT_IN 4 + SHIFT_OUT 4 + dispatch) | 128 |
| tail: `PUSH_RX`, READY/OVR branch, CS-high wait, `SET_PINS` | ~18 |

**A UART byte at `BIT_PERIOD = 16`:** 10 bit periods = 160 cycles, of which the
`SHIFT_OUT` accounts for 128 and the start/stop bits the rest.

## 8. When it goes wrong, and where to look

| Symptom | Cause | Where |
|---|---|---|
| Bytes vanish at the host | push into a full host TX FIFO is dropped silently | `HOST_TX_STATUS` full bit |
| Bytes vanish at an engine | RX FIFO full: push dropped, `sticky_rxovr` set but **unconnected** | `OVR`/ACK programs, `docs/CPU_PORT.md` |
| A stream stops, nothing lost | bridge stalled on a full destination; backpressure reached a source that cannot slow down | `bridge_active` stuck low, source `RX_STATUS` full |
| Received bytes misaligned | a frame aborted mid-shift and the per-bit watchdog did not fire before the next frame | `RESYNC` in `spi_slave_io` / `cpu_port` |
| Wrong order between two sources | one destination, two sources: the lower index wins each cycle | the route table (`sysgen.py` refuses the duplicate) |

## 9. RTL index

| What | Where |
|---|---|
| FIFO counts, the single update site | `src/pe_engine.v:1240-1262` |
| `tx_full` / `rx_full` / `rx_head` | `src/pe_engine.v:306-309` |
| `POP_TX` | `src/pe_engine.v:903` , `:1223` (`S_POP_WAIT`) |
| `PUSH_RX` | `src/pe_engine.v:925` |
| `rx_funnel` / `rx_sample_bit` / `tx_drive_bit` | `:406` / `:503` / `:432` |
| shift tick (`S_SHIFT`) | `src/pe_engine.v:1049-1215` |
| fetch (`S_FETCH` / `S_FETCH2`, the SRAM fetch cycle) | `:690` / `:694` |
| the crossbar | `src/pe_top.v:474-566` |
| host transport | `src/spi_slave.v` |
| FIFO depth | `src/pe_top.v:62` |

## 10. Host operating model: code, mode, data, observation

The host has four different ways to influence an engine. Keeping them separate
is what makes a host-in-the-loop system continuous instead of a reload loop.

| Plane | What lives there | How the host changes it | Engine halt needed? |
|---|---|---|---|
| **Code** | the 64-word program per engine | `PROG_ADDR` / `PROG_DATA` (`+0xD` / `+0xE`) | **yes** — one SRAM bank shared with fetch |
| **Mode/config** | `BIT_PERIOD`, `CODEC_CFG`, CRC registers, `IN_MAP`/`OUT_MAP`, `MATCH_CFG`, `ENG_CTRL` | config writes (`+0x0..+0x8`, `+0xF`) | no, but apply at a frame/quiet boundary |
| **Data/control bytes** | engine TX/RX FIFOs, host FIFOs, bridge routes | `TX_DATA`/`RX_DATA`, `BRIDGE_EN`/`ROUTE0..3` | **no** — the engine keeps running |
| **Observation** | the 64-edge capture ring in engine 2's SRAM (`docs/EDGE_CAPTURE.md` §11) | arm / dump / re-arm | engine 2 is halted while capturing |

### Resident program, FIFO commands

Load the program once, then send it work through its input FIFO instead of
reloading the store:

```text
WAIT_CMD: POP_TX   ., 0          ; block until the host pushes a byte
          MATCH    CMD_A, 1      ; OSR[7:0] command decode
          MATCH    CMD_B, 1
          BR_BIT   ...
          ; run the selected routine, PUSH_RX the result
          NOP_DLY  WAIT_CMD, 0, ALWAYS
```

- host → engine: write `TX_DATA` (`+0x9`);
- engine decodes with `MATCH` / `BR_BIT` / `DEC_JNZ` / `FLAG_SYNC`;
- engine → host: `PUSH_RX`, host pops `RX_DATA` (`+0xA`), or the bridge moves
  the byte to another engine.

The program store is untouched, so there is no fetch race and no
stop/load/restart cycle. This is the difference between reloading microcode and
having firmware with a command interface.

### Config changes at a safe point

Config registers are consumed by hardware; the program cannot read them. They
are the right place for mode changes (bit rate, line code, CRC, maps, match
pattern). When a change would disturb a live stream, use an ACK handshake:

```text
host:   push CMD_PREPARE
engine: finish the current frame, PUSH_RX an ACK byte, enter a WAIT loop
host:   write BIT_PERIOD / CODEC_CFG / CRC_*
host:   push CMD_GO
engine: continue in the new mode
```

Still no program reload: the engine parks for a few SPI transactions.

### Bridge for continuous byte flow

For continuous translation, preload each protocol once and let the crossbar
move bytes:

```text
engine 0 (protocol A) --RX--> route 0→1 --> engine 1 TX (protocol B)
engine 1 (protocol B) --RX--> route 1→0 --> engine 0 TX (protocol A)
```

The host configures `BRIDGE_EN` / `ROUTE0..3` once, then observes status/FIFOs
or injects bytes at host endpoints. **No per-byte host involvement and no
program reloads.**

### What still needs a reload

- A genuinely new algorithm that does not fit the resident program or its
  dispatch table.
- Any change that must alter instruction flow beyond what a command byte can
  select.

There is no shadow program bank: `PROG_DATA` writes the same 64×32 macro the
engine fetches from (`docs/HOST_INTERFACE.md`), so stop the engine
(`ENG_CTRL` bit 1), load, reconfigure, restart. Up to 64 words × 5.3 µs ≈
341 µs plus the engine run time.

### Limits

- Each engine FIFO is 8 bytes deep; a full-destination bridge stalls, and a
  push into a full queue is dropped (see §1 and §5).
- Host SPI is control-rate: one 5-byte transaction per access (~5.3 µs), so it
  cannot be the per-byte path for a fast protocol.
- Capture is a **bounded snapshot** (64 edges, dumped in ~341 µs); edges during
  dump/clear are lost. It is for timing diagnosis, not continuous monitoring.
- If engine 2 holds the capture store, it cannot also be one of the three
  protocol engines during that session.

Cross-reference: `docs/EDGE_CAPTURE.md` §11 for the capture store/readout and
the host-in-the-loop timing.
