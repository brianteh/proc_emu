# SPDX-License-Identifier: Apache-2.0
"""
test_i2c_target.py — an independent I2C *master* BFM against i2c_target.asm.

The target program is never consulted: this file drives SDA/SCL the way a
100 kHz I2C master does and judges the wire. The two lines are open-drain, so
the bus level is the AND of the master's pull-down, the target's pull-down
(read out of `uio_oe`, which the chip top asserts only when an open-drain pin
is actually pulled low) and the pull-ups. The chip sees the master's drive on
`uio_in`; the chip top does the AND with its own drive.

Timing, address and pin map are the program's own: they are read out of
build/i2c_target.cfg.json and the assembled words through
harness_top.load_program, so nothing below restates them. BIT_PERIOD = 600
cycles (100 kHz at 60 MHz), so the nominal SCL high and low phases are 300
cycles each. By default the master moves SDA BP//8 = 75 cycles (1.25 us)
after an SCL falling edge, well past the window in which the target compares
SDA across the high phase; test_target_sda_hold_zero drives that to the
standard's t_HD;DAT = 0 minimum and pins what happens then (docs/I2C_ROLES.md).

What is asserted (all of it on the wire, never on program state):

  (a) the target ACKs exactly its own address and NACKs a foreign one, and a
      NACKed address queues no byte -- swept over every single-bit flip of
      the address plus off-field addresses, so "ACKs everything" and "one
      address bit ignored" both fail;
  (b) SDA does not move between an SCL rising edge and the next falling edge,
      for every clock of every transaction except the START/STOP edges, and
      (event form) no wire SDA transition happens while SCL reads high;
  (c) after a STOP the target is back in the bus monitor: extra clocks with
      SDA released produce no ACK and no byte, and the byte count is exact;
  (d) a master read receives exactly the bytes that were queued;
  (e) a repeated START (no STOP) is decoded as a second address phase -- a
      foreign address after it is NACKed, then the right one is ACKed;
  (f) the read direction really holds SCL low past the nominal low phase,
      while the write direction never does (nominal lows only);
  (g) a STOP followed by a START only half a bit later -- a polling master,
      inside t_BUF -- is decoded as a STOP *and* a fresh address phase, so
      the next transaction is received in full;
  (h) a master read with an EMPTY host TX FIFO does not park the bus: the
      target releases SCL inside one bit period and the bus works afterwards;
  (i) t_HD;DAT = 0 is a *loss*: the byte is abandoned and the target recovers
      by itself, which pins the hold time this target demands of its master.
"""

import cocotb

from harness_top import (bring_up, eng_base, load_engine, load_program,
                         rx_count_from, spi_xfer, start_engine)

# The program is the source of truth for its own timing, pins and address.
WORDS, CFG = load_program("i2c_target")
BP = CFG["bit_period"]          # 600: 100 kHz at 60 MHz
HALF = BP // 2                  # 300: nominal SCL high time and low time
QUARTER = BP // 4               # 150
SDA_VP = CFG["map"]["DATA"]     # 5 = uio[0]: SDA (DATA out, DIN in)
SCL_VP = CFG["map"]["CLK"]      # 6 = uio[1]: SCL (CLK out, CIN in)
# The BFM's t_HD;DAT: how long the master holds SDA past an SCL falling edge
# before changing it. BP//8 = 75 cycles (1.25 us) is a comfortable master;
# I2CMaster(hd_dat=...) is the only knob, and it is per test on purpose --
# test_target_sda_hold_zero drives it to the standard's minimum of 0.
HD_DAT = BP // 8


