# Protocol Emulator ISA — frozen v0 (Week 1)

> Source: `idea_6.md` with the corrections from `docs/ARCH_REVIEW.md` applied.
> This is the spec the assembler (`tools/asm.py`) and golden model
> (`tools/golden.py`) implement, and the contract the RTL is held to.

## Instruction word (32 bits)

| Bits   | Field    | Width | Notes |
|--------|----------|-------|-------|
| 31:28  | OPCODE   | 4     | 16 opcodes |
| 27:23  | COND     | 5     | 32 condition codes |
| 22:15  | TARGET   | 8     | branch target within the engine's program slice |
| 14:7   | IMM      | 8     | count / delay multiplier / literal / flag select |
| 6:0    | SIDE_SET | 7     | pin actions + timer rebase, applied the cycle the instruction issues |

**Execution model.** One instruction *issues* per cycle in steady state;
implementation may pipeline fetch→execute (see ARCH_REVIEW #4). A WAIT/SHIFT
instruction *occupies* its slot until its condition/bit-count completes. The
absolute-timestamp rule: delays add to the engine's stored target `ts`, never
to `now`; `REBASE` sets `ts := now`. This is what keeps long frames drift-free
and makes asynchronous receive re-anchored (`idea_1` §4.1).

## SIDE_SET field

| Bits | Pin slot | Actions |
|------|----------|---------|
| 1:0  | DATA     | 00=Hold, 01=Drive Low, 10=Drive High, 11=Toggle |
| 3:2  | CLK      | 00=Hold, 01=Drive Low, 10=Drive High, 11=Toggle |
| 5:4  | AUX      | 00=Hold, 01=Drive Low, 10=Drive High, 11=Release (OE=0) |
| 6    | REBASE   | 1 = snap `ts := now` on issue |

Side-set executes **simultaneously** with the opcode's datapath action. "Drive
High" on an open-drain class pin means *release* (the electrical guard masks
it); the assembler warns but permits it, the hardware makes it safe.

## Opcodes

| Op  | Mnemonic   | Datapath action | PC behavior |
|-----|------------|-----------------|-------------|
| 0x0 | NOP_DLY    | Idle; apply side-set | If COND=TIMER_EXPIRED wait IMM×BIT_PERIOD/2, else wait IMM cycles; then TARGET if COND else PC+1 |
| 0x1 | WAIT_COND  | Stall until COND; watchdog `IMM×BIT_PERIOD/2` cycles (half-bit units, so IMM=255 at BP=8 is 1020 cycles); 0 = infinite | COND true → rebase, PC+1; timeout → TARGET (halt w/ TIMEOUT_ERR if TARGET==PC) |
| 0x2 | SET_PINS  | Drive DATA/CLK/AUX from IMM[5:0] (level + oe per wire; IMM[7:6] is ignored — there is no fourth pin) | Unconditional TARGET (write TARGET=PC+1 for sequential) |
| 0x3 | SHIFT_OUT  | Shift CNT=IMM[4:0] (0⇒32) bits, OSR→codec→DATA; auto-pulse CLK if CODEC_CFG enables | First bit lands AT the issue cycle, bit k at issue+k·BIT_PERIOD, completion at issue+CNT·BIT_PERIOD; then TARGET if COND else PC+1 |
| 0x4 | SHIFT_IN   | Sample CNT bits, DATA→(destuffer/DPLL)→ISR | same (first sample at issue) |
| 0x5 | SHIFT_IO   | Full duplex: OSR out on one CLK phase, ISR in on the other | same |
| 0x6 | SHIFT_IMM  | OSR ← IMM[7:0]; shift 8 bits out | PC+1 after |
| 0x7 | POP_TX     | OSR ← TX FIFO byte | FIFO empty: IMM=0 → stall; IMM≠0 → branch TARGET |
| 0x8 | PUSH_RX    | RX FIFO (or bridge) ← ISR byte; RX_OVR sticky if full | PC+1 (or TARGET if COND) |
| 0x9 | CRC_OP     | IMM[1:0]: 0=reset, 1=append/shift-out, 2=verify, 3=pause/resume feed | Verify fail → TARGET, else PC+1 |
| 0xA | MATCH      | Masked 8-bit compare: `(imm[0] ? OSR : ISR)[7:0] & MASK` against `PATTERN & MASK`, both from config `+0x2 = {MASK[15:8], PATTERN[7:0]}` (reset: MASK=0xFF, PATTERN=0x00) | Match → TARGET, else PC+1 |
| 0xB | LOAD_CNT   | LOOP_CNT ← IMM[7:0] | PC+1 |
| 0xC | DEC_JNZ    | LOOP_CNT ← LOOP_CNT−1 | ≠0 → TARGET, else PC+1 |
| 0xD | BR_BIT    | Test IMM-selected ISR/OSR bit vs IMM-selected expected level | Match → TARGET, else PC+1 |
| 0xE | FLAG_SYNC  | IMM[2:0] selects flag 0..7; IMM[4:3]: 0=set, 1=clear, 2=wait-set, 3=wait-clear | Wait modes stall; then PC+1 |
| 0xF | HALT_IRQ   | IMM=1 → halt (release pins per class); else assert host_irq and jump TARGET | as stated |

