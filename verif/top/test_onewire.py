# SPDX-License-Identifier: Apache-2.0
"""
test_onewire.py — an independent 1-Wire slave BFM against onewire_master.asm.

The program is never consulted for behaviour: this file owns the DATA line
the way a DS18B20 does and judges the wire. What it does read out of the
program is its configuration (build/onewire_master.cfg.json: BIT_PERIOD and
the pin map), because restating them here would let the bench and the
program disagree silently.

THE BUS.  One open-drain DATA line (vpin 5 = uio[0]) with a pull-up:
released reads HIGH, either side driving low wins (wired-AND). The chip top
asserts `uio_oe` for an open-drain vpin only while the engine pulls it low
(src/pe_top.v), so `uio_oe` IS the engine's pull-down; the slave's pull-down
is this file's, and it is what `ext_uio` presents back. A push-pull high
(uio_oe with level 1) is a bus fight, recorded and reported.

THE SLAVE.  A DS18B20-shaped state machine, timing from the datasheet's legal
windows, not from the program:

  * reset pulse: the master's low >= 480 us (measured on the master's own
    drive, because during a read slot the wire's release is the *slave's*).
    The BFM answers with a presence pulse that starts 60 us after the
    release (t_PDH, the datasheet maximum) and lasts 90 us (t_PDL); both are
    per-test knobs, so one test can move the pulse past the master's sample.
  * write slots: the master's bit is sampled 20 us after the falling edge,
    the way a real slave reads it (low = 0, released = 1).
  * read slots: on the falling edge the slave drives a 0 bit low and
    releases it 15 us later (a 1 bit is simply not driven), so a master that
    sampled later than 15 us would read every 0 as a 1.
  * ROM: 0xCC (SKIP ROM) then the function byte; 0xBE (READ SCRATCHPAD)
    turns the next 16 slots into read slots returning SCRATCHPAD LSB first.

WHAT IS ASSERTED, none of it on program state:

  (a) exactly one master pulse is a reset, its low time is inside
      480..600 us, the slave's presence pulse really appeared on the wire
      inside the 60..240 us window after the release, and the master did not
      start talking until the window was over (>= 240 us). Presence
      detection is proven by (b): the BFM holds its pulse from 60 to 150 us,
      so a master sampling outside that span would see a released line and
      report no device; test_onewire_late_presence_is_not_detected then moves
      the pulse to 90 us, which a master sampling at or after 90 us must
      miss -- the pair pins the sample instant from both sides.
  (b) a responding slave is reported as found (the 2 scratchpad bytes are
      read and queued) while a silent bus queues one 0xFF byte and no
      slots at all -- the negative case drives no presence, and the master
      must not report a device. The two runs differ in both count and flag.
  (c) every slot the master emits respects the standard: low either
      1..15 us (a 1 bit or a read slot) or >= 60 us (a 0 bit) and never
      in between; fall-to-fall 60..120 us; recovery >= 1 us.
  (d) the two bytes read match the slave's programmed scratchpad.
  (e) LSB-first is proven by non-palindromic data (0x8E/0x31) on the read
      side and by the BFM decoding exactly 0xCC and 0xBE on the write side.

TIMING UNITS.  The program is written on the 60 MHz ASIC target's cycle
grid (docs/ONEWIRE.md), and BIT_PERIOD is 32 cycles there. The cocotb bench
clocks the DUT faster than that (tb_top.v `always #5` = 100 MHz), so every
window below converts the *standard's* microseconds at 60 MHz -- the same
convention verif/top/test_i2c_target.py uses when it reads BP=600 as a
100 kHz bus. Cycles, not wall-clock nanoseconds, are what the engine counts.
"""

import cocotb

from harness_top import (bring_up, eng_base, load_engine, load_program,
                         rx_count_from, spi_xfer, start_engine)

WORDS, CFG = load_program("onewire_master")
BP = CFG["bit_period"]                 # 32 cycles at 60 MHz (533 ns)
DATA_VP = CFG["map"]["DATA"]           # 5 = uio[0]
DATA_BIT = 1 << (DATA_VP - 5)

CYC_PER_US = 60                        # 60 MHz ASIC target


def cyc(microseconds):
    """Microseconds of the 1-Wire standard -> 60 MHz cycles."""
    return int(round(microseconds * CYC_PER_US))


def us_of(cycles):
    return cycles / CYC_PER_US