def _address_from_ladder(words):
    """The 7-bit address, decoded out of the program's own BR_BIT ladder.

    imm[5]=1 makes BR_BIT compare an ISR bit (src/pe_engine.v OP_BR_BIT),
    imm[4:0] is the bit and imm[6] the level that ABORTS -- so every address
    bit is the opposite of the level that aborts, and isr[i] carries A(i-1)
    (MSB-first: isr[7:0] = {A6..A0, R/W}). Restating 0x52 here would let the
    bench and the program disagree silently, which is how an annotation that
    inverts survives a review.
    """
    bits = {}
    for w in words:
        imm = (w >> 7) & 0xFF
        if (w >> 28) != 0xD or not (imm & 0x20):    # BR_BIT, ISR compare
            continue
        idx = imm & 0x1F
        if 1 <= idx <= 7 and idx not in bits:
            bits[idx] = 1 - ((imm >> 6) & 1)
    assert sorted(bits) == [1, 2, 3, 4, 5, 6, 7], (
        f"i2c_target.asm must abort on one BR_BIT per address bit "
        f"(isr[7:1]); decoded isr bits {sorted(bits)}")
    return sum(bits[i] << (i - 1) for i in range(1, 8))


ADDR7 = _address_from_ladder(WORDS)
# Addresses that must all be NACKed: every single-bit flip of ADDR7 (so no
# address bit can be left un-decoded, which a fixed near-miss list missed),
# plus a low, a high and a multi-bit-off address. 0x50 is the address
# programs/i2c_master.asm talks to.
FOREIGN = tuple(ADDR7 ^ (1 << k) for k in range(7)) + (0x00, 0x7F, 0x36)

SDA_BIT = 1 << (SDA_VP - 5)      # uio_oe / uio_out bit for the SDA vpin
SCL_BIT = 1 << (SCL_VP - 5)      # uio_oe / uio_out bit for the SCL vpin
# PIN_CLASS is indexed by vpin id, not by uio bit, and 1 means open-drain.
OD_MASK = (1 << SDA_VP) | (1 << SCL_VP)


