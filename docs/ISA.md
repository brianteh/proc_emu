# Protocol Emulator ISA — frozen v0 (Week 1)

> Source: `idea_6.md` with the corrections from `docs/ARCH_REVIEW.md` applied.
> This is the spec the assembler (`tools/asm.py`) and golden model
> (`tools/golden.py`) implement, and the contract the RTL is held to.

## Instruction word (32 bits)

| Bits   | Field    | Width | Notes |
|--------|----------|-------|-------|
| 31:28  | OPCODE   | 4     | 16 opcodes |
| 27:23  | COND     | 5     | 32 condition codes |
| 22:15  | TARGET   | 8     | branch target within the engine's 256-word program store |
| 14:7   | IMM      | 8     | count / delay multiplier / literal / flag select |
| 6:0    | SIDE_SET | 7     | pin actions + legacy REBASE bit, applied the cycle the instruction issues |

**Execution model.** One instruction *issues* per cycle in steady state;
implementation may pipeline fetch→execute (see ARCH_REVIEW #4). A WAIT/SHIFT
instruction *occupies* its slot until its condition/bit-count completes.
Timed operations count their delay from issue through the hardware delay
counter (`dly_cnt`); there is no absolute-timestamp register in the engine.
Bit 6 (`REBASE`) is retained in the instruction encoding as a legacy no-op
(the RTL and golden model ignore it).

## SIDE_SET field

| Bits | Pin slot | Actions |
|------|----------|---------|
| 1:0  | DATA     | 00=Hold, 01=Drive Low, 10=Drive High, 11=Toggle |
| 3:2  | CLK      | 00=Hold, 01=Drive Low, 10=Drive High, 11=Toggle |
| 5:4  | AUX      | 00=Hold, 01=Drive Low, 10=Drive High, 11=Release (OE=0) |
| 6    | REBASE   | legacy bit: accepted/ignored (no `ts`/`now` state in the engine) |

Side-set executes **simultaneously** with the opcode's datapath action. "Drive
High" on an open-drain class pin means *release* (the electrical guard masks
it); the assembler warns but permits it, the hardware makes it safe.

## Opcodes

| Op  | Mnemonic   | Datapath action | PC behavior |
|-----|------------|-----------------|-------------|
| 0x0 | NOP_DLY    | Idle; apply side-set | If COND=TIMER_EXPIRED wait IMM×BIT_PERIOD, else wait IMM cycles; then TARGET if COND else PC+1 |
| 0x1 | WAIT_COND  | Stall until COND; watchdog `IMM×BIT_PERIOD/2` cycles (half-bit units, so IMM=255 at BP=8 is 1020 cycles); 0 = infinite | COND true → PC+1; timeout → TARGET (halt w/ TIMEOUT_ERR if TARGET==PC) |
| 0x2 | SET_PINS  | Drive DATA/CLK/AUX/SEC from IMM[7:0] (values + oe) | Unconditional TARGET (write TARGET=PC+1 for sequential) |
| 0x3 | SHIFT_OUT  | Shift CNT=IMM[4:0] (0⇒32) bits, OSR→codec→DATA; auto-pulse CLK if CODEC_CFG enables | First bit lands AT the issue cycle, bit k at issue+k·BIT_PERIOD, completion at issue+CNT·BIT_PERIOD; then TARGET if COND else PC+1 |
| 0x4 | SHIFT_IN   | Sample CNT bits, DATA→(destuffer/DPLL)→ISR | same (first sample at issue) |
| 0x5 | SHIFT_IO   | Full duplex: OSR out on one CLK phase, ISR in on the other | same |
| 0x6 | SHIFT_IMM  | OSR ← IMM[7:0]; shift 8 bits out | PC+1 after |
| 0x7 | POP_TX     | OSR ← TX FIFO byte | FIFO empty: IMM=0 → stall; IMM≠0 → branch TARGET |
| 0x8 | PUSH_RX    | RX FIFO (or bridge) ← ISR byte; RX_OVR sticky if full | PC+1 (or TARGET if COND) |
| 0x9 | CRC_OP     | IMM[1:0]: 0=reset, 1=append/shift-out, 2=verify, 3=pause/resume feed | Verify fail → TARGET, else PC+1 |
| 0xA | MATCH      | Masked 8-bit compare: `imm[0]` selects ISR (0) / OSR (1), `imm[2:1]` selects byte lane 0..3; compared against `MATCH_CFG = {MASK[15:8], PATTERN[7:0]}` (reset: MASK=0xFF, PATTERN=0x00). `imm` 0/1 preserve the original lane-0 behavior | Match → TARGET, else PC+1 |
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
SHIFT_OUT (NRZ), SHIFT_IN (NRZ, with legacy REBASE side-set), SHIFT_IO, SHIFT_IMM, POP_TX,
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
| 0x15 | TIMER_EXPIRED | delay counter reached zero (IMM × BIT_PERIOD / 2 cycles) |

## Per-engine configuration registers

| Offset | Name | Bits | Meaning |
|--------|------|------|---------|
| 0x0 | CRC_HI | 32 | [15:0] CRC_POLY[31:16], [31:16] CRC_RESID[31:16] (CRC-32 halves; host writes are 32-bit) |
| 0x1 | IN_MAP | 16 | [4:0] DIN, [9:5] CIN, [14:10] AIN input vpin ids |
| 0x3 | BIT_PERIOD | 16 | bit period T in clock cycles |
| 0x4 | CODEC_CFG | 16 | [1:0] line code (0 NRZ, 1 NRZI, 2 Manchester-TX); [3:2] bit-stuff (0 off, 1 USB count 1s insert 0, 2 CAN count equal insert complement); [4] MSB-first; [5] DPLL rebase; [7:6] auto-clock; [8] stretch-wait; [9] packet chain; [13:10] stuff threshold (0 = mode default 6 USB / 5 CAN, 1..15 override) |
| 0x5 | CRC_POLY | 16 | serial LFSR polynomial[15:0] (width from CRC_CTRL) |
| 0x6 | CRC_CTRL | 9 | [5:0] width (1..32; 0→1, >32 clamps), [6] init all-ones, [7] feed enable, [8] reflected mode (right-shifting LFSR, LSB-first data bit) |
| 0x7 | ENG_CTRL | 8 | [0] run, [1] halt, [2] clear FIFOs |
| 0x8 | CRC_RESID | 16 | residue[15:0] the CRC_OP verify compares against (masked by width) |

