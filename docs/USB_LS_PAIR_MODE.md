# Next step — USB low-speed pair mode (Option A)

> 2026-12-13. **Proposed, not implemented.** This is the smallest RTL
> increment that makes the engine a real USB low-speed *signalling* source
> (J/K/SE0 on two pins), so that a logic analyser or `sigrok`'s
> `usb_signalling` decoder can read the wire, and a host sees a valid device
> attach. It is **not** a USB device stack: no reset handling, no SETUP, no
> ACK/NAK, no endpoints — those remain program work for a later step
> (`docs/LIMITATIONS.md:295` already flags 64 words as the likely wall).
> Context: `docs/EXTERNAL_CROSSCHECK.md` (why one line cannot be decoded) and
> `docs/ASSISTIVE_PRIMITIVES.md` (what the engine already gives a protocol).

## 1. The insight that keeps this small

Low speed is differential, but J/K are **complementary**:

| Bus state | D+ | D− | Notes |
|---|---|---|---|
| J (idle) | 0 | 1 | D− held high by the device's 1.5 kΩ pull-up |
| K | 1 | 0 | device drives D+ high, D− low |
| SE0 (EOP, reset) | 0 | 0 | both driven low |
| SE1 | 1 | 1 | full-speed chirp only; not used by an LS device |

So for every data bit **D− = ~D+**. The engine already drives D+ correctly,
per bit, through the hardware stuffer (`tx_drive_bit`, `pe_engine.v:432-494`).
The only missing piece is the complement, one assignment away.

The second insight: the current program idles **high** (`SET_PINS ., 0x03`),
which on a real pair is K, not J. Idling **low** makes `D+ = 0` J and
`D− = ~D+ = 1`, with no change to the NRZI state machine — `drv_data_lvl`
stays the codec's state *and* the D+ pin.

## 2. RTL change — `src/pe_engine.v` only

### 2.1 Config bit

`CODEC_CFG` now uses bits [13:0]: `[9:0]` original codec/stuffer/DPLL/
auto-clock/stretch/chain fields and **`[13:10]` = programmable `stuff_thr`**
(added after this proposal). Bits **[15:14]** are free, so put `PAIR_EN` on
**bit 14** (and keep bit 15 spare); do not use bit 10.

| Bit | Name | Meaning |
|---|---|---|
| 14 | `PAIR_EN` | D+/D− pair mode: the DATA slot is D+, the CLK slot is D− |

Nothing else moves. `src/pe_top.v` needs **no change**: the DATA and CLK slots
are already independent drive slots with their own `OUT_MAP` entries.

### 2.2 One local, three codec branches, one new assignment

The task must not read a register it assigned in the same posedge (the F9/F12
rule the file already states), so compute the new DATA level into a local and
assign both pins from it:

```verilog
task tx_drive_bit;
  input logical;
  reg drive;
  reg lvl;                         // NEW: the post-codec DATA (D+) level
  begin
    // ... stuffer / CRC / run-length bookkeeping unchanged ...

    case (cd_codec)                // codec now *computes*, it does not assign
      2'd0: lvl = drive;                                   // NRZ
      2'd1: lvl = drive ? drv_data_lvl : ~drv_data_lvl;    // NRZI (holds or toggles)
      2'd2: lvl = ~drive;                                  // Manchester first half
      default: lvl = drive;
    endcase

    drv_data_lvl <= lvl;
    drv_data_oe  <= 1'b1;
    if (cd_pair) begin             // D- is the complement; open-drain makes 1 = release
      drv_clk_lvl <= ~lvl;
      drv_clk_oe  <= 1'b1;
    end
  end
endtask
```

That is the whole transmit change: the three `drv_data_lvl <=` assignments in
the codec `case` become one local, and the pair adds two lines. With
`PAIR_EN = 0` the values and the cycle are identical, which is the regression
gate.

### 2.3 Where the pair is *not* driven

- **`SET_PINS` owns the pair while static.** The program writes
  both slots explicitly: idle J is `SET_PINS ., 0x0E` (D+ 0, D− 1/release);
  SE0 is `SET_PINS ., 0x0A` (both 0). The codec takes over during a shift.
- **Auto-clock wins.** `PAIR_EN` with `CODEC_CFG[7:6] != 0` is meaningless (CLK
  is the SPI clock there). Define: auto-clock ignores `PAIR_EN`; do not set
  both. The config write in `pe_top` already stores 16 bits, so no guard is
  needed, but the test must pin the behaviour.
- **Manchester mid-tick.** If pair mode is used with Manchester, the mid-tick
  branch (`pe_engine.v:1096-1101`) must also write `drv_clk_lvl <= ~man_bit`,
  or D− goes stale for the second half. One line, only reachable in that
  combination.
- **Reset.** `codec_cfg <= 0` (`pe_engine.v:600`) keeps pair mode off by
  default.

### 2.4 Not in this increment

- **`LINE_SPEC` was retired** and replaced by `MATCH` (see `ISA.md`,
  `PRIMITIVES.md`); `USB_SE0` remains a condition for single-line reflex;
  `SET_PINS 0x0A` + `NOP_DLY ., 2, TIMER_EXPIRED` is the EOP today. Promote it
  to a symbol later if the program budget wants the word back.
