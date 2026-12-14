# UART framing variants — what the chip sends, what a test proves

> The engine has no UART. Every framing in this document is a 64-word program
> plus a few configuration registers (`docs/ISA.md`), so "8E1 support" is a
> claim about microcode and its verification, not about a silicon block. This
> page is the register: which variants exist, which program emits or accepts
> each one, and — the part that matters — which of them a test has actually
> driven on a pin.
>
> Companions: `docs/ISA.md` (instruction encoding, CRC registers),
> `docs/PRIMITIVES.md` (the CRC as a general primitive),
> `docs/ASSISTIVE_PRIMITIVES.md` (a CODEC_CFG/instruction catalogue of the
> assistive primitives and the test that exercises each one),
> `tools/linecode.py` (the decoder oracles), `tools/baud_table.py`
> (BIT_PERIOD arithmetic).
>
> Every number below is reproduced by a test that asserts it, or is labelled
> *argued* where nothing in the tree can. The cycle-exact ones come from
> `verif/engine/test_parity_cosim.py` (RTL vs `tools/golden.py`, every
> observable compared each cycle) and the pin-level ones from
> `verif/top/test_uart_parity.py`; each section names its witness. The
> BIT_PERIOD floors, the zero-idle boundary and one row of the 60 MHz baud
> table did not reproduce when a cycle-exact test was finally written for both
> programs; they now carry the measured values, and the one construction whose
> numbers cannot be reproduced (the retired verify+branch transmitter) is
> labelled *argued* instead.

## 1. The framings

"Proven" means a test in `verif/` drives or decodes the variant on a pin and
asserts on the bits, not on a register value. "Assemblable" means the program
assembles and the mechanism is understood, but nothing asserts the wire — do
not count those as verified.

| Variant | Wire bits | Program(s) | Test that proves it | State |
|---|---|---|---|---|
| **8N1** TX | start + 8 data LSB + 1 stop = 10 | `programs/uart_tx.asm`, `programs/uart_tx_rdy.asm` | `verif/engine/test_engine.py::test_uart_tx_matches_golden` (RTL vs golden, cycle-compared), `verif/top/test_top.py::test_uart_tx_from_engine_fifo`, and as the timing reference in `verif/top/test_uart_parity.py::test_tx_parity_bit_and_bit_grid` | proven |
| **8N1** RX | 10 | `programs/uart_rx.asm` | `verif/engine/test_engine.py::test_uart_rx_matches_golden`, `verif/top/test_top.py::test_bridge_uart_rx_to_host` | proven |
| **8N2 / A82** TX | start + 8 data + **2** stop = 11 | `programs/madeup_async8n2_tx.asm` | `verif/engine/test_madeup.py::test_madeup_async8n2_tx_cosim`; chip level in `verif/top/test_translate.py::test_translate_async_to_async` | proven |
| **8N2 / A82** RX | 11 | `programs/madeup_async8n2_rx.asm` | `verif/engine/test_madeup.py::test_madeup_async8n2_rx_cosim` (both stop bits checked) | proven |
| **8E1** TX (even parity) | start + 8 data + parity + stop = 11 | `programs/uart_parity_tx.asm` with `CRC_CTRL[6]=0` | `verif/top/test_uart_parity.py::test_tx_parity_bit_and_bit_grid` (pins), `verif/engine/test_parity_cosim.py::test_parity_tx_grid_at_the_shipped_bit_period` (cycle-exact vs golden, exact edge offsets) | proven |
| **8O1** TX (odd parity) | 11 | same program, `CRC_CTRL[6]=1` | same two tests (every byte is checked in both modes) | proven |
| **8E1** RX | 11 | `programs/uart_parity_rx.asm` with `CRC_RESID=0` | `verif/top/test_uart_parity.py::test_rx_accepts_valid_parity_and_drops_corrupt_frames`, `…::test_parity_rx_at_shipped_bp_both_modes`, `verif/engine/test_parity_cosim.py::test_parity_rx_cosim` | proven |
| **8O1** RX | 11 | same program, `CRC_RESID=1` | `…::test_rx_accepts_valid_parity_and_drops_corrupt_frames`, `…::test_parity_rx_at_shipped_bp_both_modes`, `test_parity_rx_cosim` | proven |
| **9N1** TX | start + 9 data LSB + stop = 11 | `programs/uart_9n1.asm`, two FIFO words per character (data byte + carrier whose bit 0 is the ninth bit) | `verif/top/test_uart_parity.py::test_9n1_ninth_bit_is_data` (every slot asserted, plus a byte where 9N1 and 8E1 must differ on the wire) | proven, see §6 |
| **9N1** RX | 11 | — | — | **not implemented**, see §6 |
| 8E2 / 8O2 | 12 | — | — | not written; would be `uart_parity_*` with a second stop delay on the TX side and one more `DATA_IN` check on the RX side |