**Reserved/readback:** the engine stores only the fields it uses — `CODEC_CFG[13:0]`
and `CRC_CTRL[8:0]`; `CODEC_CFG[15:14]` and `CRC_CTRL[15:9]` are ignored by the
datapath. The `pe_top` shadows still return all 16 written bits on a register
read, so host software can round-trip the value it wrote.

**CRC-32 / reflected mode:** the LFSR is 32 bits wide; the high polynomial
and residue halves are written packed in offset `0x0`. `CRC_CTRL[8]=1`
selects the reflected (right-shifting) recurrence
`c' = (c >> 1) ^ (poly if (c[0] ^ b) else 0)`, and `CRC_OP` append shifts the
state out LSB-first through the codec. Reflection needs no extra bit-reversal
hardware: the program supplies the reflected polynomial (CRC-32/ISO-HDLC:
`0xEDB88320`, `crc_ctrl = 0x1E0`, residue `0x340BC6D9` for `"123456789"`)
and shifts data LSB-first (`CODEC_CFG[4]=0`). Reset is all-zeros; init-ones
is selectable; the register is masked to the configured width after every
step.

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
`PUSH_RX` always pushes `isr[7:0]`. A k-bit receive in MSB mode occupies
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

**Auto-clock (CODEC_CFG[7:6] ≠ 0), mode-0 phasing:** data changes at the
falling edge (bit start), the peer is sampled at the rising edge (bit mid,
+HALF). The clock idles low and returns low at the final start tick, which
completes the shift at exactly issue+CNT·BIT_PERIOD. With stretch-wait
(CODEC_CFG[8]) the mid tick defers its sample until the synced CIN reads
high — a peer holding SCL low simply pauses the transaction.

**Unconditional-target rule (fixed in W2 after F13):** every instruction
completes through "TARGET if COND true else PC+1". The assembler therefore
encodes TARGET=PC+1 for instructions that take no target operand
(SHIFT_IMM) — never 0.

FIFOs: 16-deep byte FIFOs per engine (TX, RX) — depth is a synthesis
parameter (`FIFO_DEPTH`), confirmed by the W1 experiment.

**Packet chaining (W3, CODEC_CFG[9]):** when a shift-like instruction
(`SHIFT_OUT/IN/IO/IMM` or a `CRC_OP` append) completes and the next
sequential instruction is also shift-like, the successor's first bit is
driven/sampled at the completion tick. The bit grid does not stretch
across the instruction boundary (the F19 fix). The successor is
prefetched from the program store, so the chain works one instruction
ahead. Admission rules (assembler, `.chain 1`): consecutive shift-like
instructions must use `COND=ALWAYS` and `TARGET=PC+1` (their branch fields
are bypassed), and a chained shift count must be >1.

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
`0x07` BRIDGE_EN, `0x08..0x0B` ROUTE0..3, `0x0C/0x0D` PIN_CLASS/conflict,
`0x0F` CAP_CTRL / CAP_STATUS.
Per-engine base `0x10 + 0x10*e`: `+0x1..+0x8` are the config registers
above, `+0x9/+0xA` TX/RX data, `+0xB/+0xC` FIFO status, `+0xD/+0xE`
program address/data (write auto-increments), `+0xF` OUT_MAP

**Edge capture (engine 2, `CAPTURE=1`):** global `0x0F` write is
`CAP_CTRL` (`[0]` arm, `[1]` clear, `[2]` stop); read is `CAP_STATUS`
(`[6:0]` count, `[7]` full, `[8]` overrun, `[9]` armed). Engine-2
`+0x0E` *read* returns the next `{cycle[15:0], vpin_sync[15:0]}` record and
increments the capture read pointer; engine-2 `+0x0E` *write* remains
`PROG_DATA`. Engine 2 must be halted while armed (its program store is the
ring); `ENG_CTRL` start is refused while armed. The store is overwritten and
must be reloaded after a capture session. See `docs/EDGE_CAPTURE.md` §11.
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
- Side-set keys: DATA/CLK actions LOW/HIGH/TOG; AUX LOW/HIGH/Z; REBASE flag
  (legacy no-op, accepted for encoding compatibility).
- COND defaults to ALWAYS (or the mnemonic's natural condition).
- Directives: `.eng`, `.bit_period`, `.codec`, `.crc_poly`, `.crc_ctrl`,
  `.crc_resid`, `.chain`, `.map`.
- Output: `$readmemh` .hex for RTL sim, big-endian .bin for the RP2350 loader,
  plus a listing with resolved addresses for review.

## Timing admission control (toolchain rule, enforced from Week 2)

The assembler/golden-model pair statically rejects, with the offending
instruction named: (a) any WAIT/SHIFT loop whose worst-case duration cannot
meet its own BIT_PERIOD-derived deadline; (b) any bridge configuration where
two engines subscribe to one RX source (one subscriber per source — the mux
has no arbitration, by design); (c) any pin-class assignment that puts an
open-drain or tri-state signal on a push-pull-only vpin.