class I2CMaster:
    """A bit-banged 100 kHz I2C master. It knows nothing about the engine."""

    def __init__(self, sim, hd_dat=HD_DAT):
        self.sim = sim
        self.hd_dat = hd_dat  # t_HD;DAT: SDA changes this long after an SCL fall
        self.m_sda = 1          # 1 = released, 0 = pulling the line down
        self.m_scl = 1
        self.log = []           # one (sda, scl) wire sample per clock
        self.special = []       # capture indices of START/STOP edges
        self.marks = {}

    # ------------------------------------------------------------- wires
    def target_sda_low(self):
        """The chip top drives uio low only when an open-drain pin is pulled
        down by the engine, so uio_oe is the target's drive."""
        return bool(self.sim.uio_oe & SDA_BIT)

    def wire(self):
        sda = 1 if (self.m_sda and not self.target_sda_low()) else 0
        scl = 1 if (self.m_scl and not (self.sim.uio_oe & SCL_BIT)) else 0
        return sda, scl

    def ext_uio(self):
        # uio_in is the master's own drive; every other uio vpin idles released
        mine = (1 << (SDA_VP - 5)) | (1 << (SCL_VP - 5))
        return (((self.m_sda & 1) << (SDA_VP - 5)) |
                ((self.m_scl & 1) << (SCL_VP - 5)) | (0xFF & ~mine))

    async def tick(self, n=1):
        for _ in range(n):
            await self.sim.step(ext_uio=self.ext_uio())
            self.log.append(self.wire())

    async def host(self, cmd, data=None, read=False):
        return await spi_xfer(self.sim, cmd, data, read=read,
                              ext_uio=self.ext_uio())

    # -------------------------------------------------------- SCL control
    async def release_scl(self, limit=8 * BP):
        """Stop pulling SCL down; wait until the wire reads high. A target
        holding SCL low past its own low phase is stretching: the master
        waits for it, exactly as a real master must."""
        self.m_scl = 1
        for n in range(limit):
            await self.tick()
            if self.wire()[1]:
                return n + 1
        raise AssertionError(
            f"SCL never came back up: the target is stuck holding it low "
            f"(uio_oe={self.sim.uio_oe:#04x} uio_out={self.sim.uio_out:#04x}"
            f" m_sda={self.m_sda} m_scl={self.m_scl} cycle={self.sim.cycle})")

    async def pull_scl_low(self):
        self.m_scl = 0
        await self.tick()

    # -------------------------------------------------- START / STOP / bits
    async def start(self):
        """START or repeated START: SDA falls while SCL is high."""
        await self.tick(self.hd_dat)         # t_HD;DAT if SCL is still low
        self.m_sda = 1
        await self.release_scl()        # SCL high (never cut a stretch short)
        await self.tick(HALF)           # t_SU;STA
        self.special.append(len(self.log))
        self.m_sda = 0                  # the START edge
        await self.tick(HALF)
        await self.pull_scl_low()       # SCL low: the first bit's setup

    async def stop(self):
        """STOP: SDA rises while SCL is high, then the bus idles high."""
        await self.tick(self.hd_dat)         # t_HD;DAT, then set up SDA low
        self.m_sda = 0
        await self.tick(HALF - self.hd_dat)
        await self.release_scl()
        await self.tick(HALF)
        self.special.append(len(self.log))
        self.m_sda = 1                  # the STOP edge
        await self.tick(HALF)

    async def write_bit(self, val):
        """Master transmits one bit. The SCL low phase is the master's own
        nominal one unless the target stretches it (asserted on the wire)."""
        await self.tick(self.hd_dat)    # hold SDA through the target's check
        self.m_sda = val
        await self.tick(HALF - self.hd_dat)
        await self.release_scl()
        await self.tick(HALF)
        await self.pull_scl_low()

    async def read_bit(self):
        """Master receives one bit: SDA released, sampled mid high."""
        await self.tick(self.hd_dat)
        self.m_sda = 1
        await self.tick(HALF - self.hd_dat)
        await self.release_scl()
        await self.tick(QUARTER)
        val = self.wire()[0]
        await self.tick(HALF - QUARTER)
        await self.pull_scl_low()
        return val

    async def write_byte(self, byte):
        for k in range(7, -1, -1):
            await self.write_bit((byte >> k) & 1)

    async def read_byte(self):
        v = 0
        for _ in range(8):
            v = (v << 1) | await self.read_bit()
        return v

    async def read_ack(self):
        """The 9th clock of a master-write: SDA released, the target drives.
        Returns (wire_sda, target_was_driving_it)."""
        await self.tick(self.hd_dat)
        self.m_sda = 1
        await self.tick(HALF - self.hd_dat)
        await self.release_scl()
        await self.tick(QUARTER)
        sda = self.wire()[0]
        driven = self.target_sda_low()
        await self.tick(HALF - QUARTER)
        self.marks['ack_fall'] = len(self.log)
        await self.pull_scl_low()
        return sda, driven

    async def send_ack(self, ack):
        """The 9th clock of a master-read: ACK (SDA low) or NACK (released)."""
        await self.tick(self.hd_dat)
        self.m_sda = 0 if ack else 1
        await self.tick(HALF - self.hd_dat)
        await self.release_scl()
        await self.tick(HALF)
        await self.pull_scl_low()
        await self.tick(self.hd_dat)
        self.m_sda = 1                  # a real master releases after the fall

    # ------------------------------------------------------- chip registers
    async def rx_count(self):
        """Engine 0's RX FIFO depth, without consuming anything.
        `+0xC` is RX_STATUS: head[7:0] at [15:8], count at [5:1], full at [0]
        (src/pe_top.v), decoded by harness_top.rx_count_from."""
        st = await self.host(eng_base(0) + 0xC, read=True)
        return rx_count_from(st)

    async def rx_bytes(self):
        """Drain engine 0's RX FIFO through the host SPI (0x1C status)."""
        st = await self.host(eng_base(0) + 0xC, read=True)
        n = rx_count_from(st)
        return [(await self.host(0x1A, read=True)) & 0xFF for _ in range(n)]

    async def tx_push(self, byte):
        await self.host(0x19, byte)


# ------------------------------------------------------------- wire checks
def scl_high_windows(log):
    out, i, n = [], 0, len(log)
    while i < n:
        if log[i][1]:
            j = i
            while j < n and log[j][1]:
                j += 1
            if j - i >= 8:
                out.append((i, j))
            i = j
        else:
            i += 1
    return out