# --- the standard's windows, in cycles ------------------------------
T_RESET_LOW = cyc(480)                 # reset pulse, minimum
T_RESET_MAX = cyc(600)                 # and this program's ceiling (512.6)
PRES_MIN, PRES_MAX = cyc(60), cyc(240)  # the master's presence-detect window
T_LOW_MIN = cyc(1)                     # t_REC minimum / slot low floor
T_LOW1_MAX = cyc(15)                   # write-1 low maximum / read-0 hold
T_LOW0_MIN = cyc(60)                   # write-0 low minimum
SLOT_MIN, SLOT_MAX = cyc(60), cyc(120)
T_RECOVERY = cyc(1)
T_PDL_MIN = cyc(60)                    # presence pulse, minimum length

# --- this slave's datasheet-legal choices ---------------------------
T_PDH = cyc(60)                        # presence pulse starts here (max)
T_PDL = cyc(90)                        # presence pulse length (60..240)
T_WRITE_SAMPLE = cyc(20)               # when the slave samples a write slot
T_READ0_HOLD = cyc(15)                 # how long a read 0 is held (<= 15 us)
T_READ_SAMPLE = cyc(10)                # where this master samples a read slot
T_READ_PROBE = T_READ_SAMPLE - cyc(3)  # the failing-side hold test 3 uses

SCRATCHPAD = (0x8E, 0x31)              # temp LSB/MSB, both non-palindromic
ROM_SKIP = 0xCC
FUNC_READ_SCRATCHPAD = 0xBE


