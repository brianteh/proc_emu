# Host SPI interface — one slave, an address-decoded register bus

> **Status:** current spec (three-engine SRAM tree; RTL updated 2026-12-17
> after the `sram_g38` signoff with USB-LS pair mode and host-visible sticky
> overflow/error flags — fresh harden required). How `spi_slave.v` reaches the
> engines, and what it can and cannot do. RTL: `pe_top.v` (`spi_slave u_spi`,
> decode by `h_addr[6:4]`; see `src/pe_top.v` header for the register map;
> `FIFO_DEPTH`/`HOST_DEPTH` are module parameters, default 8).

## The picture

```text
ui_in[2:0] ─► spi_slave u_spi ─► h_addr / h_wdata / h_wr / h_rd
                                    │
                   address decode by h_addr[6:4]
                   ┌────────────────┬────────────────┬─────────────┐
              3'd0 │           3'd1 │           3'd2 │ 3'd3        │
           global   │        engine 0 │        engine 1 │ engine 2   │
         0x00–0x0F  │       0x10–0x1F │       0x20–0x2F │ 0x30–0x3F  │
```

It is **one** bus, not three links: the upper address bits select the
engine, the low nibble the register. Every engine's `prog_wr`, `cfg_wr`,
`tx_push` and `rx_pop` come from this decode (e.g. `h_tx_push0 =
h_wr && addr[6:4]==1 && addr[3:0]==9`; `h_tx_push2` uses `addr[6:4]==3`).

**SPI timing constraints:** `SCLK` must be below `clk/4` (tests use `clk/8`,
7.5 MHz at 60 MHz); CS_N must be high between transactions so the
synchroniser sees the falling edge; CS/SCLK/MOSI pass through a 3-flop
synchroniser. A read transaction still clocks four dummy data bytes, and the
read side effect (`rd` pulse) happens one clock after the command byte.

## Register map (summary)

| Range | What |
|---|---|
| `0x00` | ID (`0x50450001`) |
| `0x01` | STATUS (RO): `[0]` host_irq (sticky OR of engine irqs), `[1]` host TX not empty, `[2]` host RX not empty, `[3]` bridge_active, `[4]` run0, `[5]` run1, `[6]` run2, `[7]` pin_conflict |
| `0x02` | IRQ_CLEAR / STICKY_CLR (WO, any data): clears the host IRQ sticky, `HOST_TX_OVR`, `ENG_TX_OVR0..2`, and all engine error stickies (via the internal engine clear) |
| `0x03` / `0x04` | host TX data push / host RX data pop (read pops; returns 0 when empty) |
| `0x05` | HOST_TX_STATUS (RO): `count[5:1]` (`(st>>1)&0x1F`), `full[0]`, `[6]` `HOST_TX_OVR` (sticky; set when a push arrives while full) |
| `0x06` | HOST_RX_STATUS (RO): `head[15:8]`, `count[5:1]`, `full[0]`, `[7:6]=0`, `[31:16]=0` |
| `0x07` | `BRIDGE_EN` (RW): bit *n* enables source *n* |
| `0x08..0x0B` | `ROUTE0..3` (RW): `{valid[7], dest[2:0]}` |
| `0x0C` | `PIN_CLASS` (RW, 19 bits): bit=1 selects open-drain (release-on-high; effective on bidirectional vpins 5–12; output-only vpins still drive, inputs cannot drive); reset 0 |
| `0x0D` | `PIN_CONFLICT` (RO, sticky since reset): set when two engines drive one vpin or any engine drives input-only vpin 0–4 |
| `0x0E` | read: `BRIDGE_EN[3:0]` (RO duplicate of readable `0x07`) + sticky flags: `[4]` `HOST_TX_OVR`, `[10:8]` `ENG_RX_OVR0..2`, `[13:11]` `ENG_TX_OVR0..2`, `[16:14]` `ENG_TIMEOUT0..2`, `[19:17]` `ENG_CONFIG0..2`, `[22:20]` `ENG_STUFF0..2`, `[25:23]` `ENG_CRCERR0..2`, `[31:26]=0`; writes ignored |
| `0x0F` | write `CAP_CTRL`: `[0]` arm, `[1]` clear, `[2]` stop; read `CAP_STATUS`: `[6:0]` count[6:0], `[7]` full, `[8]` overrun, `[9]` armed, `[11:10]` count[8:7] (9-bit count, 0..256; engine 2 capture only) |
| per engine `+0x0..+0x8` | `CRC_HI` (`+0x0`, packed `{RESID[31:16], POLY[31:16]}`), `IN_MAP` (`+0x1`), `MATCH_CFG` (`+0x2`: `{MASK[15:8], PATTERN[7:0]}`, reset `0xFF00`), `BIT_PERIOD` (`+0x3`), `CODEC_CFG` (`+0x4`: `[14]` `PAIR_EN`, `[13:10]` `stuff_thr`, `[9:0]` line code/stuff/bit order/DPLL/auto-clock/stretch/chain; stored `[14:0]`), `CRC_POLY` (`+0x5`), `CRC_CTRL` (`+0x6`), `ENG_CTRL` (`+0x7`: `[0]` run/start, `[1]` halt, `[2]` clear FIFOs), `CRC_RESID` (`+0x8`). Resets: `IN_MAP = 0x7FFF` (all inputs none), others 0 |
| per engine `+0x9` / `+0xA` | `TX_DATA` push / `RX_DATA` pop (read pops) |
| per engine `+0xB` / `+0xC` | `TX_STATUS`: count `[5:1]`, full `[0]`, `[6]` `ENG_TX_OVR` (sticky direct host push into full FIFO); `RX_STATUS`: head `[15:8]`, `[7:6]=0`, count `[5:1]`, full `[0]`, `[16]` `ENG_RX_OVR` (sticky), `[17]` `ENG_TIMEOUT`, `[18]` `ENG_CONFIG`, `[19]` `ENG_STUFF`, `[20]` `ENG_CRCERR`, `[31:21]=0` |
| per engine `+0xD` / `+0xE` / `+0xF` | `PROG_ADDR` (8-bit shadow; store uses all 8 bits = 256 words), `PROG_DATA` (write auto-increments; engine-2 `+0x0E` **read** is `CAP_DATA`, write remains `PROG_DATA`), `OUT_MAP` (`[4:0]` DATA, `[9:5]` CLK, `[14:10]` AUX; 31 = none; reset `0x7FFF`) |