def scl_low_run(log, idx):
    """Length of the SCL-low run at (or just after) capture index idx."""
    i = idx
    while i < len(log) and log[i][1]:
        i += 1
    j = i
    while j < len(log) and not log[j][1]:
        j += 1
    return j - i


def long_low_runs(log, threshold):
    out, i, n = [], 0, len(log)
    while i < n:
        if not log[i][1]:
            j = i
            while j < n and not log[j][1]:
                j += 1
            if j - i > threshold:
                out.append((i, j - i))
            i = j
        else:
            i += 1
    return out


def assert_sda_stable(log, special, guard=4):
    """(b) I2C's data-valid rule, checked on the wire: SDA may not move
    between an SCL rising edge and the following falling edge. START and STOP
    are the only legal exceptions, and they are the edges the master itself
    recorded in `special`."""
    windows = 0
    for start, end in scl_high_windows(log):
        windows += 1
        vals = {log[k][0] for k in range(start + guard, end - guard)}
        if len(vals) <= 1:
            continue
        if any(start - guard <= s <= end + guard for s in special):
            continue
        raise AssertionError(
            f"SDA moved inside an SCL high phase at capture {start}..{end} "
            f"(levels {sorted(vals)}): the target changed a data line while "
            f"the clock was high")
    assert windows >= 20, (
        f"only {windows} SCL high phases were captured; the transaction is "
        f"shorter than the test claims to check")
    return windows


def assert_sda_moves_only_in_scl_low(log, special, margin=4):
    """(b), event form. Every wire SDA transition that the master did not put
    at a recorded START/STOP edge must happen while SCL already reads low:
    that is the target half of t_HD;DAT reversed (a target may only change SDA
    in the low phase). The test is the level AT the transition index, because
    I2C permits a change on the falling edge itself (t_HD;DAT may be 0), so a
    SDA edge landing in the same capture as the SCL fall is legal; an edge one
    or more cycles *before* that fall is not."""
    checked = excused = 0
    for i in range(1, len(log)):
        if log[i][0] == log[i - 1][0]:
            continue
        if any(abs(i - s) <= margin for s in special):
            excused += 1
            continue
        if log[i][1]:
            raise AssertionError(
                f"SDA moved at capture {i} and SCL reads high there: a target "
                f"may only change SDA in the low phase "
                f"(log[max(0,i-3):i+2]={log[max(0, i - 3):i + 2]})")
        checked += 1
    assert checked >= 8, (
        f"only {checked} SDA transitions were checked ({excused} excused as "
        f"START/STOP); the scan is not exercising anything")
    # The excuses are the master's own START/STOP edges: a handful per
    # transaction, never a large share of the transcript.
    assert excused <= 2 * len(special), (
        f"{excused} SDA transitions were excused but only {len(special)} "
        f"START/STOP edges exist: the excuse is swallowing the check")
    return checked, excused


async def bring_up_target(dut, hd_dat=HD_DAT):
    sim = await bring_up(dut)
    m = I2CMaster(sim, hd_dat=hd_dat)
    # pe_top.v decodes a vpin below 5 on ui_in[] and refuses to drive it, so a
    # SDA/SCL pin map that names vpin 0..4 can never pull the bus down (that
    # is the live defect in programs/i2c_master.asm). Only 5..12 are uio pins.
    assert 5 <= SDA_VP < 13 and 5 <= SCL_VP < 13, (
        f"i2c_target.asm maps SDA/SCL to vpins {SDA_VP}/{SCL_VP}; the chip top "
        f"only drives vpins 5..12 (pe_top.v raw[]/uio rules)")
    await load_engine(sim, 0, "i2c_target", ext_uio=m.ext_uio())
    # both lines open-drain: "drive high" must be a release, never a pull-up
    await spi_xfer(sim, 0x0C, OD_MASK, ext_uio=m.ext_uio())
    pc = await spi_xfer(sim, 0x0C, read=True, ext_uio=m.ext_uio())
    assert (pc & OD_MASK) == OD_MASK, (
        f"PIN_CLASS reads {pc:#08x}: SDA/SCL are not open-drain and the bus "
        f"model would be a short circuit")
    await start_engine(sim, 0, ext_uio=m.ext_uio())
    return sim, m


