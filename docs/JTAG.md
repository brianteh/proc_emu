# JTAG (IEEE 1149.1) test-access-port *target* — the two instructions it really has

One program, one state machine: `programs/jtag_tap.asm` (engine 0, **60 of the
64 program words**) makes this chip a JTAG **TAP target**. The 16-state TAP
graph is the program's dispatch graph — every state is a label, every
transition is a `NOP_DLY` branch taken on a TCK rising edge, and there is no
state variable at all: the state *is* the program counter. Nothing can
desynchronise from a register written in the wrong cycle, because no such
register exists.

| Piece | File |
|---|---|
| TAP program | `programs/jtag_tap.asm` |
| Independent host BFM + wire assertions | `verif/top/test_jtag.py` |
| Pin map | TDO `vpin 5` (`uio[0]`), TCK `vpin 0` (`ui_in[3]`), TMS `vpin 1` (`ui_in[4]`), TDI `vpin 2` (`ui_in[5]`); CLK/AUX unmapped |

**This TAP implements exactly two instructions: BYPASS (IR=0xF) and IDCODE
(IR=0x1).** Everything else — SAMPLE/PRELOAD, EXTEST, and every reserved or
undefined opcode — is treated as BYPASS, which is exactly what 1149.1
prescribes for an instruction a device does not implement. That is a narrow,
legitimate TAP, not a partial emulation of a full one: BYPASS is the only
universally mandatory 1149.1 instruction (SAMPLE/PRELOAD is required only of
a device that has a boundary-scan register, and this one has none; IDCODE is
optional and implemented here because it costs four FIFO bytes), so
BYPASS+IDCODE is a complete instruction set for this device. Do not read the
decode table below as "the rest is coming later".