Bridge sources: 0–2 = engines, 3 = host TX. Destinations: 0–2 = engines,
3 = host RX. So the host is a real data endpoint as well as the loader.

## What it can do

- **Load programs** — `PROG_ADDR` then `PROG_DATA` per word, per engine.
- **Configure** — `BIT_PERIOD`, `CODEC_CFG` (line code, stuffing/threshold,
  bit order, DPLL, auto-clock, stretch, chain), CRC registers, `MATCH_CFG`,
  `IN_MAP`/`OUT_MAP`, `ENG_CTRL`.
- **Run control** — start / stop / clear FIFOs through `ENG_CTRL`.
- **Move bytes** — push into an engine's TX FIFO, pop from its RX FIFO, or
  use the host FIFOs and the bridge to route engine ↔ host.
- **Observe** — FIFO counts/full/head, run bits, IRQ, pin conflicts, and
  host-visible sticky overflow/error flags: `HOST_TX_OVR` (0x05 bit 6),
  per-engine `ENG_TX_OVR` (engine `+0xB` bit 6), per-engine `ENG_RX_OVR` and
  other engine stickies (engine `+0xC` bits 16–20), aggregated at 0x0E.
- **Clear stickies** — write any data to global `0x02`; this clears host IRQ,
  host/engine overflow stickies and all engine error stickies but does not
  touch FIFO contents or counts.
- **Capture edges** — engine 2's `CAPTURE=1` mode records
  `{cycle[15:0], vpin_sync[15:0]}` on vpins 0–15 into its own 256×32 store
  (up to 256 records; 9-bit count with high bits in `CAP_STATUS[11:10]`);
  arm/clear/stop at global `0x0F`, dump at engine-2 `+0x0E` read. Engine 2 is
  halted while armed (`docs/EDGE_CAPTURE.md` §11).

## What it cannot do

- **No direct pin access.** Every protocol pin belongs to an engine's
  `DATA`/`CLK`/`AUX` slots; the host cannot drive or live-read the wire. The
  only pin observation is the engine-2 capture snapshot (vpins 0–15).
- **No atomic reload while running.** `PROG_DATA` writes the same store the
  engine fetches from — stop the engine (`ENG_CTRL` bit 1) first.
- **Control-rate, not streaming.** Each access is a 5-byte SPI transaction
  (address + 4 data bytes), so it is for loading, configuration and
  low-rate byte movement, not for carrying a protocol.
- **Host FIFOs are 8 deep by default** (`HOST_DEPTH` parameter); a push into
  a full one is dropped but now latches `HOST_TX_OVR` (0x05 bit 6 / 0x0E
  bit 4). Feed from the status counts or poll the sticky flag. The bridge has
  no wire backpressure: it stops moving bytes when a destination FIFO is full,
  and overflow at an engine RX FIFO latches `ENG_RX_OVR` (engine `+0xC`
  bit 16 / 0x0E bits 8–10).

## Operating model

Do not use program loads as the control channel. The split that keeps an engine
running is: **code loaded once; commands through `TX_DATA`/`RX_DATA`; mode
changes through config registers at frame boundaries; bytes through the bridge;
capture for bounded timing snapshots.** Full detail, examples and limits are in
`docs/DATA_PATH.md` §10.