# ------------------------------------------------------------------- tests
@cocotb.test()
async def test_target_address_ack_write_and_stop(dut):
    """(a) address decode with ACK/NACK over a near-miss sweep, (b) data-valid
    windows, (c) the STOP takes the target out of the receive loop."""
    dut._log.info("I2C target: address decode, ACK/NACK, write, STOP")
    sim, m = await bring_up_target(dut)

    # --- every foreign address must be NACKed and must queue nothing. The
    # sweep matters: one bad address only rules out "ACKs 0x53", not "ACKs
    # everything it is told", and a list that misses a bit rulings out nothing
    # at all -- flipping each address bit in turn is what pins the decode.
    for k, bad in enumerate(FOREIGN):
        for rw in (0, 1):            # a miss on the R/W bit alone is a miss
            addr = (bad << 1) | rw
            await m.start()
            await m.write_byte(addr)
            sda, driven = await m.read_ack()
            assert driven is False, (
                f"the target pulled SDA low on the ACK clock of address "
                f"0x{bad:02x} (byte 0x{addr:02x}); it may only drive ACK for "
                f"its own address 0x{ADDR7:02x}")
            assert sda == 1, (
                f"the ACK slot of foreign address 0x{bad:02x}/rw{rw} read "
                f"{sda}, want 1 (NACK)")
            await m.stop()
            await m.tick(6 * BP)    # let the write loop's STOP watchdog run
            assert await m.rx_count() == 0, (
                f"foreign address 0x{bad:02x}/rw{rw} (#{k}) still queued a "
                f"byte")

    # --- our address, then two bytes, each ACKed on its 9th clock
    await m.start()
    await m.write_byte(ADDR7 << 1)
    sda, driven = await m.read_ack()
    assert driven is True and sda == 0, (
        f"the target did not ACK its own address 0x{ADDR7:02x} (ACK slot "
        f"level {sda}, target driving {driven})")
    for b in (0xA5, 0x3C):
        await m.write_byte(b)
        sda, driven = await m.read_ack()
        assert driven is True and sda == 0, (
            f"the target did not ACK data byte 0x{b:02x}")
    await m.stop()
    await m.tick(6 * BP)

    assert await m.rx_count() == 2, (
        f"engine RX FIFO holds {await m.rx_count()} bytes after two written "
        f"bytes, want 2")
    got = await m.rx_bytes()
    assert got == [0xA5, 0x3C], (
        f"engine RX FIFO holds {[hex(x) for x in got]}, want {[hex(0xA5), hex(0x3C)]}")

    # --- (c) after the STOP the target must be back in the bus monitor:
    # nine clocks with SDA released and no START must not be acknowledged
    idle = [await m.read_bit() for _ in range(9)]
    await m.release_scl()
    assert idle == [1] * 9, (
        f"after the STOP the target still drove SDA on bare clocks ({idle}): "
        f"it never left the receive loop")
    assert await m.rx_count() == 0, "clocks after the STOP queued a byte"

    # ... and a fresh START must be decoded as an address again, not sampled as
    # the continuation of the byte the STOP interrupted.
    await m.start()
    await m.write_byte(ADDR7 << 1)
    sda, driven = await m.read_ack()
    assert driven is True and sda == 0, (
        "the target did not ACK its address after the STOP: it is not back in "
        "the bus monitor")
    await m.write_byte(0x5E)
    sda, driven = await m.read_ack()
    assert driven is True and sda == 0, "no ACK for the byte after the STOP"
    await m.stop()
    await m.tick(6 * BP)
    got = await m.rx_bytes()
    assert got == [0x5E], (
        f"the transaction after the STOP queued {[hex(x) for x in got]}, "
        f"want {[hex(0x5E)]} and nothing else")

    # --- (f, negative half) nothing in the write direction stretched: every
    # SCL low phase is the master's own nominal one. Without this, a target
    # that always stretches would make the read-direction stretch assert vacuous.
    stretches = long_low_runs(m.log, HALF + QUARTER)
    assert stretches == [], (
        f"the write direction stretched SCL {stretches} (capture index, "
        f"length); it should only stretch before it drives a byte")

    windows = assert_sda_stable(m.log, m.special)
    moved, excused = assert_sda_moves_only_in_scl_low(m.log, m.special)
    dut._log.info("stable across %d SCL high phases, %d SDA moves in SCL low "
                  "(%d at START/STOP)", windows, moved, excused)


