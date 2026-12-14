# Host SPI interface — one slave, an address-decoded register bus

> How `spi_slave.v` reaches the engines, and what it can and cannot do.
> RTL: `pe_top.v:78` (`spi_slave u_spi`), decode by `h_addr[6:4]`.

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

## Register map (summary)

| Range | What |
|---|---|
| `0x00` | ID (`0x50450001`) |
| `0x01` | status: `host_irq`, host-FIFO flags, `bridge_active`, `run0..2`, `pin_conflict` |
| `0x02` | clear IRQ sticky (write) |
| `0x03` / `0x04` | host TX data push / host RX data pop |
| `0x05` / `0x06` | host TX / RX status (count, full, head) |
| `0x07` | `BRIDGE_EN` (bit *n* = source *n*) |
| `0x08..0x0B` | `ROUTE0..3`: `[7]` valid, `[2:0]` destination |
| `0x0C` / `0x0D` / `0x0E` | `PIN_CLASS`, `PIN_CONFLICT`, `BRIDGE_EN` readback |
| `0x0F` | write `CAP_CTRL` (arm/clear/stop), read `CAP_STATUS` (count/full/overrun/armed) |
| per engine `+0x0..+0x8` | `CRC_HI` (packed `{RESID[31:16], POLY[31:16]}`), `IN_MAP`, `MATCH_CFG`, `BIT_PERIOD`, `CODEC`, `CRC_POLY`, `CRC_CTRL`, `ENG_CTRL`, `CRC_RESID` |
| per engine `+0x9` / `+0xA` | `TX_DATA` push / `RX_DATA` pop |
| per engine `+0xB` / `+0xC` | `TX_STATUS` / `RX_STATUS` |
| per engine `+0xD` / `+0xE` / `+0xF` | `PROG_ADDR`, `PROG_DATA` (write auto-increment), `OUT_MAP`; engine-2 `+0x0E` **read** is `CAP_DATA` |

Bridge sources: 0–2 = engines, 3 = host TX. Destinations: 0–2 = engines,
3 = host RX. So the host is a real data endpoint as well as the loader.

## What it can do

- **Load programs** — `PROG_ADDR` then `PROG_DATA` per word, per engine.
- **Configure** — `BIT_PERIOD`, `CODEC` (auto-clock/MSB/DPLL/stuffer/stretch/
  chain), CRC, input and output pin maps.
- **Run control** — start / stop / clear FIFOs through `ENG_CTRL`.
- **Move bytes** — push into an engine's TX FIFO, pop from its RX FIFO, or
  use the host FIFOs and the bridge to route engine ↔ host.
- **Observe** — FIFO counts/full/head, run bits, IRQ, pin conflicts.
- **Capture edges** — engine 2's `CAPTURE=1` mode records
  `{cycle[15:0], vpin_sync[15:0]}` on vpins 0–15 into its own 64×32 store;
  arm/clear/stop at global `0x0F`, dump at engine-2 `+0x0E` read. Engine 2 is
  halted while armed (`docs/EDGE_CAPTURE.md` §11).

## What it cannot do

- **No direct pin access.** Every protocol pin belongs to an engine's
  `DATA`/`CLK`/`AUX` slots; the host cannot drive or sample the wire.
- **No atomic reload while running.** `PROG_DATA` writes the same store the
  engine fetches from — stop the engine (`ENG_CTRL` bit 1) first.
- **Control-rate, not streaming.** Each access is a 5-byte SPI transaction
  (address + 4 data bytes), so it is for loading, configuration and
  low-rate byte movement, not for carrying a protocol.
- **Host FIFOs are 8 deep** and a push into a full one is dropped silently
  (documented gap); feed from the status counts.

## Operating model

Do not use program loads as the control channel. The split that keeps an engine
running is: **code loaded once; commands through `TX_DATA`/`RX_DATA`; mode
changes through config registers at frame boundaries; bytes through the bridge;
capture for bounded timing snapshots.** Full detail, examples and limits are in
`docs/DATA_PATH.md` §10.