Two facts belong to the decoders, not to a program, and are pinned by
`tools/linecode_selftest.py`: an 8N1 decoder *accepts* an 8N2 frame (the first
stop bit is all it samples) and an 8N2 decoder *rejects* an 8N1 frame. The
8N2 receiver checks the second stop bit precisely so that a truncated frame
cannot pass as a valid one.

## 2. Parity is a width-1 CRC (the mechanism, measured)

`x + 1` is the parity polynomial: an LFSR of width 1 whose only feedback tap
is the input bit computes `crc' = crc XOR data_bit` (in `tools/golden.py`,
`_crc_step` with `crc_w=1`, `crc_mask=1`, `crc_poly=1`). Feeding it one bit
per transmitted or received data bit leaves

```
crc = XOR(data bits) XOR init        (bit 0 of the register, CRC_CTRL[6] picks init)
```

So parity needs no loop, no table and no new instruction. What it needs from
the CRC is exactly what the CRC has: on transmit, the register bit itself
(`CRC_OP 1` appends it to the frame); on receive, a comparison of the
accumulated register against a programmed residue (`CRC_OP 2`). Both halves
are one instruction.

One RTL detail is load-bearing here and was the last bug this pair of
programs found. The LFSR is `{c[14:0], 1'b0} ^ poly` and must be masked to its
declared width at *every* write — the feed and the `CRC_OP 1` append advance
— because the append drives `crc[crc_w-1]`, the top bit of the declared width.
At width 16 the mask is free (the shift already drops bit 15), which is why
nothing noticed until parity existed: unmasked, a width-1 register still
reads the right bit 0 for `poly = 0x0001` (so the wire looked perfect) while
holding state above its own top bit. `verif/engine/test_parity_cosim.py`
compares the *raw* `crc` against the model every cycle and fails at the
instruction that skips the mask, so the invariant is now enforced.

| Register | TX value | RX value |
|---|---|---|
| `CRC_POLY` (+0x5) | `0x0001` | `0x0001` |
| `CRC_CTRL` (+0x6) | `0x0081` (8E1) / `0x00C1` (8O1): width 1, feed on, init 0 / all-ones | `0x0081`: width 1, feed on, **init 0** |
| `CRC_RESID` (+0x8) | unused: this program never verifies, so the register is not read | `0x0000` (8E1) / `0x0001` (8O1) |

**The parity mode has exactly one selector, `CRC_CTRL[6]`** (the init value).
`CRC_RESID` is not a second one: the transmitter contains no `CRC_OP 2`, so a
host that writes a residue there changes nothing, and
`verif/engine/test_parity_cosim.py::test_the_residue_is_not_a_mode_selector`
asserts that (a residue of 1 with `CRC_CTRL[6]=0` still sends an 8E1 frame).
The pair *would* matter in the verify+branch alternative of §2.2, where setting
init and residue together inverts the decision it feeds — which is one more
reason the shipped construction does not use a residue at all.

### 2.1 Transmit: append the register bit, then hold the slot

The LFSR's top bit *is* the parity bit (at width 1 the top bit is the only
bit), and `CRC_OP 1` clocks it out through the same codec as the payload:

```
POP_TX                         ; byte -> OSR
CRC_OP ., 0                    ; reset: crc := init (CRC_CTRL[6]) = 0 or 1
NOP_DLY ., 2, TIMER_EXPIRED, [DATA=LOW, REBASE]   ; start bit
SHIFT_OUT ., 8                 ; data bits, fed to the LFSR as they leave
CRC_OP ., 1                    ; append: crc's top bit onto DATA at the issue
NOP_DLY ., 2, TIMER_EXPIRED    ; no side-set = hold: the parity slot is a bit
NOP_DLY IDLE, 2, TIMER_EXPIRED, [DATA=HIGH]       ; stop bit, back to IDLE
```

Eight words for the whole transmitter. With init 0 the register holds
`XOR(data)` and the appended bit is the even parity bit; with init all-ones
it holds `XOR(data) XOR 1`, the odd parity bit. So one program serves both
modes and the mode is a configuration register (`CRC_CTRL[6]`), not a program
variant. `CRC_RESID` is not read by this program at all.

The third line is load-bearing and is the part that is easy to get wrong. At
width 1 the append *completes in its own issue cycle* (`bit_cnt = width - 1 =
0`), so it drives one bit and then stops; the level stays on the pin only
until something else writes it, which is the next instruction's side-set,
three pipeline cycles later. A wait with **no** side-set action (`SIDE_SET`
says "hold") writes nothing, so the appended level survives for the rest of
the slot. That is what makes the parity bit a bit period wide instead of an
instruction slot.