**`LINE_SPEC` is retired.** It was opcode 0xA and its documentation promised
five symbols (I²C START/STOP, USB SE0, NLP, CAN bit). In the RTL and in
`tools/golden.py` only two ever existed — "drive DATA low" and "drive DATA
high" — and values 2–15 halted the lane with `sticky_config`, releasing the
pins. Those two behaviours are exactly `SET_PINS` with the DATA bits set, so
`programs/i2c_master.asm` now writes `SET_PINS ., 0x0E` (SDA low, SCL held
high) or `SET_PINS ., 0x0F` (SDA high, which on an open-drain pin is a
release), and 0xA carries `MATCH` instead. Verified by
`verif/top/test_match.py`.

**Week-1 RTL scope** (engine-0, no codec/CRC yet): NOP_DLY, WAIT_COND, SET_PINS,
SHIFT_OUT (NRZ), SHIFT_IN (NRZ, with REBASE), SHIFT_IO, SHIFT_IMM, POP_TX,
PUSH_RX, LOAD_CNT, DEC_JNZ, BR_BIT, HALT_IRQ. CRC_OP / FLAG_SYNC landed in
Week 2; LINE_SPEC was replaced by MATCH in the generalisation pass
(`docs/PRIMITIVES.md`).

## Condition codes

| Code | Name | True when |
|------|------|-----------|
| 0x00 | ALWAYS | 1 |
| 0x01 | NEVER | 0 |
| 0x02/0x03 | DATA_IN_1 / DATA_IN_0 | primary data-in level |
| 0x04/0x05 | DATA_RISE / DATA_FALL | edge on data-in (from synchronizer) |
| 0x06/0x07 | CLK_IN_1 / CLK_IN_0 | clock-in level (I²C stretch detect) |
| 0x08/0x09 | CLK_RISE / CLK_FALL | edge on clock-in |
| 0x0A/0x0B | AUX_IN_1 / AUX_IN_0 | aux/CS level |
| 0x0C/0x0D | AUX_RISE / AUX_FALL | edge on aux-in |
| 0x0E | USB_SE0 | both differential pins low |
| 0x0F/0x10 | TX_EMPTY / TX_NOT_EMPTY | TX FIFO state |
| 0x11/0x12 | RX_FULL / RX_NOT_FULL | RX FIFO state |
| 0x13/0x14 | CRC_OK / STUFF_ERR | hardware flags |
| 0x15 | TIMER_EXPIRED | `now − ts >= IMM × BIT_PERIOD / 2` — half-bit units, the RTL computes `(IMM*BIT_PERIOD)>>1` (`src/pe_engine.v:245`) |