@cocotb.test()
async def test_target_read_direction_and_stretch(dut):
    """(d) the master receives the queued bytes, and (f) the target holds SCL
    low well past the nominal low phase while it fetches them."""
    dut._log.info("I2C target: read direction, clock stretching")
    sim, m = await bring_up_target(dut)

    await m.tx_push(0x5A)
    await m.tx_push(0xC3)

    await m.start()
    await m.write_byte((ADDR7 << 1) | 1)
    sda, driven = await m.read_ack()
    assert driven is True and sda == 0, (
        "the target did not ACK its own read address")

    got = [await m.read_byte()]
    await m.send_ack(True)              # ACK: send another byte
    got.append(await m.read_byte())
    await m.send_ack(False)             # NACK: the master is done
    await m.stop()

    assert got == [0x5A, 0xC3], (
        f"the master read {[hex(b) for b in got]}, want "
        f"{[hex(0x5A), hex(0xC3)]}")

    # --- (f) the SCL low phase that follows the address ACK is stretched
    low = scl_low_run(m.log, m.marks['ack_fall'])
    assert low > HALF + QUARTER, (
        f"the SCL low phase after the address ACK lasted {low} cycles; "
        f"nominal is {HALF} and a stretch must exceed {HALF + QUARTER}")

    stretches = long_low_runs(m.log, HALF + QUARTER)
    assert len(stretches) == 2, (
        f"{len(stretches)} stretched low phases, want 2 (one before each byte "
        f"the target drives): {stretches}")

    windows = assert_sda_stable(m.log, m.special)
    moved, excused = assert_sda_moves_only_in_scl_low(m.log, m.special)
    dut._log.info("stretch %d cycles (nominal %d), stable across %d phases, "
                  "%d SDA moves in SCL low", low, HALF, windows, moved)


@cocotb.test()
async def test_target_repeated_start(dut):
    """(e) a repeated START, with no STOP in between, is decoded as a fresh
    address phase and the direction changes."""
    dut._log.info("I2C target: repeated START")
    sim, m = await bring_up_target(dut)

    await m.tx_push(0x99)

    await m.start()
    await m.write_byte(ADDR7 << 1)              # write direction
    sda, driven = await m.read_ack()
    assert driven is True and sda == 0, "no ACK for the write address"
    await m.write_byte(0x77)
    sda, driven = await m.read_ack()
    assert driven is True and sda == 0, "no ACK for the written byte"

    await m.start()                             # repeated START: no STOP
    await m.write_byte((0x53 << 1) | 1)         # foreign address, read
    sda, driven = await m.read_ack()
    assert driven is False and sda == 1, (
        "the target ACKed 0x53/R after a repeated START (ACK slot level "
        f"{sda}, driving {driven}): the second address phase is not really "
        "decoded, it is just staying in the first transaction's state")
    # exactly one byte may be queued: the one written before the repeated
    # START. The foreign address added nothing (and must not be drained here).
    n = await m.rx_count()
    assert n == 1, (
        f"engine RX holds {n} bytes after the foreign address that followed "
        f"the repeated START, want 1 (only the 0x77 written before it)")

    await m.start()                             # a second repeated START
    await m.write_byte((ADDR7 << 1) | 1)        # read direction
    sda, driven = await m.read_ack()
    assert driven is True and sda == 0, (
        "the target did not ACK the read address that followed the "
        "repeated STARTs: the address phase was not decoded again")

    got = await m.read_byte()
    await m.send_ack(False)
    await m.stop()

    assert got == 0x99, (
        f"the master read {got:#04x} over the repeated START, want 0x99")
    assert await m.rx_bytes() == [0x77], (
        "the byte written before the repeated START was not queued")

    windows = assert_sda_stable(m.log, m.special)
    moved, excused = assert_sda_moves_only_in_scl_low(m.log, m.special)
    dut._log.info("stable across %d SCL high phases, %d SDA moves in SCL low "
                  "(%d at START/STOP)", windows, moved, excused)