Measured against `tools/golden.py` and confirmed on the pads by
`verif/engine/test_parity_cosim.py` (RTL vs golden, every observable
compared each cycle, the level changes asserted at their exact cycle — no
tolerance) and by `verif/top/test_uart_parity.py` at the chip top. Byte
`0xAA` at BIT_PERIOD=521, start edge at 0: the parity bit rises at
**4693 = 9·521 + 4** and the stop bit at **5218 = 10·521 + 8**. The slot
between them is 525 cycles against a nominal 521, and the level a
centre-sampling receiver reads at 10.5·521 is the stop bit it expects — the
four- and eight-cycle offsets are nowhere near a decision boundary.

The same byte at BIT_PERIOD=64 gives **580 = 9·64 + 4** and **648 = 10·64 +
8**: the offsets are instruction cycles, not fractions of a bit, so they stay
put when the bit period shrinks. That is asserted at both bit periods, which
is what makes the statement a measurement rather than an inference.

### 2.2 The measured failure modes, and the alternative that works

**Append without the hold.** Drop the `NOP_DLY` and the parity bit becomes an
**instruction slot** wide. Measured (RTL, BIT_PERIOD=64, byte `0xAA`, which
is the interesting case because its parity bit is a level *change*): the
append drives the parity level at **580 = 9·64 + 4** and the next
instruction's side-set — the stop bit — undoes it at **583 = 9·64 + 7**. So
the parity level lasts **three cycles**, and there is no level change within
2 cycles of `10·64 = 640` at all.

What that does to a peer is not a shorter frame; the frame stays **11 slots**:

* the stop level starts seven cycles into the parity slot, so a receiver that
  samples slot centres reads slot 9 as the *stop* level (1) and slot 10 as
  the stop level (1) — every byte's parity bit is read as `1`, whatever was
  sent. Half of all bytes (odd parity in 8E1, even in 8O1) are silently
  accepted with the wrong parity bit, half are silently dropped;
* for a byte whose parity bit already equals the level on the line (`d7`),
  the broken construction is **bit-identical on the wire** to the shipped
  one. `0x01` and `0xFE` are such bytes: measured, the two forms produce the
  same slots and the same transitions.

That last point is a trap for a test, so the negatives are checked twice: the
grid assertions in `verif/engine/test_parity_cosim.py` cover a byte from each
class (parity 0 with `d7` 1, parity 0 with `d7` 0, parity 1 with `d7` 0 —
`0xAA`, `0x55`, `0x01`), and `…::test_append_needs_the_hold` asserts the
3-cycle pulse, the missing edge at `10·BP` and the parity slot reading `1`,
while asserting that `0x01`/`0xFE` cannot tell the two constructions apart.

**Verify plus a branch instead of the append** is the other way to get the
bit out, and it works (`CRC_OP 2` sets `CRC_OK := (crc == CRC_RESID)` and the
program drives slot 9 from the branch). It costs more than the append does,
for two reasons — the first measured, the second *argued*:

* (measured in `tools/golden.py` and in the RTL) `CRC_OP 2` sets
  `sticky_crcerr` whenever the compare fails, which for a transmitter means
  **half of all bytes** (the verify is asking "is the parity bit zero", not
  "is the frame good"). Nothing at the chip top exposes that flag, so it is
  invisible to a host — but an engine-level co-simulation compares it. The
  shipped construction has no verify at all, and
  `…::test_parity_tx_grid_at_the_shipped_bit_period` asserts `sticky_crcerr`
  is still clear after three whole frames.
* (*argued, not verified*) the branch chain needs four instructions between
  the last data bit and the parity slot where the append needs one, which
  would put the stop edge 11 cycles late instead of 8. Nothing in this tree
  assembles that variant, so the number is reasoning about instruction slots,
  not a measurement; the same holds for its floor (see §4.2).

Its floor is higher too: see §4.2 (`BP ≥ 22` argued versus `BP ≥ 16`
measured).

### 2.3 Receive: nine samples, then read the parity bit as a *level*

```
WAIT_COND ., 0, DATA_FALL      ; start edge, rebases the timestamp
NOP_DLY ., 1, TIMER_EXPIRED    ; half a bit -> mid start
NOP_DLY RXIDLE, 0, DATA_IN_1   ; still high? false start
CRC_OP ., 0                    ; crc := 0
SHIFT_IN ., 9                  ; samples at 0.5T, 1.5T ... 8.5T
```

The first sample is the start bit and the 8-bit funnel keeps only the last
eight samples it sees (`isr` is written at bit 7 and shifted down in LSB
mode), so `isr[7:0]` is the data byte and the *start bit*, not data0, is what
falls out. The CRC consumed all nine samples, and the start bit is 0, so the
register still reads `XOR(data)`.

A ninth sample of the parity bit would satisfy the CRC but would displace a
data bit out of the funnel before `PUSH_RX` could push a byte that has not been
validated yet — there is no way to hold the ISR. The parity bit is therefore
read as a *level* at its centre, by branching on `DATA_IN_0`/`DATA_IN_1`,
which does not touch the ISR:

```
CRC_OP ., 2                    ; CRC_OK := (XOR(data) == CRC_RESID)
NOP_DLY PZERO, 0, CRC_OK       ; residue matches -> parity bit must be 0
NOP_DLY PERR, 0, DATA_IN_0     ; residue differs  -> parity bit must be 1
NOP_DLY STOP, 0, ALWAYS
PZERO:  NOP_DLY PERR, 0, DATA_IN_1   ; residue matches but the bit is 1
STOP:   NOP_DLY ., 2, TIMER_EXPIRED  ; one bit -> the stop bit's centre
        NOP_DLY FRERR, 0, DATA_IN_0  ; stop must be high
        PUSH_RX .                    ; validated: isr[7:0] -> RX FIFO
```

The acceptance rule, for both modes and this one program:

| `CRC_RESID` | `CRC_OK` | accepted parity bit | framing |
|---|---|---|---|
| 0 | 1 (`XOR(data)==0`) | 0 | 8E1 |
| 0 | 0 (`XOR(data)==1`) | 1 | 8E1 |
| 1 | 1 (`XOR(data)==1`) | 0 | 8O1 |
| 1 | 0 (`XOR(data)==0`) | 1 | 8O1 |

A parity error and a framing error take different branches (`PERR`, `FRERR`)
but the same action: release the pins and resync from the next start edge. No
byte is pushed, so the host sees the *absence* of a byte rather than an error
code — see §5.

## 3. The observable contract

Per-engine registers behave as `docs/ISA.md` documents them. The engine
registers used here: `+0x3` BIT_PERIOD, `+0x5` CRC_POLY, `+0x6` CRC_CTRL,
`+0x8` CRC_RESID. `CRC_CTRL[5:0]` is written as an explicit `1`; the RTL maps
a written 0 to 1 and clamps anything above 16 to 16 (`src/pe_engine.v`,
`CFG_CRC_CTRL`), which is what `tools/golden.py` implements — note that
`docs/PRIMITIVES.md` says "0 → 16" and is stale on that point.

### 3.1 Frame on the wire

Bit *k* of a frame occupies `[start + k*T, start + (k+1)*T)` where `T` is
BIT_PERIOD in clock cycles and `start` is the falling edge of the start bit.
An 8E1/8O1 frame is 11 bit times (8N1 is 10); the *bit period is identical*,
so a parity variant costs one extra bit of time per byte and no accuracy.

### 3.2 What the peer sees

Idle high. Start low, eight data bits LSB first, then the parity bit (`1` when
the number of ones in the data byte is odd, even parity; the complement for
odd parity), then stop high. Level changes are coincident with the frame grid;
nothing is driven during receive (the receiver's `DATA` slot is mapped to 31,
"no pin", so `SET_PINS ... 0x00` cannot fight the sender).

### 3.3 Measured timing, and why the tail is a few cycles late

From `verif/engine/test_parity_cosim.py` and
`verif/top/test_uart_parity.py` (RTL, BIT_PERIOD=521, byte 0x55, start edge
at 0; values are cycle offsets of the observed level changes). The engine
suite asserts these offsets **exactly**; the chip-level suite allows 4 cycles
on the data grid and 14 on the tail, so the two are an exact statement and a
cross-check on a different bench:

| Run | Observed level changes |
|---|---|
| stock 8N1 (`uart_tx`) | 522, 1043, 1564, 2085, 2606, 3127, 3648, 4169, **4693** (stop) |
| 8E1 (`uart_parity_tx`) | 522, 1043, 1564, 2085, 2606, 3127, 3648, 4169, **5218** (stop) |

Every data-bit edge is one cycle late, in *both* programs — that is the
`SHIFT_OUT` pipeline slot, not the parity mechanism. The parity slot's edge is
four cycles late (+4 instead of +1: the `CRC_OP` issues, drives, and the hold
delay is fetched) and the stop edge eight, so the 8E1 stop edge is at
5218 = 10·521 + 8 where a bit-exact frame would put it at 5210, i.e. 8 cycles
of a 521-cycle bit, 1.5%. Because the offset is a constant in instruction
cycles it does not grow when BIT_PERIOD shrinks: at BP=64 the parity edge is
still `9·64 + 4 = 580` and the stop edge still `10·64 + 8 = 648`, which is
12% of a bit instead of 1.5%. Both bit periods are measured
(`…::test_parity_tx_grid_at_the_shipped_bit_period` at 521 and
`…::test_parity_tx_grid_all_bytes_both_modes` at 64), so "constant in cycles"
is asserted, not assumed. A peer sampling slot centres (±50%) cannot see
either.