## Per-engine configuration registers

| Offset | Name | Bits | Meaning |
|--------|------|------|---------|
| 0x1 | IN_MAP | 16 | [4:0] DIN, [9:5] CIN, [14:10] AIN input vpin ids |
| 0x3 | BIT_PERIOD | 16 | bit period T in clock cycles |
| 0x4 | CODEC_CFG | 16 | [1:0] line code (0 NRZ, 1 NRZI, 2 Manchester-TX); [3:2] bit-stuff (0 off, 1 USB 6×1, 2 CAN 5×); [4] MSB-first; [5] DPLL rebase; [7:6] auto-clock; [8] stretch-wait; [9] packet chain; [10] CPOL, [11] CPHA (SPI clock phasing, auto-clock only) |
| 0x5 | CRC_POLY | 16 | serial LFSR polynomial (width from CRC_CTRL) |
| 0x6 | CRC_CTRL | 8 | [5:0] width (1..16), [6] init all-ones, [7] feed enable |
| 0x7 | ENG_CTRL | 8 | [0] run, [1] halt, [2] clear FIFOs |
| 0x8 | CRC_RESID | 16 | the residue CRC_OP verify compares against |

**Receive convention (F11):** both funnel modes assemble the byte at
`isr[7:0]`; they differ only in bit order. `PUSH_RX` pushes `isr[7:0]`
by default; **IMM[1:0] selects the ISR byte lane** (0..3), so an
MSB-mode multi-byte receive in one shift pushes lanes 3..1 in order.

**NRZI decode is transition-based (F15):** a bit is 0 iff a line
transition was observed since the previous sample; transitions are
tracked continuously (across instruction gaps), so the decode survives
mid-packet dispatch.

**Shifts count LOGICAL bits (F16):** a discarded stuffed RX sample (or
an owed TX stuff bit) does not decrement the counter — the shift
auto-extends over the stuffed wire bit. The decrement is single-site,
on consumed data bits only.

**Packet framing (F17):** a receive packet's SYNC must be edge-first
(0x01 MSB-first: transition on bit 0) so the WAIT edge and the first
sample agree. The natural dispatch lands the next shift's first sample
past the transition strobe; adding a half-bit walk overshoots.

**Receive convention (fixed in W2 after F11):** both funnel modes assemble
the received byte at `isr[7:0]`; they differ only in bit ORDER (LSB-first:
first bit lands in `isr[0]`, MSB-first: first bit lands in `isr[7]`).
`PUSH_RX` pushes `isr[7:0]` by default, but IMM[1:0] selects the ISR
byte lane, so a multi-byte MSB-mode receive pushes lanes 3..1 in order
(see the receive convention above). A k-bit receive in MSB mode occupies
`isr[k-1:0]` (so BR_BIT on a 1-bit MSB-mode sample tests bit index 0); in
LSB mode it occupies `isr[7:8-k]`.

**Transmit convention:** `POP_TX`/`SHIFT_IMM` load the byte so the FIRST
driven bit is the MSB in MSB mode (byte at the top of the OSR) or the LSB in
LSB mode (byte at the bottom).

**`POP_TX` uses BOTH fields, on opposite paths.** With a byte available the PC
follows `COND` (`ALWAYS` takes `TARGET`), so a non-blocking pop is
`POP_TX ., 0` (target = PC+1) or `POP_TX T, imm, NEVER` (byte -> OSR and
continue at PC+1). Only the EMPTY case reads `IMM`: `IMM=0` stalls inside the
instruction, `IMM≠0` jumps to `TARGET`. Writing `POP_TX T, 1` with the default
`ALWAYS` therefore jumps to `T` *with* a byte loaded — the starvation path is
entered exactly when the FIFO is not empty. `programs/spi_slave_io.asm` is the
first program to use this path; it uses `POP_TX IDLE_TX, 1, NEVER`.