- **Receive.** No RTL needed: `C_USB_SE0` is already `din && cin` low
  (`pe_engine.v:347`), NRZI decode is transition-based, and `pe_sync` samples
  both pins on the same clock. Map D+→DIN, D−→CIN.
- **Differential *decode*** (a pair→symbol reducer) is not needed for USB; it
  would only matter for a protocol where neither line alone carries the state.

## 3. Golden model — `tools/golden.py` (mandatory)

The co-sim is cycle-exact, so the model must mirror the change or every
suite fails:

- add `cd_pair` next to `cd_chain` (`golden.py:202-203`);
- in `tx_bit_path` (`golden.py:224`), after the codec decides the D+ level,
  set `self.drv["clk"] = (1 - lvl, 1)` when pair mode is on;
- the codec's existing writes are `self.drv["data"] = (...)`
  (`golden.py:259-271`) — the value is already the D+ level, so only the CLK
  line is new;
- the auto-clock first-bit sites (`golden.py:558-560`, `:594`) stay as they
  are; pair mode is not defined with auto-clock.

## 4. Program — `programs/usb_tx.asm`

| Change | From | To |
|---|---|---|
| Codec | `.codec 0x15` (NRZI \| stuff=USB \| MSB) | `.codec 0x4015` (`PAIR_EN` bit 14; bits 13:10 `stuff_thr` unchanged) |
| Pins | `.map DATA 8`, `.map CLK 31` | `.map DATA <D+>`, `.map CLK <D−>` |
| Idle | `SET_PINS ., 0x03` (D+ high = K) | `SET_PINS ., 0x0E` (D+ 0, D− release = **J**) |
| EOP | none | `SET_PINS ., 0x0A` → `NOP_DLY ., 2, TIMER_EXPIRED` → `SET_PINS ., 0x0E` |

Board/test wiring: D− classified **open-drain** (`PIN_CLASS` bit, a host
register write at load time — the program cannot set it), D+ push-pull; external
1.5 kΩ pull-up on D− (the chip cannot source it, and the pull-up is what makes
J and the attach detectable). In simulation the pull-up already exists as
`WireWorld.pull_ups` (`verif/engine/harness.py:53`).

Known spec gaps left for the follow-up: the LFSR currently covers SYNC (real
USB excludes it), and there is no transaction layer.

## 5. Tests and acceptance

Engine level (`verif/engine`):

1. **Pair levels.** Every shifted bit drives `(D+, D−) ∈ {(0,1),(1,0)}`, with
   the stuffed bits included — the point of deriving the pair after the
   stuffer. Needs the harness to log the CLK slot as well as DATA
   (`harness.py:253,316` logs DATA only).
2. **Idle and EOP.** Idle is `(0,1)`; EOP is `(0,0)` for 2 bit periods; the
   return to idle is `(0,1)` for ≥ 1 bit period.
3. **Mode off is unchanged.** `PAIR_EN=0` reproduces the existing
   `test_usb_tx_matches_golden` vectors bit for bit.
4. **Pair + auto-clock** pinned (ignored), **pair + Manchester** (mid-tick
   complement) covered by one case each.

Top level (`verif/top`), and the external check that motivates all of this:

5. Map the pair to two vpins, set D− open-drain, add the pull-up to the wire
   model, run, dump the VCD with `tools/fst_to_vcd.py`, and decode:
   `sigrok-cli -P usb_signalling:dp=…:dm=…:signalling=low-speed` then stack
   `usb_packet`. Acceptance: the decoder reports SYNC, PID, payload and CRC for
   the byte the program was given.

Regression gate: the existing engine and top suites pass unchanged with
`PAIR_EN=0`, and `tools/golden.py` remains the oracle (no "the model was
changed to match the RTL" step).

## 6. Cost and order

| Step | Files | Estimate |
|---|---|---|
| 1. `tx_drive_bit` local + pair assignment; `cd_pair` | `src/pe_engine.v` | 2-3 h |
| 2. Golden mirror | `tools/golden.py` | 2 h |
| 3. Engine cases 1-4 | `verif/engine/test_usb.py`, `harness.py` | 4-6 h |
| 4. Program, EOP, pin map | `programs/usb_tx.asm` | 2 h |
| 5. Top-level + sigrok decode | `verif/top`, bench docs | 3-4 h |

Roughly two days of work, most of it verification. The RTL is the small part,
which is the argument for doing it this way rather than at the top level.

## 7. Risks

- **64 words.** `usb_tx.asm` is 11 words today; EOP and a receiver will grow
  it. A device stack will not fit — that is a separate decision.
- **Electrical.** Logic-level J/K is necessary, not sufficient: series
  resistors, ESD, and the 1.5 kΩ pull-up are board work.
- **Clock.** BP 40 is exact at 60 MHz; the 50 MHz FPGA needs BP 33
  (1.515 Mbit/s, +1.01 %, inside the ±1.5 % device tolerance). BP 34 is out of
  spec at −1.96 %.
- **Scope creep.** Pair mode is justified by USB. Do not sell it as general
  differential support: CAN, RS-485, 1553 and ARINC 429 sit behind
  transceivers, and Ethernet/MIPI are bandwidth-bound, not coding-bound
  (`docs/DIFFERENTIATION.md:83-85`).