The comparison against the 8N1 program is the other half of the assertion:
the 8E1 data edges are the *same edges* within 2 cycles, and the stop edge is
one bit period later (`4693 + 521 = 5214` versus the measured 5218, 4 cycles
of slack), so "one extra bit of time per byte, same bit rate" is measured on
two pads at once rather than assumed.

### 3.4 Rejection, as observed from the host

`RX_STATUS` (`base+0xC`) is `{head[7:0] at 15:8, 2'd0, count[5:1], full at 0}`
— the count is shifted one place, unlike the host FIFO status. A rejected
frame leaves the count unchanged. The tests assert exactly that, and then send
a valid frame immediately afterwards to prove the program resynchronised
rather than wedged. The five rejection vectors, all inside
`test_rx_accepts_valid_parity_and_drops_corrupt_frames`:

* valid frame → count +1, `RX_DATA` returns the byte that was driven;
* parity bit flipped, stop bit fine → count unchanged (only the parity rule
  can catch this one);
* stop bit low, parity fine → count unchanged;
* every byte framed with the **other** convention (`CRC_RESID` opposite) →
  count unchanged for all eight test bytes. A receiver that hard-coded one
  convention and ignored the mode register would pass every other check and
  fail only this one;
* **8N1** frame (no parity slot at all) → rejected *when the data byte's
  even parity bit is 0*, because the slot the receiver samples as parity holds
  the stop bit (1) while the data says 0. This is **not** a general 8N1
  detector, and the suite asserts both sides of that: a byte with even parity
  0 (`0x5A`) is dropped, and a byte with even parity 1 (`0x01`) is *accepted*
  as a legal 8E1 frame — the stop bit sits exactly where the parity bit was
  expected and it happens to be right. Nothing in a UART can tell those
  apart; what tells them apart is the byte.

## 4. BIT_PERIOD and the baud rate

`baud = clock / BIT_PERIOD` exactly; BIT_PERIOD is an integer clock count, so
the error is quantization and the same absolute error every bit — which means
the sampling point drifts `(N-0.5)·e` bit times away by the last sampled bit
of an N-bit frame. The arithmetic tolerance of a receiver that samples the
centre of every bit is therefore the dimensionless fraction `±0.5/(N-0.5)`:
**±5.26% for 10 bits (8N1)**, **±4.76% for 11 bits (8E1/8O1)**. That is the
ideal-centre formula, not a measurement: the measured windows are §4.3, they
bracket the formula in the fast direction and are a few cycles wider in the
slow direction because the sampling grid sits a few instruction cycles late.
The formula also assumes the error accumulates on every bit; a **non-accumulating**
displaced edge is tolerated far better than it, also measured in §4.3. A frame
with *zero* idle before the next start edge needs more than any of these; see
§5.

`python3 tools/baud_table.py [--clock 60e6]` prints this table; it imports
nothing from the RTL or the simulator. Integer BIT_PERIOD rounds ties down
(`floor(x + 0.5)`, not Python's banker's rounding — the two differ at 60 MHz /
38400 = 1562.5, where 1563 is printed above).

### 4.1 60 MHz (demo board)

| baud | BP | actual | error | 8N1 | 8E1 |
|---|---|---|---|---|---|
| 300 | 200000 | 300.0 | +0.000% | n/a | n/a — BP exceeds the 16-bit register |
| 1200 | 50000 | 1200.0 | +0.000% | ok | ok |
| 2400 | 25000 | 2400.0 | +0.000% | ok | ok |
| 4800 | 12500 | 4800.0 | +0.000% | ok | ok |
| 9600 | 6250 | 9600.0 | +0.000% | ok | ok |
| 19200 | 3125 | 19200.0 | +0.000% | ok | ok |
| 38400 | 1563 | 38387.7 | -0.032% | ok | ok |
| 57600 | 1042 | 57581.6 | -0.032% | ok | ok |
| **115200** | **521** | **115163.1** | **-0.032%** | ok | ok |
| 230400 | 260 | 230769.2 | +0.160% | ok | ok |
| 460800 | 130 | 461538.5 | +0.160% | ok | ok |
| 921600 | 65 | 923076.9 | +0.160% | ok | ok |

### 4.2 The two ends of the range, per clock

| Clock | BP for 115200 | error | slowest baud (BP=65535) | fastest with the shipped microcode (BP=47) |
|---|---|---|---|---|
| 60 MHz | 521 | -0.032% | 915.5 | 1.28 Mbaud |
| 50 MHz | 434 | +0.006% | 763.0 | 1.06 Mbaud |
| 40 MHz | 347 | +0.064% | 610.4 | 851 kbaud |

Three consequences worth stating plainly:

* **300 baud does not fit.** It needs BP=200000 at 60 MHz, and BIT_PERIOD is
  16 bits (max 65535), so the slowest rate this chip can generate at 60 MHz
  is 915.5 baud. At 50 MHz it is 763.0, at 40 MHz 610.4. (The bit period is
  also bounded below: BP=65535 is 1.09 ms, ~0.9 kbaud.)