**Auto-clock (CODEC_CFG[7:6] ≠ 0), bit cells and clock phasing:** a bit
cell is two half-bit ticks. SCLK rests at `CPOL` (CODEC_CFG[10]), leaves it
on the leading tick (`1−CPOL`) and returns to it on the trailing one.
`CPHA` (CODEC_CFG[11]) says which of the two ticks carries the sample: with
CPHA=0 a bit is launched on the trailing tick and the peer is sampled on the
leading one, so bit 0 is already driven at the issue tick; with CPHA=1 the
launch moves to the leading tick and the sample to the trailing one, so the
first half bit of the instruction drives nothing new and the OSR still points
at bit 0 when the first edge arrives. The bit grid does not move either way:
one BIT_PERIOD per bit, launch-to-sample is exactly HALF, and the shift
completes at issue+CNT·BIT_PERIOD with SCLK back at `CPOL`.

That gives the four SPI clock modes as `(CPOL, CPHA)`: 0=(0,0), 1=(0,1),
2=(1,0), 3=(1,1). Mode 0 is both bits at their reset value, so a program
that never writes [11:10] gets the phasing above. The two bits only move
where the sample and the data change sit inside the cell; they are inert
when the auto-clock is off, where the WAIT_COND edge conditions pick the
edges instead. Three consequences are worth stating for a program:

- **SCLK's idle level is the peer's, and this project's bus releases HIGH.**
  The engine defines no idle level for a released CLK slot: it only drops
  `drv_clk_oe` (`release_pins`, `src/pe_engine.v:424`), so an undriven SCLK
  is whatever the board makes it. This project's convention is released =
  HIGH (a pull-up: `verif/top/test_emu.py` defaults `EMU_EXT_IN` to `0x1f`,
  `docs/EXTERNAL_CROSSCHECK.md` calls the idle bus "released-high"). On such
  a bus **CPOL=1's idle level *is* the released level**, so modes 2 and 3
  need no parking step, and it is the **CPOL=0** programs (modes 0 and 1)
  that must park SCLK **low before CS asserts**. The engine drives SCLK to
  CPOL at the first shift's *issue tick*, which is inside an already-active
  CS window, so without the park the line falls from the released HIGH to
  CPOL inside the frame and a CPOL=0 peer reads that as the trailing edge of
  bit 0. Park with `NOP_DLY ., 2, TIMER_EXPIRED, [CLK=LOW]` before
  `[AUX=LOW]`, or drive `[CLK=LOW, AUX=LOW]` on the CS instruction itself;
  both CPOL=0 programs in the tree (`spi_master.asm`, `spi_master_mode1.asm`)
  follow the rule, and modes 2/3 need no park because their CPOL is the
  released level. A push-pull peer that releases LOW inverts the two cases:
  then every CPOL=1 program needs the park instead.
- **One shift is one byte unless packet chaining is on.** Consecutive
  `SHIFT_*` instructions are 3 cycles apart when the previous one completes
  (`S_FETCH → S_FETCH2 → S_EXEC`, `src/pe_engine.v:822-832`), so with chaining
  off the half-bit grid breaks at every instruction boundary and a multi-byte
  SPI transfer needs one CS window per byte. The break is measurable: at
  BIT_PERIOD=16 every SCLK edge inside a byte follows the previous one by 8
  cycles (HALF), and the edge that closes byte k to the one that opens byte
  k+1 is **11** (HALF+3). With CODEC_CFG[9] set the successor issues on the
  completion tick and the same gap is 8, including across the boundary — see
  *Packet chaining*, below. After a shift the drive stays enabled at its last
  level, so a *later* window opens already parked and only the first window
  after idle depends on the park program instruction. That is why both suites
  assert the per-window edge count (16 per byte, no issue-tick edge anywhere)
  rather than a single aggregate.