class OneWire:
    """A DS18B20-shaped 1-Wire slave plus the wired-AND bus model."""

    def __init__(self, sim, present=True, read0_hold=T_READ0_HOLD,
                 presence_delay=T_PDH, presence_len=T_PDL, data=SCRATCHPAD):
        self.sim = sim
        self.present = present
        self.read0_hold = read0_hold
        self.presence_delay = presence_delay
        self.presence_len = presence_len
        self.data = list(data)

        # observations (everything the assertions use)
        self.wire_log = []             # one wire level per cycle
        self.pulses = []               # every master low run, dict per pulse
        self.resets = []               # the subset that is >= 480 us
        self.presence_spans = []       # slave pull-downs, (start, end)
        self.decoded_rom = []          # ROM command bytes, LSB-first decoded
        self.decoded_func = []         # function bytes
        self.ignored = []              # bytes after the transaction ended
        self.fights = 0                # push-pull-high cycles (PIN_CLASS bug)
        self.cycle_of_first_slot = None

        # bus state
        self.m_low = False             # the engine's pull-down
        self.pull_read = False
        self.pull_presence = False
        self.pull = False
        self.read_pull_until = None
        self.presence_begin = None
        self.presence_end = None

        # protocol state
        self.mode = "idle"             # rom | func | read | ignore
        self.slot = None
        self.acc = 0
        self.nbits = 0
        self.read_byte = 0
        self.read_bit = 0

    # ------------------------------------------------------------ bus
    def master_low(self):
        """True while the engine pulls DATA low through the chip top."""
        if not (self.sim.uio_oe & DATA_BIT):
            return False
        if self.sim.uio_out & DATA_BIT:
            self.fights += 1           # push-pull high: PIN_CLASS is not set
            return False
        return True

    def describe(self):
        """A one-line timeline, logged before the assertions so a failure
        tells you where on the wire it happened."""
        r = self.resets[0] if self.resets else None
        return (
            f"cycle={self.sim.cycle} mode={self.mode} pulses={len(self.pulses)}"
            f" reset={(r['fall'], r['release'], r['low']) if r else None}"
            f" presence={self.presence_spans}"
            f" first_slot={self.cycle_of_first_slot}"
            f" last_release={self.pulses[-1]['release'] if self.pulses else None}"
            f" rom={[hex(b) for b in self.decoded_rom]}"
            f" func={[hex(b) for b in self.decoded_func]} fights={self.fights}")

    def wire_at(self, cycle):
        """The wire level captured on a given bench cycle (1-based)."""
        idx = cycle - 1
        assert 0 <= idx < len(self.wire_log), (
            f"cycle {cycle} is outside the {len(self.wire_log)} captured")
        return self.wire_log[idx]

    def ext_uio(self):
        """The slave's drive: DATA released high (pull-up) unless pulled."""
        return 0xFF & ~(DATA_BIT if self.pull else 0)

    # -------------------------------------------------------- per cycle
    def advance(self):
        c = self.sim.cycle
        m = self.master_low()
        self.wire_log.append(0 if (m or self.pull) else 1)

        if m and not self.m_low:
            self.on_fall(c)
        elif self.m_low and not m:
            self.on_release(c)
        self.m_low = m

        # a write slot's bit is sampled while the pulse is still running
        s = self.slot
        if s is not None and s["kind"] == "write" and s["bit"] is None \
                and c >= s["fall"] + T_WRITE_SAMPLE:
            s["bit"] = 0 if m else 1

        # presence pulse timer
        if self.presence_begin is not None:
            if c >= self.presence_end:
                self.pull_presence = False
                self.presence_begin = self.presence_end = None
            elif c >= self.presence_begin:
                self.pull_presence = True
        # read-slot 0 hold
        if self.read_pull_until is not None and c >= self.read_pull_until:
            self.pull_read = False
            self.read_pull_until = None
        self.pull = self.pull_presence or self.pull_read

    def on_fall(self, c):
        self.slot = {"fall": c, "release": None, "low": None, "bit": None,
                     "kind": "write"}
        if self.mode == "read":
            self.slot["kind"] = "read"
            if self.read_byte < len(self.data):
                b = (self.data[self.read_byte] >> self.read_bit) & 1
                self.slot["bit"] = b
                if not b:
                    self.pull_read = True
                    self.read_pull_until = c + self.read0_hold
            else:
                self.pull_read = False    # no more data: stop driving
        elif self.mode in ("rom", "func", "ignore") and \
                self.cycle_of_first_slot is None:
            self.cycle_of_first_slot = c

    def on_release(self, c):
        s = self.slot
        if s is None:
            return
        s["release"] = c
        s["low"] = c - s["fall"]
        self.slot = None

        if s["low"] >= T_RESET_LOW:
            s["kind"] = "reset"
            self.resets.append(s)
            self.pulses.append(s)
            self.mode = "rom"
            self.acc = self.nbits = 0
            self.read_byte = self.read_bit = 0
            if self.present:
                self.presence_begin = c + self.presence_delay
                self.presence_end = c + self.presence_delay + self.presence_len
                self.presence_spans.append((self.presence_begin,
                                            self.presence_end))
            return

        self.pulses.append(s)
        if s["kind"] == "write":
            if s["bit"] is None:      # a pulse shorter than the sample point
                s["bit"] = 0 if s["low"] > T_WRITE_SAMPLE else 1
            self.acc |= s["bit"] << self.nbits
            self.nbits += 1
            if self.nbits == 8:
                self.on_byte(self.acc)
                self.acc = self.nbits = 0
        else:
            self.read_bit += 1
            if self.read_bit == 8:
                self.read_bit = 0
                self.read_byte += 1

    def on_byte(self, b):
        if self.mode == "rom":
            self.decoded_rom.append(b)
            self.mode = "func" if b == ROM_SKIP else "ignore"
        elif self.mode == "func":
            self.decoded_func.append(b)
            if b == FUNC_READ_SCRATCHPAD:
                self.mode = "read"
                self.read_byte = self.read_bit = 0
            else:
                self.mode = "ignore"
        else:
            self.ignored.append(b)


