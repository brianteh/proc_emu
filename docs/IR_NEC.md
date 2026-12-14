# NEC infrared remote — the mark/space envelope

Two programs drive and decode a NEC IR remote frame *as an envelope*: the
38 kHz carrier is not generated, because an IR LED is driven through a
modulator and an IR receiver module (TSOP-class) demodulates the carrier
back out. What reaches this chip, and what leaves it, is the mark/space
timing, and that is what these programs produce and measure.

| | program | words | `.bit_period` |
|---|---|---|---|
| transmit | `programs/ir_nec_tx.asm` | 46 / 64 | 16860 |
| receive | `programs/ir_nec_rx.asm` | 48 / 64 | 16860 |

`BIT_PERIOD = 16860` cycles is 281.0 µs at the 60 MHz target, so one unit of
a timed `NOP_DLY` immediate is `(IMM * BIT_PERIOD) >> 1` = 8430 cycles =
140.5 µs. That is the whole trick: NEC's timings are integer multiples of it.

| element | NEC | IMM | on the wire |
|---|---|---|---|
| leader mark | 9.000 ms | 64 | **540,000 cycles = 9.000 ms** (the program's arithmetic gives 539,521; the rest is dispatch, and `test_tx_frame_timing` asserts the measurement to ±5 % of the NEC nominal) |
| leader space | 4.500 ms | 32 | **270,000 cycles = 4.500 ms** (arithmetic 269,761 + dispatch, same ±5 % bound) |
| "0" mark / space | 562 µs | 4 | 33,720 cycles = 562.0 µs |
| "1" mark | 562 µs | 4 | 33,720 cycles = 562.0 µs |
| "1" space | 1.687 ms | 12 | 101,160 cycles = 1.686 ms |
| frame total | — | — | **4,081,161 cycles = 68.019 ms** |

A frame is the leader, 32 address/command bits LSB first
(`{addr, ~addr, cmd, ~cmd}`), then the closing mark, then idle high.

## Why the receive side classifies by the SPACE

An IR receiver module's AGC stretches and clips the marks, and shortens them
in the presence of ambient light; the space between marks survives far better.
So `ir_nec_rx.asm` times the mark to confirm a pulse happened and decides the
bit on the **space**: ~562 µs is a `0`, ~1.687 ms is a `1`. A receiver that
classified on the mark width would work on this bench and mis-decode on a
real TSOP.

## What is proved

`verif/top/test_ir_nec.py`, five cases, all on the chip top with the host SPI:

| case | what it proves |
|---|---|
| `test_tx_frame_timing` | leader mark and space measured from edges in cycles, all 32 slots' mark/space lengths, the closing mark |
| `test_tx_wire_decodes_in_receiver` | the transmitter's pad carried pin-to-pin to the receiver's pin: the receiver pushes the four bytes the transmitter was given, and no IRQ is raised |
| `test_rx_decodes_peer_frame` | the receiver recovers the address and command from a peer-generated envelope and pushes the command byte |
| `test_rx_rejects_bad_complement` | a frame whose `~addr`/`~cmd` disagree with the data is **flagged, not dropped**: the four decoded bytes are still pushed, and the receiver raises the host IRQ (`HOST_STATUS[0]`) so the host can discard them. The test asserts both halves — the pushed bytes are the corrupted ones, and the IRQ is set |
| `test_rx_rejects_wrong_leader` | a mark of leader-SPACE length (4.5 ms) where a leader MARK belongs — too short to be a leader, too long to be an 843 us data mark — is not accepted: nothing is pushed and no IRQ is raised, and a correct frame straight afterwards is still received (the refusal is a resync, not a hang). It also drives one slot whose mark is 200 us, below the 421.5 us slot floor, so one of the receiver's four *slot* bounds is exercised too |

The peers are independent: the transmit decoder measures edge-to-edge cycles
and classifies by width, and the receive peer generates the envelope from the
timing table, so neither reads the program's arithmetic.

## Timing envelope, and the bench

Everything above is asserted in engine clock cycles, so the 100 MHz bench and
the 60 MHz target agree; the µs/ms columns are the 60 MHz interpretation.
The suite is slow by design: one frame is 68 ms of NEC time at 60 MHz, which
is ~4M cycles of simulation. The leader-refusal case was cut from four
sub-cases to one for that reason (see `docs/LIMITATIONS.md`).

## Not implemented

| gap | why |
|---|---|
| 38 kHz carrier modulation | the chip drives the envelope; an external modulator or an IR LED driver with its own oscillator is required |
| Repeat codes (`9 ms + 2.25 ms` held) | the receiver treats a repeat as a missing frame; no repeat semantics |
| Extended NEC (16-bit address) | only the 8-bit address form is decoded |
| Toggle-bit / double-key semantics | the protocol layer above NEC (what the command means) is out of scope |
| Leader bounds beyond the short-mark case | the receiver computes four leader bounds (mark 7.59..10.54 ms, space 3.37..5.48 ms); only the mark's LOWER bound is driven, by a 4.5 ms pulse where the leader mark belongs. The upper mark bound and both space bounds have no stimulus, so a green run says nothing about them |
| Slot bounds beyond the 200 us mark | the three slot refusals (mark below 421.5 us — driven —, mark above 843 us, space below 421.5 us) are computed in `BITW`/`MW2`; the first is now driven by a single 200 us slot, the other two are not. Each extra slot case costs one 12 ms leader pair, not a whole frame |
| Receiver AGC, carrier duty, rise time | this bench models an ideal demodulated envelope |