@cocotb.test()
async def test_target_stop_then_start_after_half_a_bit(dut):
    """(g) A STOP followed by a START half a bit later -- a polling master,
    well inside t_BUF -- must both end the transaction and start the next one.

    The target has no STOP decoder in the receive loop: it escapes the byte on
    a timeout, so the budget is what decides whether the next address phase is
    seen at all. With a 4-bit-period budget the monitor re-armed after the next
    address had already gone by and this transaction was lost in full."""
    dut._log.info("I2C target: STOP, half a bit, START")
    sim, m = await bring_up_target(dut)

    await m.start()
    await m.write_byte(ADDR7 << 1)
    sda, driven = await m.read_ack()
    assert driven is True and sda == 0, "no ACK for the write address"
    await m.write_byte(0x3C)
    sda, driven = await m.read_ack()
    assert driven is True and sda == 0, "no ACK for the first byte"
    await m.stop()
    await m.tick(HALF)                  # t_BUF = HALF: the bus is legal
    await m.start()                     # and here comes the next transaction
    await m.write_byte(ADDR7 << 1)

    sda, driven = await m.read_ack()
    assert driven is True and sda == 0, (
        f"the target did not ACK its address after STOP+{HALF} cycles+START "
        f"(slot {sda}, driving {driven}): it was still timing out the previous "
        f"byte, so the whole next transaction was consumed")

    await m.write_byte(0x6D)
    sda, driven = await m.read_ack()
    assert driven is True and sda == 0, "no ACK for the byte after the STOP"
    await m.stop()
    await m.tick(2 * BP)

    got = await m.rx_bytes()
    assert got == [0x3C, 0x6D], (
        f"engine RX holds {[hex(x) for x in got]}, want "
        f"{[hex(0x3C), hex(0x6D)]}: the transaction after the STOP was lost")

    windows = assert_sda_stable(m.log, m.special)
    moved, excused = assert_sda_moves_only_in_scl_low(m.log, m.special)
    dut._log.info("STOP->START across %d cycles recovered: %d high phases "
                  "stable, %d SDA moves in SCL low", HALF, windows, moved)


@cocotb.test()
async def test_target_read_with_empty_tx_fifo(dut):
    """(h) A master read with nothing queued must not park the bus. The target
    holds SCL low while it fetches the byte, so an empty TX FIFO has to abandon
    the read and release the lines; stalling inside the stretch would leave SCL
    low for ever (until some future host write) with the bus dead."""
    dut._log.info("I2C target: read with an empty TX FIFO")
    sim, m = await bring_up_target(dut)
    assert await m.rx_count() == 0, "the RX FIFO should start empty"

    await m.start()
    await m.write_byte((ADDR7 << 1) | 1)
    sda, driven = await m.read_ack()
    assert driven is True and sda == 0, (
        "the target did not ACK its own read address")
    # read_ack() leaves the ACK pull-down on SDA and the target enters its
    # stretch a few cycles after the ACK fall, so hand the clock back and time
    # how long the wire takes to be genuinely released (8 consecutive high
    # cycles: a one-cycle gap before the target pulls SCL down is not a
    # release, it is the race this test exists to not be fooled by).
    m.m_scl = 1                     # release the master's pull-down
    held = run = 0
    for held in range(1, 4 * BP):
        await m.tick()
        run = run + 1 if m.wire()[1] else 0
        if run >= 8:
            break
    else:
        raise AssertionError(
            f"SCL never came back up in {4 * BP} cycles after a read with an "
            f"empty TX FIFO (uio_oe={m.sim.uio_oe:#04x} uio_out="
            f"{m.sim.uio_out:#04x}): the target is stalled inside the stretch "
            f"and the bus is parked until a host write arrives")
    assert held <= BP, (
        f"the target held SCL low for {held} cycles after a read with an "
        f"empty TX FIFO (limit one bit period): it is stretching, not "
        f"aborting")
    assert m.wire() == (1, 1), (
        f"the bus is not released after the empty-FIFO read: wire={m.wire()} "
        f"uio_oe={m.sim.uio_oe:#04x} uio_out={m.sim.uio_out:#04x}")
    assert await m.rx_count() == 0, "the aborted read queued a byte"

    # ... and the bus is usable afterwards: queue a byte and read it.
    await m.tx_push(0xE7)
    await m.start()
    await m.write_byte((ADDR7 << 1) | 1)
    sda, driven = await m.read_ack()
    assert driven is True and sda == 0, (
        "no ACK for the read address after the empty-FIFO abort: the target "
        "is not back in the bus monitor")
    got = await m.read_byte()
    await m.send_ack(False)
    await m.stop()

    assert got == 0xE7, (
        f"the master read {got:#04x} after the empty-FIFO abort, want 0xe7")
    assert await m.rx_count() == 0, "the read direction queued a byte"
    dut._log.info("SCL returned in %d cycles; the byte queued afterwards read "
                  "back as 0x%02x", held, got)