The state machine follows the standard's figure and every instruction exit
shifts its last bit on the clock that carries TMS=1. The one **deviation**
from the standard on the wire is re-entry: this TAP returns to Shift-DR /
Shift-IR through the dispatch, so a register re-entered from Exit2 restarts
at its capture value instead of resuming where it stopped (see "not
implemented" below). Everything else here is asserted, not assumed — the
`test_jtag.py` rows name the mutation each one kills.

## The instruction register: 4 bits, exact-match decode

* **Width** — 4 bits, shifted LSB-first into `isr[7:4]`. In LSB-first mode
  `rx_funnel` puts the newest bit at `isr[7]` and shifts the rest down, so
  `isr[4+i]` is IR bit *i* and `isr[7:4]` is always "the last four bits
  shifted in", for any number of clocks. TDI bit *i* therefore lands in
  `isr[4+i]`: `isr[7]`=IR3, `isr[6]`=IR2, `isr[5]`=IR1, `isr[4]`=IR0.
* **Capture-IR** emits `0b0001` LSB-first (a 1 then zeros): 1149.1's "01"
  status bits at the bottom of the register, the same value on every capture.
  A host that shifts more than four clocks sees `0` for every bit past bit 3
  where a cyclic IR would repeat TDI(bit−4). That is the one deviation in the
  shift path, and `test_jtag.py` asserts the `0b0001` capture on every IR load.
* **Decode** — an **exact match on `isr[7:4] == 0b0001`**, four `BR_BIT`
  instructions at Capture-DR (`src/pe_engine.v`'s `OP_BR_BIT`): three of them
  send any IR with IR3/IR2/IR1 set to the BYPASS entry, the fourth sends
  IR0=0 to the same place, and only `0001` falls through into the IDCODE
  register.

| IR (4 bits) | Selected DR | Notes |
|---|---|---|
| `0x1` | IDCODE (32 bits) | the only non-BYPASS decode |
| `0xF` | BYPASS (1 bit) | the standard's all-ones BYPASS code |
| `0x2` | BYPASS | SAMPLE/PRELOAD is required only of a device with a boundary-scan register (this one has none); unimplemented here, so BYPASS |
| `0x0` | BYPASS | EXTEST, unimplemented |
| `0x3`,`0x5`,`0x7` | BYPASS | *undefined* in 1149.1 — the standard requires BYPASS |
| `0x4`,`0x6`,`0x8`..`0xE` | BYPASS | reserved/undefined — same rule |

The decode used to be a bit test (`IR0=1 -> IDCODE`), which answered
`0x3`/`0x5`/`0x7` with IDCODE. Those three are undefined opcodes; answering
them with a data register is non-compliant, so the decode was made exact and
those three now reach the BYPASS fallback. `test_ir_decode_table` asserts
all sixteen codes, and it fails if the decode goes back to a bit test: the
first row to fail is `IR=0x3` (the old decode routes it to IDCODE), while
`0x0` and `0x2` still fall to BYPASS under both decodes (see "Verification"
below).

### The shift clock, and the order of the exit branch

A four-bit instruction leaves Shift-IR the way a probe shifts it: three
clocks with TMS=0, then the **last bit** on the clock that carries TMS=1. The
standard shifts the register on that same rising edge, so the program must
sample TDI *and then* evaluate the TMS exit branch — `SHIFT_IN .` before
`NOP_DLY EX1IR, 0, AUX_IN_1`, both at `SIR_H`. The other order looks
equivalent and is not: the branch is taken, the sample is skipped, and IR3
never reaches `isr[7]`. With IR3 lost, `IR=0x1` shifted as the standard says
decodes as BYPASS (`isr[5]=1`), IDCODE becomes unreachable on a real probe,
and a stale `isr[4]=1` from a previous cycle can select IDCODE for `IR=0x0`.
A bench that shifts four bits with TMS=0 and adds a *separate* TMS=1 exit
clock hides the defect completely — `test_jtag.py` exits on the last bit for
every instruction load, so the ordering is now covered.

## The data registers

### BYPASS — a 1-bit register that lives in the control flow

The register is two program states, `SHBY0` ("the bit to drive is 0") and
`SHBY1` ("the bit to drive is 1"). Each drives TDO just after a TCK falling
edge and then waits for the rising edge, where the standard samples TMS/TDI,
to decide what the *following* fall presents.

* Capture-DR loads it with `0`, and the dispatch enters at `SHBY0`, so **the
  captured 0 is on TDO during the first Shift-DR clock**, actively driven
  (not left floating).
* Every later clock presents the TDI sampled one clock earlier — exactly one
  clock of delay, which is what a 1-bit shift register is.
* Leaving Shift-DR (Exit1-DR) releases TDO. **Re-entering Shift-DR
  (Exit2-DR with TMS=0) restarts the register at the captured 0, not at the
  bit it held when the shift stopped** — the microcode goes back through the
  dispatch (`DISP`), which re-captures. 1149.1 says the register resumes from
  where it left off; this is the deviation listed under "not implemented"
  below, and `test_pause_exit2_and_ir_decode` asserts it *as* a deviation.

### IDCODE — 32 bits, LSB-first, out of the engine TX FIFO

The ISA has no 32-bit constant load (`SHIFT_IMM` is 8 bits and drives the
pin; `POP_TX` is the only non-driving OSR load — `docs/ISA.md`,
`src/pe_engine.v:953-954`), so the IDCODE is a value the **host** writes into
the engine's TX FIFO before releasing the TAP: four bytes, low byte first.
`SHIFT_OUT ., 1` drives `osr[0]` and shifts right, one bit per TCK fall,
eight bits per byte (`LOAD_CNT 8` + `DEC_JNZ`), so the register reads

```
IDCODE = 0x10A5C157
         version 0x1 | part 0x0A5C | manufacturer 0x0AB | LSB = 1
bytes, LSB first: 0x57 0xC1 0xA5 0x10
```

`test_jtag.py` fixes that constant, and the assertion still bites: a wrong DR
selection, a wrong bit order or a wrong shift count all produce a different
value.

**FIFO consumption.** A 32-bit pass pops the four bytes it shifts out **plus
one look-ahead byte at the byte boundary**, i.e. up to five. The look-ahead
cannot be avoided with a byte-fed DR: the reload has to be armed before the
next falling edge (that edge is where the new byte's bit 0 must be ready), and
the TMS sample that says "the host is leaving" only arrives at the *rise
after* that fall. On an empty FIFO the look-ahead pop is a stream of zeros
(`POP_TX` with `IMM=1` continues instead of stalling), so it costs nothing
unless the host pushed more copies than passes. Note the depth: the chip top
instantiates `FIFO_DEPTH = 8` (`src/pe_top.v:62`), not the engine's default
16, and a push into a full FIFO is dropped silently (`docs/HOST_INTERFACE.md`)
— push **one copy of the four bytes per 32-bit pass**. Neither number is prose:
`test_jtag.py` reads the per-engine TX status at `BASE+0xB`
(`{26'd0, tx_count0, tx_full0}`, `src/pe_top.v:398`; `tx_full0` is bit 0 and
the count is bits `[5:1]`) after the pushes — so a dropped push fails, and
`tx_full0=1` exactly at two copies — and again after one 32-bit pass, where
the count must be 0 (without the look-ahead pop it would be 1).

A host that leaves part-way through a byte loses the rest of that byte: a
resumed Shift-DR pass (Exit2-DR with TMS=0) re-dispatches and pops the next
FIFO byte. 1149.1 says the DR resumes where it stopped; this is the same
re-entry deviation as BYPASS above, listed under "not implemented" and
asserted by `test_pause_exit2_and_ir_decode` (six IDCODE clocks, then Pause,
then Exit2) as a deviation rather than as correct behaviour.

## Pins, phasing, tri-state

* **TCK = CIN (`vpin 0`)**, **TMS = AIN (`vpin 1`)**, **TDI = DIN
  (`vpin 2`)** — all `ui_in`, input-only vpins the engine cannot drive, so
  there is no pin conflict. **TDO = DATA (`vpin 5`)**, a `uio` vpin, which is
  the only kind with an output enable. `test_jtag.py` asserts both properties
  out of `build/jtag_tap.cfg.json` rather than trusting them.
* TMS and TDI are sampled a few cycles after the rising edge; the host holds
  them across the whole high phase, so "at the rise" and "rise+8" are the same
  level. TDO changes just **after** the falling edge and is therefore valid
  throughout the following high phase. The one exception is the clock that
  *leaves* a shift state: Exit1-DR/Exit1-IR run `SET_PINS 0x00` a few cycles
  after that rise, so the pad goes high-Z inside the **exit clock's** high
  phase instead of at its falling edge. Nothing is lost — the last register
  bit had already been presented on the previous clock — but it is why
  `test_jtag.py` never judges the TDO *level* on an exit clock (it does judge
  the release, one clock later).
* **TDO is driven only in Shift-DR and Shift-IR.** `SET_PINS 0x00` in
  Exit1-DR and Exit1-IR drops `uio_oe`, which is a real high-Z pad (`pin_class
  0`, push-pull). `test_tdo_released_outside_shift` proves it is *released*
  and not "released by driving high": with the bench pulling the line low, a
  released pad reads 0.
* **No TRST pin.** Reset is the standard's own guarantee: five TCK with TMS=1
  from any of the other fifteen states lands in Test-Logic-Reset, and TLR then
  self-loops on TMS=1 (the program proves reachability by staying there, then
  taking the TLR→RTI→Select-IR→Capture-IR path and checking the `0b0001`
  capture).
* **TIMING ENVELOPE.** `BIT_PERIOD = 8` is only the completion spacing of
  `SHIFT_OUT ., 1` (8 cycles); the engine does not generate TCK — the host
  does. A half TCK period must cover the longest instruction cluster in the
  program: fall-detect + `SHIFT_OUT` + `DEC_JNZ` + the TMS branch in the shift
  loop (~26 cycles), the ~17-cycle byte-reload path, and in the IR loop one
  instruction more (~3 cycles) for the `SHIFT_IN .` that samples the bit
  *before* the exit branch. The bench runs TCK at
  80 bench clocks per period (40 low / 40 high = 1.25 MHz at the 100 MHz sim
  clock); **a slower TCK is always safe, a faster one loses the rise strobe in
  the shift loops**. No `WAIT_COND` here carries a watchdog (`IMM=0` = wait
  forever), so an idle TCK holds the state — which is what JTAG requires — but
  a host that stops clocking mid-shift parks this engine lane until it clocks
  again.
* **Update-DR and Update-IR share one body.** In this TAP neither latches
  anything a host can observe (the IR *is* the ISR and there is no user DR
  output), so the two states are indistinguishable on the wire and merging
  them costs a word and a paragraph of documentation, not behaviour.

## What is *not* implemented, and why that is allowed

| Not implemented | Consequence |
|---|---|
| SAMPLE/PRELOAD (`0x2`), EXTEST (`0x0`), INTEST, RUNBIST, CLAMP, HIGHZ | decoded as BYPASS (1149.1: unimplemented instructions behave as BYPASS) |
| IDCODE aliases (`0x3`,`0x5`,`0x7`) | BYPASS — they are undefined opcodes; IDCODE is reachable only as `0x1` |
| Cyclic IR beyond 4 bits | extra Shift-IR clocks emit 0 (deviation, documented above) |
| **Resume after Exit2** (DR and IR) | a register re-entered from Exit2-DR/Exit2-IR restarts at its capture value (BYPASS re-drives 0, IDCODE pops a new FIFO byte, the IR re-presents `0b0001`) instead of continuing where it stopped, and the TDI of the clock that leaves a BYPASS shift is not latched (`SHBY_H` branches on TMS first — invisible for the same reason). A compliant resume needs a TMS=0 successor that re-decodes the instruction (a second four-`BR_BIT` isr decode plus a state that drives the pending bit), i.e. more than the 4 spare program words (60 of 64 in use), so it is a documented deviation — asserted as one by `test_pause_exit2_and_ir_decode` and `test_pause_exit2_shift_ir` |
| A user data register (BSR) | only BYPASS and IDCODE exist, so there is nothing to load or observe in a DR |
| TRST | reset is TCK+TMS only, as the standard's timeline requires |
| Multi-device chains (IR/DR bypass in a chain) | this is a single TAP; the top has no chain input/output pins |
| BSDL, boundary scan, Run-Test/Idle clocking of anything | nothing on chip is scannable |
| `SHIFT_IR` past 4 bits without a capture | a host that skips Capture-IR and shifts TDI wins — the TAP cannot tell |

The instructions that *are* implemented are implemented to the wire: BYPASS
captures 0 and delays TDI by exactly one clock; IDCODE shifts 32 bits
LSB-first; both exit on the last bit's own clock and release TDO outside a
shift; the state graph follows the standard's figure (including Pause-DR/
Pause-IR self-loops and Exit2's TMS branch). The single *contents* deviation,
re-entry through Exit2 not resuming a register, is in the table above and in
the program header — it is the only place where the wire disagrees with the
standard, so "compliant" here always means "compliant except that row".

## Verification — what "it works" means here

`verif/top/test_jtag.py` is an independent host BFM: it drives TCK/TMS/TDI
like a probe (TMS/TDI change on the falling edge, TDO sampled in the high
phase) and judges the *wire* — the TDO pad level plus `uio_oe`, the chip top's
only tri-state control. It reads nothing out of the DUT except pin state, the
`isr`/`osr` debug taps and the FIFO count the host can read anyway. Every
instruction load shifts the last IR bit on the TMS=1 exit clock, so the exit
branch/sample ordering described above is exercised on every load. Seven
tests, all of which fail if the corresponding microcode word changes:

| Test | Proves | Killed by |
|---|---|---|
| `test_reset_five_clocks_from_every_state` | 5×TMS=1 reaches TLR from all 15 other states, TLR holds, TDO released | a wrong TMS=1 successor in any state body |
| `test_idcode_constant_after_ir_update` | IR=0x1 (shifted 3×TMS=0 + last bit with TMS=1) then 32 Shift-DR clocks return `0x10A5C157` LSB-first, and the TX FIFO is empty afterwards | wrong DR selection, `osr` bit order, the 8-bit reload, Update-IR not latching, the `SHIFT_IN`-before-exit-branch ordering, a missing look-ahead pop |
| `test_bypass_delays_tdi_by_one_clock` | BYPASS = captured 0 then TDI one clock late, twice in a row | `SHBY0`/`SHBY1` swapped (0-delay passthrough), capture bit dropped, a multi-bit register used instead |
| `test_tdo_released_outside_shift` | TDO driven only while shifting; released (oe=0) in TLR, RTI, Pause, Update | missing `SET_PINS 0x00` in Exit1, TDO driven in Capture/TLR |
| `test_pause_exit2_and_ir_decode` | Pause/Exit2 stop and restart the DR; SAMPLE/PRELOAD (`0x2`) behaves as BYPASS, captured 0 included; the Exit2 resume deviation | Pause/Exit2 transition mistakes; a decode that routes `0x2` to a data register; a BYPASS entry that skips the capture state; and (as the documented expectation) a resume fix |
| `test_pause_exit2_shift_ir` | Pause-IR self-loops; Exit2-IR with TMS=0 re-enters Shift-IR with TDO driven again; Update-IR still latches a 32-bit IDCODE pass | a wrong Exit1-IR TMS=0 successor, a Pause-IR self-loop that leaves Pause, Exit2-IR TMS=0 landing on Update or on nothing, Update-IR not latching |
| `test_ir_decode_table` | all 16 IR codes: IDCODE only for `0b0001`, BYPASS for the other 15, TDO driven from the first clock | a bit-test decode (IR0=1 → IDCODE, which claims `0x3`/`0x5`/`0x7`), a BYPASS entry that skips the capture state, wrong IR bit order |

Measured, on the 3-engine SRAM tree at the 100 MHz sim bench, TCK at 80 bench
clocks per period: **7/7 in that module** (`TESTS=7 PASS=7 FAIL=0`). Three
temporary microcode mutations were used to check the assertions bite, then reverted:
routing the BYPASS dispatch to `SHBY_H` (skipping the capture state) fails
`test_bypass_delays_tdi_by_one_clock` and the `0x2` row; restoring the old
bit-test decode fails `test_ir_decode_table` on its **first** row, `IR=0x3`
(`0x0` and `0x2` route to BYPASS under both decodes, so they are not where
the old decode is caught); and putting `NOP_DLY EX1IR, 0, AUX_IN_1` back in
front of `SHIFT_IN .` (the ordering this program was fixed for) fails four
tests, with `test_idcode_constant_after_ir_update` reporting
`IDCODE DR returned 0xfffffffe` — a BYPASS answer with TDI=1, i.e. IR=0x1
decoding as BYPASS and IDCODE unreachable, exactly the defect. The suite is
therefore not asserting a decode table or a shift order that the old
microcode happened to produce.

Run it (bounded, one module):

```bash
nix develop -c bash tools/with_lock.sh verif-top sh -c \
  'cd verif/top && timeout 600 make SIM=icarus COCOTB_TEST_MODULES=test_jtag'
# one case while iterating:
nix develop -c bash tools/with_lock.sh verif-top sh -c \
  'cd verif/top && timeout 300 make SIM=icarus COCOTB_TEST_MODULES=test_jtag \
     COCOTB_TEST_FILTER=test_ir_decode_table'
```

Every number above carries its configuration: 3-engine SRAM tree, 100 MHz
bench, TCK = 80 bench clocks. The ASIC target's 60 MHz changes the TCK rate
you may use, not the logic; the `BIT_PERIOD` of 8 is an instruction-spacing
constant, not a baud rate.