# ------------------------------------------------------------------ bench
async def bring_up_onewire(dut, pin_class=True, **slave_kw):
    """Bring the chip up, put a 1-Wire slave on DATA, load and start."""
    sim = await bring_up(dut)
    ow = OneWire(sim, **slave_kw)

    inner = sim.step

    async def step(ext_in=0, ext_uio=0, loopback=False):
        # The BFM must see every cycle, including the ones spent inside a
        # host SPI transaction while the engine runs, so the slave is
        # advanced from inside the step it observes.
        await inner(ext_in=ext_in, ext_uio=ext_uio | ow.ext_uio(),
                    loopback=loopback)
        ow.advance()

    sim.step = step

    # pe_top only drives vpins 5..12 (uio); 0..4 are read-only ui_in decodes
    assert 5 <= DATA_VP < 13, (
        f"onewire_master.asm maps DATA to vpin {DATA_VP}; the chip top only "
        f"drives vpins 5..12")
    await load_engine(sim, 0, "onewire_master", ext_uio=ow.ext_uio(),
                      apply_pin_class=pin_class)

    # PIN_CLASS is a HOST register, not a program field: 1-Wire DATA must be
    # open-drain, or "drive high" becomes a push-pull high that fights the
    # slave's pull-down on every release. Written before the reset pulse, so
    # the very first release the program makes is already open-drain.
    # The mask comes from the program's `.pin_class` with no fallback: a
    # deleted directive assembles to `pin_class: 0` and fails the equality
    # assert below, and a directive that names some other pin fails it too,
    # instead of a silently corrected mask.
    mask = CFG["pin_class"]
    assert mask == 1 << DATA_VP, (
        f"onewire_master.asm declares .pin_class {mask:#07x}, but it maps DATA "
        f"to vpin {DATA_VP}, i.e. {1 << DATA_VP:#07x}: the host would make the "
        f"wrong pin open-drain and this bench would test the wrong line")
    if pin_class:
        await spi_xfer(sim, 0x0C, mask, ext_uio=ow.ext_uio())
    pc = await spi_xfer(sim, 0x0C, read=True, ext_uio=ow.ext_uio())
    if pin_class:
        assert pc & (1 << DATA_VP), (
            f"PIN_CLASS reads {pc:#06x}: vpin {DATA_VP} is not open-drain, so "
            f"a released line is driven high and the bus model would be a short")
    else:
        assert not pc & (1 << DATA_VP), (
            f"PIN_CLASS reads {pc:#06x} with the write skipped: the class was "
            f"already set by something else, so this test proves nothing")

    # The master sends whatever the host queued: SKIP ROM, then the function.
    for b in (ROM_SKIP, FUNC_READ_SCRATCHPAD):
        await spi_xfer(sim, 0x19, b, ext_uio=ow.ext_uio())
    await start_engine(sim, 0, ext_uio=ow.ext_uio())
    return sim, ow


async def run_until_halted(sim, ow, limit=cyc(4000), dut=None):
    """Step until engine 0 reports run=0, or fail on the cycle budget.

    Every wait in this bench is bounded: the program itself contains no
    WAIT_COND (every delay is a fixed NOP_DLY), so a stalled transaction
    can only mean the program walked somewhere it should not have. The
    budget is what turns that into a failure instead of a spin.
    """
    start = sim.cycle
    while sim.cycle - start < limit:
        for _ in range(4000):
            await sim.step(ext_uio=ow.ext_uio())
        st = await spi_xfer(sim, 0x01, read=True, ext_uio=ow.ext_uio())
        if not (st >> 4) & 1:            # STATUS[4] = engine 0 run
            if dut is not None:
                dut._log.info("wire: %s", ow.describe())
                dut._log.info(
                    "engine 0 halted after %d bench cycles from the start "
                    "(%.2f ms of 60 MHz wire; the poll granularity is 4000 "
                    "cycles)", sim.cycle - start, us_of(sim.cycle - start) / 1e3)
            return True
    raise AssertionError(
        f"engine 0 still running after {limit} cycles ({us_of(limit):.0f} us "
        f"of 60 MHz grid): {len(ow.pulses)} master pulses seen, "
        f"last at {ow.pulses[-1]['fall'] if ow.pulses else None}, "
        f"mode={ow.mode}, wires={'low' if ow.wire_log and not ow.wire_log[-1] else 'high'}"
        f" -- the master is waiting for something that never happens")


async def rx_bytes(sim, ow):
    st = await spi_xfer(sim, eng_base(0) + 0xC, read=True,
                        ext_uio=ow.ext_uio())
    n = rx_count_from(st)
    return [(await spi_xfer(sim, 0x1A, read=True, ext_uio=ow.ext_uio())) & 0xFF
            for _ in range(n)]