* **The floor is microcode, not silicon.** The engine's own floor is BP=4
  (the assembler's admission rule: a timed delay is `(IMM*BP)>>1` and must be
  at least 2). The shipped parity programs do not survive there. Measured with
  the RTL and `tools/golden.py` agreeing every cycle, frame by frame, slot
  centre by slot centre:

  | Program | floor | breaks at | why that one |
  |---|---|---|---|
  | `uart_parity_tx.asm` (append + hold), a peer reads every byte | **BP ≥ 16** | 15: 4 of the 8 test bytes misread | the stop edge's 8-cycle offset is past the slot-10 centre (`10·15 + 7 = 157 < 158`), so that sample lands on the parity level instead |
  | `uart_parity_rx.asm`, a *valid* frame arrives | **BP ≥ 39** | 38: parity-0 bytes are dropped, parity-1 bytes still arrive | whether a byte survives then depends on its parity bit rather than on the bit grid — the reason is argued, the level dependence is measured |
  | `uart_parity_rx.asm`, a *bad* frame is rejected (this is the binding one) | **BP ≥ 47** | 46: a low stop bit is pushed | the stop-bit check lands past the bit, reads the idle level, and accepts |
  | `uart_rx.asm` (stock 8N1) | BP ≥ 23 (a valid byte from 17) | 22: a low stop bit is pushed | same shape, one check instead of two |
  | the verify+branch transmitter (§2.2) | BP ≥ 22 | 20 | **argued, not verified**: no such program exists in this tree |

  Every row but the last is asserted from both sides by
  `verif/engine/test_parity_cosim.py` (`…::test_parity_tx_bit_period_floor`
  and `…::test_parity_rx_bit_period_floors`): the frame works at the floor and
  breaks one cycle below it, so neither number is a one-sided guess. The
  receiver binds: 1.28 Mbaud at 60 MHz, and `tools/baud_table.py` reports 47
  as `BP_MIN_UART_PARITY` (with `BP_MIN_RX_OK = 39` and the stock 8N1
  receiver's `BP_MIN_RX_8N1 = 23` alongside).
* **A 16-bit BP is a wide range.** 915.5 baud to 1.28 Mbaud at 60 MHz covers
  every rate in the table except 300.

### 4.3 Skew, jitter and the tail, measured on the pads

The arithmetic above assumes an ideal peer and an error that accumulates on
every bit. Nothing in the tree displaced a boundary by a fraction of a bit
until `verif/top/test_uart_parity.py` learned an exact `(level, cycles)`
waveform driver (`drive_segments`); the tests below use it to drive the two
cases the formula cannot express, plus the asymmetric tail. Every number is
measured at the chip top (Icarus and Verilator agree), at the 60 MHz sim clock,
with the bit period in cycles; percentages are of one BIT_PERIOD. Both sides of
every breakpoint are asserted, so the adjacent value is the failing one.

**Accumulating skew** — every bit is `BP + d` cycles (the classic baud error):

| BIT_PERIOD | mode | intact `d` | percent | first reject |
|---|---|---|---|---|
| 521 | 8E1 | -24..+28 cycles | -4.61%..+5.37% | -25 and +29 |
| 521 | 8O1 | -27..+31 | -5.18%..+5.95% | -28 and +32 |
| 64 | 8E1 | -1..+5 | -1.56%..+7.81% | -2 and +6 |
| 64 | 8O1 | -2..+5 | -3.13%..+7.81% | -3 and +6 |
| 47 | 8E1 | 0..+4 | 0%..+8.51% | -1 and +5 |
| 47 | 8O1 | -1..+4 | -2.13%..+8.51% | -2 and +5 |

(`…::test_skew_tolerance_curve`. The window is asymmetric because a slow peer
keeps the samples longer inside their bits while the constant
instruction-cycle lateness of the receiver's sampling grid eats the fast
side; at the BP=47 reject floor (§4.2) there is no fast side at all.)

**Non-accumulating per-boundary jitter** — bit `k` starts at
`k*BP + (+j for odd k, -j for even k)`; each edge is off by `j` cycles, no
error accumulates:

| BIT_PERIOD | mode | intact `j` | percent | first reject |
|---|---|---|---|---|
| 521 | 8E1 | ±241 cycles | ±46.2% | ±242 |
| 521 | 8O1 | ±250 | ±48.0% | ±251 |
| 64 | 8E1 | ±12 | ±18.8% | ±13 |
| 64 | 8O1 | ±21 | ±32.8% | ±22 |

(`…::test_per_boundary_jitter_is_not_cumulative`.) A displaced *edge* is not
what breaks a UART frame — the samples for the two bits either side stay
inside their bits — so this budget is about **eight times** the uniform-skew
budget at BP=521 and still two to four times the slow-side skew budget at
BP=64, where the sample latency and the truncated half-bit delay are a much
larger fraction of a bit. The 8O1/8E1 difference comes from the parity
decision reaching the stop-bit sample through a different branch pattern; the
early direction closes first, which is why the test drives both signs.

**An early start edge** — the previous stop bit shortened by `g` cycles:

| BIT_PERIOD | mode | intact `g` | first reject |
|---|---|---|---|
| 521 | 8E1 | -228 cycles (43.8% early), or 1042 cycles late | -229 |
| 64 | 8E1 | +1 or +64 cycles late | 0 (the nominal boundary) |

(`…::test_start_edge_may_arrive_early`.) At BP=521 the limit is the first
frame's stop sample at 10.5 bit times: an earlier start edge is still outside
that sample, and 228 cycles is 43.8% of a bit. At BP=64 the binding limit is
not the tail but the `WAIT_COND` re-arm of §5: the receiver is still finishing
the previous frame when the nominal start edge arrives, so the edge must be
one cycle late, not the four the first draft guessed. Scaling the BP=521
number by BP would predict ~28 cycles at BP=64; the measured +1 is why this
is quoted as a measurement and not an inference.

## 5. What a parity error is *not* observed as

The receiver drops the byte; it does not set a flag. `STUFF_ERR` and
`CRC_OK` are CRC/stuffer state, and `PUSH_RX` only reports overflow, so there
is no "parity error" bit for the host to poll and no way to count errors
except by observing that an expected byte never appeared. A program that
wanted to expose one would need an output pin (`AUX` at a spare vpin, the
`uart_tx_rdy` pattern) or a second engine — neither is done here, and none of
it is claimed.

Also out of scope, and therefore unverified: error *injection* on the wire
beyond flipping the parity or stop bit (a stretched bit, a glitched start
edge); 8E2; multi-drop/address-bit 9-bit modes; and a frame whose start edge
arrives with **zero idle** from the previous one. That last one is a real
limit and is measured: the receiver arms its `WAIT_COND` only a few cycles
after the stop bit's centre, and a falling edge that arrives on or just after
the arming cycle is not seen (the condition is evaluated from `WAIT_COND`, not
on the cycle the instruction is entered). Two 8E1 frames with zero idle between
them both arrive from **BP=65**; at BP=64 and below the second is silently
dropped (`verif/engine/test_parity_cosim.py::test_back_to_back_frames_need_idle`
sweeps 62–70 and asserts both sides of 65).
One stop bit of idle (or any clock skew between peers, which a real link
always has) moves the edge out of that window; the top-level suite asserts the
no-idle case at the shipped BP=521
(`…::test_parity_rx_at_shipped_bp_both_modes`, two 8E1 frames concatenated with
no idle) and drives three stop-bit times of idle between frames everywhere
else.

**A break condition is not handled**, and that is worth saying plainly because
it is the failure a real peer hits first. Both parity receivers resynchronise
on `WAIT_COND …, 0, DATA_FALL` only: a line held low (break, a peer that has
stopped driving, a short) is never reported, and the frame that follows it is
decoded from the middle of its own bits rather than from its start edge.
`programs/uart_parity_rx.asm` has the same shape as the stock
`programs/uart_rx.asm` here, no program counts break time or reports it, and
the FIFO cannot distinguish a break from silence.
This is now driven rather than described — see §5.1.

### 5.1 A held-low line, measured

A low line can be driven exactly, so the test does not describe a break — it
builds three waveforms and asserts what each produces
(`verif/top/test_uart_parity.py::test_low_line_is_attended_only_from_a_falling_edge`).
The first one is the construction an earlier version of this section got
wrong, so it is worth stating exactly:

1. **A low with no falling edge in front of it.** The receiver synchronises on
   `DATA_FALL`, which `src/pe_sync.v` forms as `~q1 & q2` — the pin must have
   been sampled *high* in the two clocks before it is sampled low. The only
   way to present such a low is to make the first level the synchroniser
   samples a low one: the DUT is reset with the receive pin low and every host
   transaction from the reset edge through the program load and the engine
   start passes `ext_in=0`, so the pin is never high for a cycle in that
   window. Held low for 10, 12, 30 and 60 bit times, in both parity modes, at
   BP=521 and BP=64 (14 constructions), the host receives exactly the one
   `0x5A` of the frame that follows one bit period of idle — nothing
   fabricated out of the low, and the receiver was still in its wait.
   **Falsification control:** give the same low the 2-bit idle lead that the
   table below uses and the 10-bit case pushes `[0x00, 0x5A]`, because the low
   now *has* an edge in front of it. The two halves differ only in that lead.
2. **A low that does have a leading edge** (2 bit periods of idle high, the
   only reason this table's rows are written with `segs` starting at high).
   The receiver attends the low's own fall, builds a frame out of the low's
   level, and the stop sample decides the outcome: 8 bit times of low
   (parity sample) → the fabricated frame is dropped and `0x5A` after a gap
   is lost with it, `[]`; 10 bit times (the 9.5..10.5 window) → a legal
   `0x00` is **pushed** to the host, then normal frames; 12, 30, 60 → the
   low outlasts 10.5 bit times, the fabricated frame is dropped at its stop
   check and the frames after it are received. At BP=64 the extra rows hug
   the boundary the same way.
3. **A real 8E1/8O1 frame straight after the low.** Every framed byte
   contains its own rising and falling edges, so the first internal fall after
   the low legitimately starts a frame. The receiver then samples from the
   middle of the frame and delivers **`0xCB` (8E1) / `0xEB` (8O1)** instead
   of the frame's `0x5A`, at BP=521 and BP=64 alike. That is the honest
   answer: a break is *decoded as data*, never detected, and the host gets
   either nothing or a byte from the middle of the next frame.

   The tail after that frame is load-bearing, not padding: the fabricated
   frame's stop sample lands after the `0x5A` frame has ended. Measured at
   BP=521 8E1 with 30 bit times of low — 1 bit of tail → `[]`, 2–5 bits →
   `0xCB`; the loop drives 4 for margin. Cut the tail to 1 and the expected
   byte becomes `[]`.

What this does and does not discriminate: a receiver whose start condition
were the low *level* rather than the edge would differ only in construction 1
— armed with the line already low it starts a fabricated frame immediately,
and at 10 bit times pushes its `0x00`, so `0x5A` would be preceded by
`0x00`. Fabricating a `0x00` out of a low is *not* the discrimination: this
edge-triggered receiver does it too, as soon as a high precedes the low
(construction 2); only the stop sample decides drop or push. The level
receiver is a model of a hypothetical design and is written as such.

An earlier version of this section tabulated "`brk` bit times, then `gap` bit
times of idle, then frames" and reported `[]` or `0x00` per row. Those rows were
removed for a separate reason: the outcome depended on where the bench happened
to sample the host transaction relative to the frame (a ~2 kcycle sweep of the
sample phase produced `[]` and `0xCB` from the *same* waveform), so they
asserted a bench artefact rather than the receiver. The three constructions
above are the ones the receiver's own behaviour pins down.

No program-level fix is implemented, because none fits: re-arming needs an
*edge*, and a timeout on the wait can only halt the engine, push a fabricated
byte into the data path, or pulse a pin this receiver deliberately does not
drive. The last two change the host contract.

## 6. 9N1: transmit works, receive does not

9 data bits is a genuinely different framing (start + 9 + stop = 11 bit
times, with the ninth data bit carrying address/data or a second parity). The
two halves of this chip do not have the same answer.

* **Transmit is implemented and proven.** `programs/uart_9n1.asm` sends 9N1
  by spending **two FIFO words per character**: the first `POP_TX` loads the
  byte into the OSR and `SHIFT_OUT ., 8` clocks it out, the second loads a
  *carrier* byte whose bit 0 is the ninth data bit, and `BR_BIT …, 0x40`
  ("OSR bit 0, expect 1") picks one of two `NOP_DLY` targets that drive that
  level for one bit period. `verif/top/test_uart_parity.py::
  test_9n1_ninth_bit_is_data` drives eight character/carrier pairs at the
  shipped BIT_PERIOD, asserts all 11 slots of each frame, and then asserts
  that 9N1 and 8E1 disagree on slot 9 for `0x55` — so the two framings are
  distinguishable on a pin, not just in the program. The price is in the
  program header: one FIFO word per bit of payload, and both words must be
  queued before the frame starts (a late carrier stalls in `POP_TX` holding
  the last data bit, which a peer sees as a dropped frame).
* **Receive is not implemented, and is not assemblable into something
  correct.** The LSB funnel is eight bits wide (every sample is written at
  `isr[7]` and shifted down), so the ninth data bit pushes data0 out of the
  byte lane and `PUSH_RX` delivers the wrong byte. In MSB mode the funnel is
  a 32-bit shift, so a 9-bit receive does keep all nine bits in `isr[8:0]`
  and `PUSH_RX`'s lane select (`IMM[1:0]`, lane 1 = `isr[15:8]`) could carry
  them out — but the bits come out reversed (the funnel is MSB-first, a
  UART character is LSB-first) and there is no instruction that reverses a
  byte, so even a receive-only 9N1 program would hand the host a scrambled
  character. No 9N1 receiver exists, nothing tests one, and none is claimed.

If 9-bit *receive* is wanted, the cheap route is a new instruction or a wider
funnel, which is an RTL change (and a re-harden), not firmware.

The transmit path costs one extra FIFO word and one extra bit of time per
character, which is the honest reason to use 8E1 instead unless the peer
needs the ninth bit.