@cocotb.test()
async def test_target_sda_hold_zero(dut):
    """(i) t_HD;DAT = 0 -- the standard's minimum, and exactly what a master
    that changes SDA on the SCL falling edge does. The target samples SDA a few
    cycles *after* the fall, so this measures the demand the program's
    structure makes of its peer, and pins it: the byte is lost, and the target
    recovers by itself rather than parking the bus."""
    dut._log.info("I2C target: t_HD;DAT = 0")
    sim, m = await bring_up_target(dut, hd_dat=0)
    assert m.hd_dat == 0, "the BFM ignored hd_dat=0"

    await m.start()
    await m.write_byte(ADDR7 << 1)
    addr_sda, addr_driven = await m.read_ack()
    await m.write_byte(0xA5)            # alternating bits: SDA moves every clock
    bad_sda, bad_driven = await m.read_ack()

    # MEASURED (6 cycles is the smallest hold that works, see docs/I2C_ROLES.md):
    # with no hold at all the target's post-fall SDA compare sees the next bit
    # and reads it as a START/STOP, so it abandons the byte.
    assert not (bad_driven is True and bad_sda == 0), (
        f"t_HD;DAT = 0 was ACKed (slot {bad_sda}, driving {bad_driven}): the "
        f"target now tolerates a master that changes SDA on the falling edge. "
        f"That is an improvement, but this test is the pin for the requirement "
        f"stated in docs/I2C_ROLES.md -- measure the new threshold and update "
        f"both the doc and this assertion together")
    assert await m.rx_count() == 0, (
        "the byte sent with t_HD;DAT = 0 was queued anyway: the assertion "
        "above did not describe a real loss")

    # ... and the target recovers: a normal transaction works afterwards. The
    # 16-bit-period watchdogs are what release the bus, so let them run.
    await m.pull_scl_low()
    await m.stop()
    await m.tick(20 * BP)
    m.hd_dat = HD_DAT
    await m.tx_push(0x81)
    await m.start()
    await m.write_byte(ADDR7 << 1)
    sda, driven = await m.read_ack()
    assert driven is True and sda == 0, (
        f"the target did not ACK its address after the t_HD;DAT = 0 abuse "
        f"(slot {sda}, driving {driven}): the abort is not self-recovering")
    await m.write_byte(0x4B)
    sda, driven = await m.read_ack()
    assert driven is True and sda == 0, "no ACK for the recovery byte"
    await m.stop()
    await m.tick(2 * BP)
    got = await m.rx_bytes()
    assert got == [0x4B], f"engine RX holds {[hex(x) for x in got]}, want 0x4b"

    dut._log.info("t_HD;DAT = 0 lost the byte (address ACK slot %d/%s, data "
                  "ACK slot %d/%s) and the target recovered; the measured "
                  "minimum hold is 6 cycles (100 ns at 60 MHz)",
                  addr_sda, addr_driven, bad_sda, bad_driven)