# ------------------------------------------------------- wire assertions
def slot_windows(ow):
    """(c) Every data slot the master emitted, against the standard.

    A 1-Wire slot starts on a falling edge, so the master's own pull-down is
    the clock: for each pulse that is not the reset, the low time must be
    either 1..15 us (a 1 bit or a read slot: the master releases early and
    the slave answers) or >= 60 us (a 0 bit). Anything between 15 and 60 us
    is a slot that neither a DS18B20 nor a master may produce, and the test
    exists to catch exactly that class of error."""
    slots = [p for p in ow.pulses if p["kind"] != "reset"]
    assert len(slots) >= 32, (
        f"only {len(slots)} data slots on the wire; the sequence is "
        f"2 command bytes + 2 read bytes = 32")
    falls = [p["fall"] for p in slots]
    for i, p in enumerate(slots):
        low = p["low"]
        short = low <= T_LOW1_MAX
        if short:
            assert low >= T_LOW_MIN, (
                f"slot at {p['fall']}: {us_of(low):.2f} us low is below the "
                f"1 us minimum")
        else:
            assert low >= T_LOW0_MIN, (
                f"slot at {p['fall']}: {us_of(low):.2f} us low is in the dead "
                f"band between {us_of(T_LOW1_MAX):.0f} and "
                f"{us_of(T_LOW0_MIN):.0f} us")
        if i + 1 < len(falls):
            period = falls[i + 1] - p["fall"]
            assert SLOT_MIN <= period <= SLOT_MAX, (
                f"slot at {p['fall']} lasts {us_of(period):.2f} us to the next "
                f"falling edge; the standard allows "
                f"{us_of(SLOT_MIN):.0f}..{us_of(SLOT_MAX):.0f} us")
            recovery = falls[i + 1] - p["release"]
            assert recovery >= T_RECOVERY, (
                f"only {us_of(recovery):.2f} us of recovery after the slot at "
                f"{p['fall']}; the standard needs >= "
                f"{us_of(T_RECOVERY):.0f} us")
    return slots


def check_reset_pulse(ow):
    """(a) Exactly one master pulse is a reset, and its length is bounded.

    `ow.resets` is built by classification (`low >= T_RESET_LOW`), so the
    lower bound restates that predicate; the UPPER bound is implied by
    nothing, and it is what turns a reset that stretches from 512.6 us to
    milliseconds into a failure."""
    assert len(ow.resets) == 1, (
        f"{len(ow.resets)} master pulses are >= 480 us (a reset); the "
        f"sequence has exactly one")
    r = ow.resets[0]
    assert r["low"] <= T_RESET_MAX, (
        f"reset pulse is {us_of(r['low']):.1f} us low; this program measures "
        f"512.6 us and the standard's minimum is 480 us, so what is proven "
        f"here is only the ceiling: a pulse over {us_of(T_RESET_MAX):.0f} us "
        f"is a stretched reset")
    return r