- With stretch-wait (CODEC_CFG[8]) the CPHA=0 leading tick defers its sample
  until the synced CIN reads high — a peer holding SCL low simply pauses the
  transaction. The stretch hook belongs to the sampling tick, so a CPHA=1
  shift (which samples on the trailing tick) does not stretch.

**Unconditional-target rule (fixed in W2 after F13):** every instruction
completes through "TARGET if COND true else PC+1". The assembler therefore
encodes TARGET=PC+1 for instructions that take no target operand
(SHIFT_IMM) — never 0.

FIFOs: byte FIFOs per engine (TX, RX), depth set by the `FIFO_DEPTH`
parameter. **The shipped top instantiates them 8 deep** (`src/pe_top.v:62,
FIFO_DEPTH = 8`); `src/pe_engine.v:30` merely *defaults* to 16, and a push
into a full FIFO is dropped silently. Anything that queues more than the
depth the top actually builds will see a truncated stream — read
`BASE + 0xB` (`{tx_count, tx_full}`) rather than assuming a depth.

**Packet chaining (W3, CODEC_CFG[9]):** when a shift-like instruction
(`SHIFT_OUT/IN/IO/IMM` or a `CRC_OP` append) completes and the next
sequential instruction is also shift-like, the successor's first bit is
driven/sampled at the completion tick. The bit grid does not stretch
across the instruction boundary (the F19 fix). The successor is
prefetched from the program store, so the chain works one instruction
ahead. Admission rules (assembler, `.chain 1`): consecutive shift-like
instructions must use `COND=ALWAYS` and `TARGET=PC+1` (their branch fields
are bypassed), and a chained shift count must be >1.

**Packet chaining on the auto-clock path (CODEC_CFG[9] with the auto-clock
active)** works the same way and is what turns the engine into a frame
transmitter: the successor `SHIFT_*` issues on the completion tick, so its
first bit lands there, SCLK rests at CPOL for **zero** cycles between bytes,
no edge is added and none is missing (16 per byte, 64 in a four-byte frame),
and the boundary gap between SCLK edges is HALF — identical to the gap inside
a cell (measured 8 at BIT_PERIOD=16, versus 11 with chaining off). The
successor's byte comes **from the TX FIFO at the hand-over tick**, because
the previous byte has consumed the OSR and a `POP_TX` in between would be
exactly the fetch gap the chain exists to remove; a frame is therefore one
`POP_TX` (the first byte) followed by N `SHIFT_*` runs, and `programs/
spi_master_multi.asm` is the worked example (4 bytes, one CS window). Two
consequences worth stating: with chaining **off** nothing re-arms the OSR, so
a second shift in the same frame repeats `0x00`; and the FIFO reload is
gated on `CODEC_CFG[9]` everywhere, so a `.chain`-clear program behaves
exactly as it did before the feature. Admission on this path is a `SHIFT_*`
successor only — a `CRC_OP` append has no auto-clock form (it drives through
the codec on a plain bit grid) and is refused rather than given an invented
clock phase. Phasing: with CPHA=0 the successor's bit 0 is launched on the
completion tick itself (the trailing edge of the last cell); with CPHA=1 the
hand-over only enables the output buffer there, and the leading edge half a
bit later launches it — the grid is the same either way.

**SHIFT_IMM preserves the OSR (W3):** the literal is shifted from a
dedicated `imm_sh` register. A payload preloaded into the OSR with
`POP_TX` therefore survives the `SHIFT_IMM` SYNC/PID and is available for
the following `SHIFT_OUT` — the construction `usb_tx.asm` uses.

## Chip top and host bus (W3)

The chip top (`src/pe_top.v`) instantiates three engines and one shared
`pe_sync`. The host SPI slave is Mode 0, 5 bytes per transaction:
`{R/W, A[6:0]}` then four big-endian data bytes. Pin map:

| Pins | Use |
|---|---|
| `ui_in[2:0]` | host SPI CS_N, SCLK, MOSI |
| `ui_in[7:3]` | engine vpins 0..4 |
| `uio[7:0]` | engine vpins 5..12 |
| `uo_out[0] / [1]` | host MISO / IRQ |
| `uo_out[7:2]` | engine vpins 13..18 |

Global registers: `0x00` ID, `0x01` STATUS, `0x02` IRQ_CLEAR,
`0x03/0x04` host TX/RX data, `0x05/0x06` host FIFO status,
`0x07` BRIDGE_EN, `0x08..0x0B` ROUTE0..3, `0x0C/0x0D` PIN_CLASS/conflict.
Per-engine base `0x10 + 0x10*e`: `+0x1..+0x8` are the config registers
above, `+0x9/+0xA` TX/RX data, `+0xB/+0xC` FIFO status, `+0xD/+0xE`
program address/data (write auto-increments), `+0xF` OUT_MAP
(DATA[4:0], CLK[9:5], AUX[14:10]).

The 4×4 bridge has sources 0..2 = engine RX and 3 = host TX;
destinations 0..2 = engine TX and 3 = host RX. There is one route per
source, and the toolchain (`tools/sysgen.py`) refuses two sources on one
destination and two engines on one output pin.

## Assembler syntax

```
; comment
LABEL:  MNEMONIC  TARGET_LABEL|., IMM, [COND], [DATA=0, CLK=1, AUX=Z, REBASE]
```

- `IMM` accepts dec/0x/0b literals; `.` means "next instruction".
- Side-set keys: DATA/CLK actions LOW/HIGH/TOG; AUX LOW/HIGH/Z; REBASE flag.
- COND defaults to ALWAYS (or the mnemonic's natural condition).
- Directives: `.eng`, `.bit_period`, `.codec`, `.crc_poly`, `.crc_ctrl`,
  `.crc_resid`, `.chain`, `.pin_class`, `.map`.
- `.pin_class <mask>`: one bit per vpin, bit *i* set means vpin *i* is
  open-drain (driving high releases the line instead of driving it). This is
  the only way a program can state a requirement its bus depends on, because
  PIN_CLASS (`0x0C`) is a register **no instruction can write**: the host
  software must write it after load (the hardware bitstream loader does not),
  and the value is carried into `cfg.json` for that purpose. The test harness
  and `make emu` apply it automatically as a read-modify-write, so two engines'
  declarations compose; a program that needs the class *unwritten* (to show the
  push-pull failure mode) opts out with `apply_pin_class=False`. Only vpins
  `5..12` (`uio`) can implement it — `0..4` are
  `ui_in` inputs the top cannot drive, and `13..18` are `uo_out` with no
  output enable, so the RTL drives them **high** on release and the line fights
  the bus. Masks naming those pins, or wider than the 19-bit register, are
  rejected at assembly.
- `.map <SLOT> <vpin>`: `0..18` are the chip's pins (`ui_in[3..7]`,
  `uio[0..7]`, `uo_out[2..7]`); **31 means "no pin"** for a slot this program
  does not use. Ids 19..30 are rejected: the RTL ties every id ≥ 19 to 0, so
  such a map would read low forever with no error, and driving a slot mapped to
  31 is a no-op the assembler warns about.
- Output: `$readmemh` .hex for RTL sim, big-endian .bin for the RP2350 loader,
  plus a listing with resolved addresses for review.

## Timing admission control (toolchain rule, enforced from Week 2)

The assembler/golden-model pair statically rejects, with the offending
instruction named: (a) any WAIT/SHIFT loop whose worst-case duration cannot
meet its own BIT_PERIOD-derived deadline; (b) any bridge configuration where
two engines subscribe to one RX source (one subscriber per source — the mux
has no arbitration, by design); (c) any pin-class assignment that puts an
open-drain or tri-state signal on a push-pull-only vpin.
