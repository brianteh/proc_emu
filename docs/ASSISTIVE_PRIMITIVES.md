# Assistive primitives in the engine RTL

> 2026-12-13. What the hardware gives you when you invent a new protocol,
> and which made-up-protocol test exercises each one. Nothing here is a
> reconfiguration of the silicon: these are architectural helpers that a
> program composes.

## Configuration (`CODEC_CFG`, register 0x4)

| Bits | Name | What it does |
|---|---|---|
| `[1:0]` | `codec` | Line coding: `0` = plain NRZ, `1`/`2` = coded line (Manchester-style second half is generated when `codec == 2`) |
| `[3:2]` | `stuffer` | `1` = USB bit-stuffing (after six 1s), `2` = CAN stuffing (after five equal bits) |
| `[4]` | `msb` | Bit order for `SHIFT_*`, `PUSH_RX`/`POP_TX` and the CRC |
| `[5]` | `dpll` | Re-anchor the bit timer on every input-data edge (self-clocked streams) |
| `[7:6]` | `autock` | **Auto-clock**: `SHIFT_*` drives `CLK` itself, one pulse per bit (SPI/I2C-style masters) |
| `[8]` | `stretch` | Receive-side clock stretching (`S_STRETCH`) |
| `[9]` | `chain` | Hand a completed shift straight into the next instruction (packet chaining, no FETCH gap) |
| `[10]` | `cpol` | **Clock polarity** (auto-clock only): the level `CLK` rests at, so it also picks which edge is the leading one |
| `[11]` | `cpha` | **Clock phase** (auto-clock only): `0` = sample on the leading edge and change data on the trailing one, `1` = the reverse |

`BIT_PERIOD` (register 0x3) is the full bit in clock cycles; timed delays are
quantised in **half-bit** units (`TIMER_EXPIRED` waits `(IMM × BIT_PERIOD)/2`
cycles, so IMM=2 is one full bit), so a program can build any sub-bit timing
without a second timer.

The four SPI clock modes are `(CPOL, CPHA)` = 0=(0,0), 1=(0,1), 2=(1,0),
3=(1,1). `docs/ISA.md` (auto-clock) has the bit-cell picture, including the
rule that a program whose CPOL differs from the bus's released level must
park `CLK` before it asserts CS.

## Instruction-level helpers

- **`SHIFT_OUT / SHIFT_IN / SHIFT_IO / SHIFT_IMM`** — shift N bits (0 = 32)
  with the codec above. `SHIFT_IO` is full duplex: it drives `DATA` and
  captures `DIN` on the same clock.
- **`POP_TX` / `PUSH_RX`** — move a byte between a FIFO and `OSR`/`ISR`; the
  FIFO conditions (`TX_EMPTY`, `TX_NOT_EMPTY`, `RX_FULL`, `RX_NOT_FULL`) are
  branchable, which is what program-level flow control is built from.
- **`WAIT_COND`** — stall until a wire condition: any pin level/edge
  (`DATA_*`, `CLK_*`, `AUX_*` on the mapped `DIN`/`CIN`/`AIN`), a FIFO flag,
  `CRC_OK`, `STUFF_ERR`, `TIMER_EXPIRED`. An optional watchdog (IMM, in
  half-bits) turns a wait into a timeout that can set `sticky_timeout` or
  branch elsewhere. **The condition name follows the input slot, not the pin
  name**: the maps are `DIN→DATA`, `CIN→CLK`, `AIN→AUX`, so a ready line
  mapped through `AIN` is read with `AUX_IN_1`.
- **`NOP_DLY` with `TIMER_EXPIRED`** — the universal "wait IMM half-bits"
  used for start/stop bits, inter-frame gaps and sampling offsets.
- **`BR_BIT`** — branch on any `OSR` or `ISR` bit: bit-banging a byte out of
  the shift register without a codec.
- **`MATCH`** — branch on a masked 8-bit compare of `ISR` (received) or `OSR`
  (sent) against `{mask, pattern}` in config `+0x2`. Exact byte compare with
  mask 0xFF, a field compare (address, wildcard nibble) with a partial mask, a
  sync-word search in an undescribed protocol with 0x00. Replaces `LINE_SPEC`,
  which only ever implemented "drive DATA low/high" (see `docs/PRIMITIVES.md`).
- **`LOAD_CNT` / `DEC_JNZ`** — a byte loop counter (e.g. payload length).
- **`SET_PINS` and side-sets** — set `DATA`/`CLK`/`AUX` level and output
  enable per instruction (`[DATA=LOW, CLK=TOG, AUX=Z, REBASE]`), including
  `REBASE` to restart the timed-delay origin.
- **`FLAG_SYNC` / `HALT_IRQ`** — software flags and IRQ/halt control, for
  framing state machines and error escalation.

## Limits worth knowing

- The engine has **one** `DATA`/`CLK`/`AUX` slot group per engine. A program
  is a half-duplex translator at most: it cannot drive two pin groups at
  once, and there is no instruction that moves a received byte from `ISR`
  into `OSR`. Byte-for-byte translation between two protocols must go
  through a FIFO pair — the bridge, or the host.
- `ISR` has no clear instruction. MSB-first frames shorter than 8 bits leave
  the previous frame in the upper bits of the next `PUSH_RX` (see
  `docs/MADEUP_PROTOCOLS.md`, F58).
- Auto-clock, the stuffer and the DPLL are mutually exclusive in practice:
  auto-clock is a master-side clock, DPLL is a receiver-side re-anchor.