def check_presence_pulse(ow, release):
    """(a) The slave's presence pulse is where this bench put it, on the wire.

    This checks the BENCH's premise, not the master: the pulse's position and
    length are what every detection claim rests on. Whether the master saw it
    is proven by the host RX FIFO in each test."""
    assert len(ow.presence_spans) == 1, "the slave answered no reset"
    begin, end = ow.presence_spans[0]
    # The pulse really reached the wire (not just this object's bookkeeping),
    # so the detection argument is about the line, not about the BFM's own
    # logs. These probes CAN fail: they read `wire_log`, which is driven by
    # the DUT's uio level.
    assert ow.wire_at(begin - 2) == 1, (
        "the wire was already low before the presence pulse: the BFM's "
        "pulse is not what the master sampled")
    for probe in (begin + 2, (begin + end) // 2, end - 2):
        assert ow.wire_at(probe) == 0, (
            f"the wire reads high at cycle {probe}, inside the presence "
            f"pulse: the BFM never put it on the bus")
    assert ow.wire_at(end + 2) == 1, "the presence pulse never released"
    # DRIFT GUARD, not a behavioural assertion: these compare the BFM's own
    # knobs with the standard and with the span it produced, so the RTL
    # cannot fail them. Their value is that the instant-dependent statements
    # this file and docs/ONEWIRE.md make ("a master sampling outside X would
    # see no device") stop being true quietly if the BFM's pulse moves.
    # The master's presence-sample bound is falsified by the success case
    # (pulse starts at 60 us) paired with
    # test_onewire_late_presence_is_not_detected (pulse starts at 90 us, the
    # master must report no device); these lines only keep the fixture legal.
    assert PRES_MIN <= ow.presence_delay <= PRES_MAX and \
        ow.presence_len >= T_PDL_MIN, (
        f"the BFM is configured with a presence pulse at "
        f"{us_of(ow.presence_delay)} + {us_of(ow.presence_len)} us, outside "
        f"the standard's 60..240 us window")
    assert begin - release == ow.presence_delay and \
        end - begin == ow.presence_len, (
        f"the BFM's presence pulse is {us_of(begin - release)} + "
        f"{us_of(end - begin)} us after the release, not the "
        f"{us_of(ow.presence_delay)} + {us_of(ow.presence_len)} us this "
        f"test's sample-instant argument assumes")


def check_master_waited(ow, release):
    """(a) The master must not start talking inside the presence window."""
    assert ow.cycle_of_first_slot is not None, (
        "the master never sent a slot: it did not get past the presence")
    gap = ow.cycle_of_first_slot - release
    assert gap >= PRES_MAX, (
        f"the first slot starts {us_of(gap):.1f} us after the reset "
        f"release, inside the 60..240 us presence window: the master "
        f"talked over the slave's answer")


def log_timings(dut, ow):
    """Print the measured windows, which docs/ONEWIRE.md quotes."""
    r = ow.resets[0]
    slots = [p for p in ow.pulses if p["kind"] != "reset"]
    longs = [p for p in slots if p["low"] > T_LOW1_MAX]
    shorts = [p for p in slots if p["low"] <= T_LOW1_MAX]
    periods = [slots[i + 1]["fall"] - slots[i]["fall"]
               for i in range(len(slots) - 1)]
    recovs = [slots[i + 1]["fall"] - slots[i]["release"]
              for i in range(len(slots) - 1)]
    pauses = [p["release"] - p["fall"] for p in slots]
    dut._log.info(
        "1-Wire @BP=%d (60 MHz cycle grid): reset %d cyc = %.1f us; "
        "presence pulse %.1f..%.1f us after release; first slot %.1f us "
        "after release; %d slots (%d long-low %.1f us, %d short-low "
        "%.1f..%.1f us); period %.1f..%.1f us; recovery %.1f..%.1f us",
        BP, r["low"], us_of(r["low"]),
        us_of(ow.presence_spans[0][0] - r["release"]),
        us_of(ow.presence_spans[0][1] - r["release"]),
        us_of(slots[0]["fall"] - r["release"]),
        len(slots), len(longs), us_of(max(p["low"] for p in longs)),
        len(shorts), us_of(min(p["low"] for p in shorts)),
        us_of(max(p["low"] for p in shorts)),
        us_of(min(periods)), us_of(max(periods)),
        us_of(min(recovs)), us_of(max(recovs)))
    dut._log.info(
        "cycles: reset %d, presence %d..%d, first slot %d, write-0 low %s, "
        "short low %s, period %d..%d, recovery %d..%d",
        r["low"], ow.presence_spans[0][0] - r["release"],
        ow.presence_spans[0][1] - r["release"],
        slots[0]["fall"] - r["release"],
        sorted(p["low"] for p in longs), sorted({p["low"] for p in shorts}),
        min(periods), max(periods), min(recovs), max(recovs))
    dut._log.info("slot low times (us): %s",
                  " ".join(f"{us_of(x):.2f}" for x in pauses))


# ------------------------------------------------------------------- tests
@cocotb.test()
async def test_onewire_rom_and_scratchpad_read(dut):
    """(a) reset/presence windows, (b) a device is found, (c) slot windows,
    (d) the bytes read, (e) LSB-first on both directions."""
    dut._log.info("1-Wire master: reset, presence, SKIP ROM, READ SCRATCHPAD")
    sim, ow = await bring_up_onewire(dut)

    await run_until_halted(sim, ow, dut=dut)
    got = await rx_bytes(sim, ow)
    dut._log.info("host RX FIFO: %s", [hex(b) for b in got])

    # (b) a device was found: two bytes, not the no-device flag
    assert got == list(SCRATCHPAD), (
        f"host RX FIFO holds {[hex(b) for b in got]}, want "
        f"{[hex(b) for b in SCRATCHPAD]}: either presence was missed or the "
        f"read slots did not return the slave's scratchpad")

    # (c) every slot is legal, and the polarity follows the data
    slots = slot_windows(ow)
    writes = [p for p in slots if p["kind"] == "write"]
    reads = [p for p in slots if p["kind"] == "read"]
    assert len(writes) == 16 and len(reads) == 16, (
        f"{len(writes)} write and {len(reads)} read slots, want 16 + 16")
    expect_zero_bits = sum(
        8 - bin(b).count("1") for b in (ROM_SKIP, FUNC_READ_SCRATCHPAD))
    long_writes = [p for p in writes if p["low"] > T_LOW1_MAX]
    assert len(long_writes) == expect_zero_bits, (
        f"{len(long_writes)} write slots held the line low for >= 60 us, but "
        f"0x{ROM_SKIP:02x} and 0x{FUNC_READ_SCRATCHPAD:02x} carry only "
        f"{expect_zero_bits} zero bits: the slot polarity does not follow "
        f"the data")
    for p in reads:
        assert p["low"] <= T_LOW1_MAX, (
            f"read slot at {p['fall']} held the line low for "
            f"{us_of(p['low']):.2f} us")

    # (e) LSB-first, both directions
    assert ow.decoded_rom == [ROM_SKIP], (
        f"the slave decoded ROM byte(s) {[hex(b) for b in ow.decoded_rom]} "
        f"LSB-first; 0x{ROM_SKIP:02x} sent MSB-first would decode as "
        f"0x{int(format(ROM_SKIP, '08b')[::-1], 2):02x}")
    assert ow.decoded_func == [FUNC_READ_SCRATCHPAD], (
        f"the slave decoded function byte(s) "
        f"{[hex(b) for b in ow.decoded_func]}, want 0x{FUNC_READ_SCRATCHPAD:02x}")
    assert ow.ignored == [], f"bytes after the transaction: {ow.ignored}"
    for b in SCRATCHPAD:
        assert int(format(b, "08b")[::-1], 2) != b, (
            f"0x{b:02x} is bit-palindromic, so it cannot prove bit order")

    # (a) reset length, presence window, and the listening gap
    r = check_reset_pulse(ow)
    check_presence_pulse(ow, r["release"])
    check_master_waited(ow, r["release"])
    assert ow.fights == 0, (
        f"{ow.fights} cycles drove DATA high push-pull: PIN_CLASS is not "
        f"open-drain and the release fights the bus")
    log_timings(dut, ow)


@cocotb.test()
async def test_onewire_silent_bus_reports_no_device(dut):
    """(b) negative case: with no device answering, the master must not
    report one. It also must not send a single slot into the dead bus."""
    dut._log.info("1-Wire master: silent bus (no presence pulse)")
    sim, ow = await bring_up_onewire(dut, present=False)

    await run_until_halted(sim, ow, dut=dut)
    got = await rx_bytes(sim, ow)
    dut._log.info("host RX FIFO: %s", [hex(b) for b in got])
    assert got == [0xFF], (
        f"host RX FIFO holds {[hex(b) for b in got]}, want [0xff]: a silent "
        f"bus must be reported as one 'no device' byte, not as data")
    assert got != list(SCRATCHPAD), "a silent slave produced data"
    assert ow.decoded_rom == [] and ow.decoded_func == [], (
        f"the master sent {[hex(b) for b in ow.decoded_rom + ow.decoded_func]}"
        f" into a bus with no device on it")
    check_reset_pulse(ow)
    assert ow.presence_spans == [], "a silent slave answered a reset"
    assert ow.cycle_of_first_slot is None, (
        "the master sent a slot after a reset nobody answered: it is talking "
        "to a dead bus")


@cocotb.test()
async def test_onewire_late_presence_is_not_detected(dut):
    """(a)+(b) the single-sample limitation, from the failing side: a slave
    whose presence pulse has not started when the master samples must be
    reported as absent. This is the executable form of docs/ONEWIRE.md's
    "presence is one level sample" risk.

    The slave asserts at 90 us after the release -- later than the master's
    sample, and later than the datasheet's t_PDH maximum of 60 us, so it is
    deliberately NOT a compliant device: it stands for a slow one (long
    t_PDH, a lazy edge, an RC bus). The pulse is real -- the wire assertions
    below move -- and the host must still read exactly one 0xFF byte, because
    a level read at the sample instant cannot see a pulse that starts after
    it. Paired with the success case, which needs the pulse to have started by
    60 us, this pins the master's presence sample into [60, 90) us."""
    dut._log.info("1-Wire master: presence pulse asserted at 90 us")
    sim, ow = await bring_up_onewire(dut, presence_delay=cyc(90))

    await run_until_halted(sim, ow, dut=dut)
    r = check_reset_pulse(ow)
    # This master halts before the delayed pulse starts, so keep the wire under
    # observation to the end of the presence window: the pulse has to be there
    # even though nothing waits for it. Bounded by the window, not by a spin.
    while sim.cycle < r["release"] + PRES_MAX + cyc(10):
        await sim.step(ext_uio=ow.ext_uio())
    check_presence_pulse(ow, r["release"])

    got = await rx_bytes(sim, ow)
    dut._log.info("host RX FIFO: %s (presence began at 90 us)",
                  [hex(b) for b in got])
    assert got == [0xFF], (
        f"host RX FIFO holds {[hex(b) for b in got]}, want [0xff]: the slave's "
        f"pulse begins 90 us after the release and the master samples once, "
        f"so a device it reports as found means the sample instant is not the "
        f"single early read this program documents (or presence is not "
        f"sampled at all)")
    assert got != list(SCRATCHPAD), "a device found where none was detected"
    assert ow.cycle_of_first_slot is None, (
        f"the master sent a slot {us_of(ow.cycle_of_first_slot - r['release'])}"
        f" us after the release although it never saw presence: it talked "
        f"into a bus it decided was empty")
    assert ow.decoded_rom == [] and ow.decoded_func == [], (
        f"the master sent {[hex(b) for b in ow.decoded_rom + ow.decoded_func]}"
        f" into a bus whose presence it never saw")


@cocotb.test()
async def test_onewire_read_slot_sample_window(dut):
    """(c) the read-sample bound, from the failing side: a slave that
    releases a 0 bit before the master's sample (T_READ_PROBE = 3 us early)
    makes every 0 read as a 1 unless the master sampled inside the standard's
    15 us. The bytes must change."""
    dut._log.info("1-Wire master: read 0 released at %.0f us",
                  us_of(T_READ_PROBE))
    sim, ow = await bring_up_onewire(dut, read0_hold=T_READ_PROBE)

    await run_until_halted(sim, ow, dut=dut)
    got = await rx_bytes(sim, ow)
    dut._log.info("host RX FIFO: %s (0 bits lost by the %.0f us hold)",
                  [hex(b) for b in got], us_of(T_READ_PROBE))
    # every bit the slave holds low is released before the master's sample,
    # so every 0 bit reads as a 1 and each byte is 0xFF
    expect = [0xFF for _ in SCRATCHPAD]
    assert got == expect, (
        f"host RX holds {[hex(b) for b in got]}, want {[hex(b) for b in expect]}"
        f": with the 0 bits released at {us_of(T_READ_PROBE):.2f} us, a "
        f"master sampling later than that reads 1 for every 0 (0x8E -> 0xFF), "
        f"so a different result means the sample point moved earlier or the "
        f"read slot does not sample the wire at all")
    assert got != list(SCRATCHPAD), (
        f"the read bytes survived a {us_of(T_READ_PROBE):.2f} us 0-bit hold: "
        f"the master is not sampling the line at/after the program's sample "
        f"instant (or not sampling it)")
    slot_windows(ow)
    r = check_reset_pulse(ow)
    check_presence_pulse(ow, r["release"])
    check_master_waited(ow, r["release"])


@cocotb.test()
async def test_onewire_pushpull_class_reports_no_device(dut):
    """The PIN_CLASS requirement, measured: with vpin 5 left push-pull (the
    host never writes 0x0C) the engine's "drive high" is a real high, the
    chip top routes its own level back to DIN, and the slave's presence pulse
    -- which the BFM still emits -- never reaches it. The master must report
    no device, and the bench must see the bus fight. That is the failure a
    reader would otherwise mistake for a 1-Wire protocol bug."""
    dut._log.info("1-Wire master: no PIN_CLASS (push-pull DATA)")
    sim, ow = await bring_up_onewire(dut, pin_class=False)

    await run_until_halted(sim, ow, dut=dut)
    got = await rx_bytes(sim, ow)
    dut._log.info("host RX FIFO: %s, push-pull-high cycles: %d",
                  [hex(b) for b in got], ow.fights)

    assert ow.presence_spans, (
        "the slave never emitted a presence pulse, so this run does not "
        "demonstrate anything about the pin class")
    check_reset_pulse(ow)
    assert ow.fights > 0, (
        "no cycle drove DATA high push-pull, so vpin 5 was open-drain after "
        "all and this test proves nothing")
    assert got == [0xFF], (
        f"host RX FIFO holds {[hex(b) for b in got]} with a push-pull DATA "
        f"line; a released line that is driven high masks the slave, so the "
        f"master must report no device (0xff). Anything else means the bench "
        f"is modelling the bus differently from the chip top")
    assert ow.decoded_rom == [], (
        "the master sent a command into a bus whose presence it never saw")
