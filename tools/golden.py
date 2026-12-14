#!/usr/bin/env python3
"""
pe_golden — cycle-accurate golden model of the protocol engine
(docs/ISA.md, week-2 increments 2a+2b).

Mirrors src/pe_engine.v exactly:
  - FETCH -> EXEC (>=1) -> ...; side-set at the EXEC posedge
  - timed delays are ISSUE-TO-ISSUE, D = (IMM*BIT_PERIOD)>>1, wait counts
    D-2; delays are quantized in half-bit units
  - SHIFT (auto-clock off): first bit AT issue; bit k at issue+k*BP;
    completion at issue+CNT*BP; an owed stuff bit is drained before
    completion; Manchester TX drives its second half at the mid tick
  - SHIFT (auto-clock on): 2a half-tick machinery, with optional stretch
    wait on the mid sample. Clock phasing follows CODEC_CFG[10]=CPOL /
    [11]=CPHA: SCK idles at CPOL, the leading edge is the first edge away
    from idle; CPHA=0 launches data on the trailing edge and samples on
    the leading one (SPI mode 0 at CPOL=0), CPHA=1 swaps the two actions
  - NRZI decode (no transition = 1); USB/CAN destuff; DPLL re-anchors the
    sample to edge + half bit on any input edge during receive shifts
  - serial CRC (MSB-first, non-reflected), fed on data bits only;
    CRC_OP reset / append (through codec+stuffer, no feed) / verify vs
    residue / feed toggle
Caller/task split (F9/F10/F12 lessons): the CALLER sources a TX bit and
owns the source advance and bit_cnt; tx_bit_path owns pend/codec/feed;
rx_sample owns decode/destuff/funnel/feed. State updates at ONE site.
"""

from collections import deque

# states
FETCH, EXEC, WAIT_DLY, WAIT_COND, SHIFT, POP_WAIT, HALTED, WAIT_FLAG, \
    STRETCH, FETCH2 = range(10)

# opcodes
OP_NOP_DLY = 0x0
OP_WAIT_COND = 0x1
OP_SET_PINS = 0x2
OP_SHIFT_OUT = 0x3
OP_SHIFT_IN = 0x4
OP_SHIFT_IO = 0x5
OP_SHIFT_IMM = 0x6
OP_POP_TX = 0x7
OP_PUSH_RX = 0x8
OP_CRC_OP = 0x9
OP_MATCH = 0xA
OP_LOAD_CNT = 0xB
OP_DEC_JNZ = 0xC
OP_BR_BIT = 0xD
OP_FLAG_SYNC = 0xE
OP_HALT_IRQ = 0xF

# conditions
C_ALWAYS, C_NEVER = 0x00, 0x01
C_DATA_IN_1, C_DATA_IN_0 = 0x02, 0x03
C_DATA_RISE, C_DATA_FALL = 0x04, 0x05
C_CLK_IN_1, C_CLK_IN_0 = 0x06, 0x07
C_CLK_RISE, C_CLK_FALL = 0x08, 0x09
C_AUX_IN_1, C_AUX_IN_0 = 0x0A, 0x0B
C_AUX_RISE, C_AUX_FALL = 0x0C, 0x0D
C_USB_SE0 = 0x0E
C_TX_EMPTY, C_TX_NOT_EMPTY = 0x0F, 0x10
C_RX_FULL, C_RX_NOT_FULL = 0x11, 0x12
C_CRC_OK, C_STUFF_ERR = 0x13, 0x14
C_TIMER_EXPIRED = 0x15

# side-set bits
SS_DATA, SS_CLK, SS_AUX, SS_REBASE = 0, 2, 4, 6

STUFF_OFF, STUFF_USB, STUFF_CAN = 0, 1, 2
CODEC_NRZ, CODEC_NRZI, CODEC_MAN = 0, 1, 2


class EngineModel:
    def __init__(self, prog, bit_period, in_map, fifo_depth=16,
                 prog_depth=None, codec=0,
                 crc_poly=0, crc_ctrl=0, crc_resid=0, match=0xFF00):
        self.prog = list(prog) + [0] * (max(0, (prog_depth or 0) - len(prog)))
        self.bp = bit_period
        self.half = (bit_period + 1) >> 1
        self.codec = codec
        self.din = in_map.get("DIN", 31)
        self.cin = in_map.get("CIN", 31)
        self.ain = in_map.get("AIN", 31)

        self.match_pat  = match & 0xFF
        self.match_mask = (match >> 8) & 0xFF
        self.crc_poly = crc_poly
        w = crc_ctrl & 0x3F
        self.crc_w = 1 if w == 0 else min(w, 16)
        self.crc_ctrl = (crc_ctrl & ~0x3F) | self.crc_w
        self.crc_mask = 0xFFFF if self.crc_w >= 16 else (1 << self.crc_w) - 1
        self.crc_resid = crc_resid

        self.pc = 0
        self.now = 0
        self.ts = 0
        self.state = FETCH
        self.instr = 0
        self.osr = 0
        self.isr = 0
        self.loop_cnt = 0
        self.bit_cnt = 0
        self.tx_cnt = 0
        self.bit_dly = 0
        self.second_half = False
        self.mid_dly = 0
        self.mid_active = False
        self.wd_cnt = 0
        self.wd_active = False
        self.dly_cnt = 0

        self.drv = {"data": (0, 0), "clk": (0, 0), "aux": (0, 0)}

        # codec / stuffer / dpll / crc state
        self.tx_rle = 0
        self.rx_rle = 0
        self.tx_last = 0
        self.edge_seen = False    # D+ transition since the last NRZI sample
        self.rx_prev_dec = 0      # last decoded bit (CAN bookkeeping)
        self.tx_stuff_pend = False
        self.man_bit = 0
        self.crc = 0
        self.crc_app = False
        self.crc_ok = False

        # W3 chaining / SHIFT_IMM source
        self.imm_sh = 0
        self.imm_active = False
        self.chain_instr = 0
        self.chain_valid = False

        self.flags = [0] * 8

        self.tx = deque()
        self.rx = deque()
        self.rx_log = []
        self.fifo_depth = fifo_depth

        self.rx_push = False
        self.rx_byte = 0
        self.irq = False
        self.tx_popped = False
        self.consumed_data = False

        self.running = False
        self.sticky_timeout = False
        self.sticky_rxovr = False
        self.sticky_config = False
        self.sticky_stuff = False
        self.sticky_crcerr = False

    # ------------------------------------------------------------------ host
    def start(self):
        self.running = True
        self.state = FETCH
        self.pc = 0
        # stream state resets with the program (F13 lesson)
        self.tx_rle = 0
        self.rx_rle = 0
        self.tx_stuff_pend = False
        self.rx_prev_dec = 0
        self.crc_app = False
        self.imm_active = False
        self.chain_valid = False

    def stop(self):
        self.running = False
        self.release_pins()

    def release_pins(self):
        for k in self.drv:
            lvl, _ = self.drv[k]
            self.drv[k] = (lvl, 0)

    def push_tx(self, byte):
        if len(self.tx) < self.fifo_depth:
            self.tx.append(byte)
            return True
        return False

    # ------------------------------------------------------------- properties
    @property
    def cd_codec(self):
        return self.codec & 3

    @property
    def cd_stuff(self):
        return (self.codec >> 2) & 3

    @property
    def cd_msb(self):
        return (self.codec >> 4) & 1

    @property
    def cd_dpll(self):
        return (self.codec >> 5) & 1

    @property
    def cd_autock(self):
        return (self.codec >> 6) & 3 != 0

    @property
    def cd_stretch(self):
        return (self.codec >> 8) & 1

    @property
    def cd_chain(self):
        return (self.codec >> 9) & 1

    @property
    def cd_cpol(self):
        """SCK idle level (CODEC_CFG[10])."""
        return (self.codec >> 10) & 1

    @property
    def cd_cpha(self):
        """CPHA (CODEC_CFG[11]): 1 = sample on the trailing edge."""
        return (self.codec >> 11) & 1

    @property
    def sck_idle(self):
        return self.cd_cpol

    @property
    def stuff_thr(self):
        return {STUFF_USB: 6, STUFF_CAN: 5}.get(self.cd_stuff, 7)

    @property
    def crc_en(self):
        return (self.crc_ctrl >> 7) & 1

    def _sh_tx(self, op):
        return op in (OP_SHIFT_OUT, OP_SHIFT_IO, OP_SHIFT_IMM) or self.crc_app

    def _sh_rx(self, op):
        return op in (OP_SHIFT_IN, OP_SHIFT_IO)

    # ------------------------------------------------------------- bit paths
    def _crc_step(self, c, b):
        top = (c >> (self.crc_w - 1)) & 1
        return ((c << 1) & self.crc_mask) ^ (self.crc_poly if (top ^ b) else 0)

    def tx_bit_path(self, logical):
        """Drive one logical bit through codec+stuffer (caller owns the
        source advance and bit_cnt)."""
        if self.tx_stuff_pend:
            drive = 0 if self.cd_stuff == STUFF_USB else (1 - self.tx_last)
            self.tx_stuff_pend = False
            if self.cd_stuff == STUFF_USB:
                self.tx_rle = 0
            else:
                self.tx_rle = 1
                self.tx_last = drive
            self.consumed_data = False
        else:
            drive = logical
            self.consumed_data = True
            if self.crc_en and not self.crc_app:
                self.crc = self._crc_step(self.crc, logical)
            if self.cd_stuff == STUFF_USB:
                if logical:
                    self.tx_rle += 1
                    if self.tx_rle >= self.stuff_thr:
                        self.tx_stuff_pend = True
                else:
                    self.tx_rle = 0
                self.tx_last = logical
            elif self.cd_stuff == STUFF_CAN:
                if logical == self.tx_last:
                    self.tx_rle += 1
                    if self.tx_rle >= self.stuff_thr:
                        self.tx_stuff_pend = True
                else:
                    self.tx_rle = 1
                self.tx_last = logical

        # line codec
        codec = self.cd_codec
        if codec == CODEC_NRZ:
            self.drv["data"] = (drive, 1)
        elif codec == CODEC_NRZI:
            if not drive:
                lvl, _ = self.drv["data"]
                self.drv["data"] = (lvl ^ 1, 1)
            else:
                lvl, _ = self.drv["data"]
                self.drv["data"] = (lvl, 1)     # hold: line stays driven
            self.man_bit = drive
        elif codec == CODEC_MAN:
            self.drv["data"] = (drive ^ 1, 1)   # first half
            self.man_bit = drive                # second half at the mid tick

    def rx_sample_path(self, level):
        """Decode one sample through codec+destuffer; funnel/feed on data
        bits; the caller owns bit_cnt. NRZI decode is transition-based
        (edge_seen tracked continuously — gap-proof)."""
        if self.cd_codec == CODEC_NRZI:
            decoded = 0 if self.edge_seen else 1
            self.edge_seen = False
            self._nrzi_sampled = True
        else:
            decoded = level

        if self.cd_stuff == STUFF_USB and self.rx_rle >= self.stuff_thr:
            if decoded != 0:
                self.sticky_stuff = True
            self.rx_rle = 0
            self.consumed_data = False
        elif self.cd_stuff == STUFF_CAN and self.rx_rle >= self.stuff_thr:
            if decoded == self.rx_prev_dec:
                self.sticky_stuff = True
            self.rx_rle = 1
            self.consumed_data = False
        else:
            self._rx_funnel(decoded)
            if self.crc_en:
                self.crc = self._crc_step(self.crc, decoded)
            self.consumed_data = True
            if self.cd_stuff == STUFF_USB:
                self.rx_rle = self.rx_rle + 1 if decoded else 0
            elif self.cd_stuff == STUFF_CAN:
                self.rx_rle = self.rx_rle + 1 if decoded == self.rx_prev_dec else 1
        self.rx_prev_dec = decoded

    def _rx_funnel(self, bit):
        if self.cd_msb:
            self.isr = ((self.isr << 1) | bit) & 0xFFFFFFFF
        else:
            # LSB-first funnel: first received bit ends in isr[0]
            self.isr = (self.isr >> 1) | (bit << 7)

    def _tx_osr(self):
        """Read the next OSR bit (caller advances on consumed_data)."""
        return (self.osr >> 31) & 1 if self.cd_msb else self.osr & 1

    def _tx_osr_advance(self):
        if self.cd_msb:
            self.osr = (self.osr << 1) & 0xFFFFFFFF
        else:
            self.osr = self.osr >> 1

    # ------------------------------------------------------------- internals
    def _fields(self, w):
        return ((w >> 28) & 0xF, (w >> 23) & 0x1F, (w >> 15) & 0xFF,
                (w >> 7) & 0xFF, w & 0x7F)

    def _apply_sideset(self, ss):
        def act(slot, bits):
            a = (ss >> bits) & 0x3
            lvl, oe = self.drv[slot]
            if a == 0b00:
                return lvl, oe
            if bits == SS_AUX and a == 0b11:      # Z: release
                return lvl, 0
            if a == 0b01:
                return 0, 1
            if a == 0b10:
                return 1, 1
            return (lvl ^ 1), 1                   # TOG

        self.drv["data"] = act("data", SS_DATA)
        self.drv["clk"] = act("clk", SS_CLK)
        self.drv["aux"] = act("aux", SS_AUX)
        if (ss >> SS_REBASE) & 1:
            self.ts = self.now

    def _eval_cond(self, cond, pins):
        level, rise, fall = pins  # 19-bit masks

        def bit(mask, idx):
            return (mask >> idx) & 1 if idx < 19 else 0

        if cond == C_ALWAYS:
            return True
        if cond == C_NEVER:
            return False
        if cond == C_DATA_IN_1:
            return bit(level, self.din) == 1
        if cond == C_DATA_IN_0:
            return bit(level, self.din) == 0
        if cond == C_DATA_RISE:
            return bit(rise, self.din) == 1
        if cond == C_DATA_FALL:
            return bit(fall, self.din) == 1
        if cond == C_CLK_IN_1:
            return bit(level, self.cin) == 1
        if cond == C_CLK_IN_0:
            return bit(level, self.cin) == 0
        if cond == C_CLK_RISE:
            return bit(rise, self.cin) == 1
        if cond == C_CLK_FALL:
            return bit(fall, self.cin) == 1
        if cond == C_AUX_IN_1:
            return bit(level, self.ain) == 1
        if cond == C_AUX_IN_0:
            return bit(level, self.ain) == 0
        if cond == C_AUX_RISE:
            return bit(rise, self.ain) == 1
        if cond == C_AUX_FALL:
            return bit(fall, self.ain) == 1
        if cond == C_USB_SE0:
            return bit(level, self.din) == 0 and bit(level, self.cin) == 0
        if cond == C_TX_EMPTY:
            return len(self.tx) == 0
        if cond == C_TX_NOT_EMPTY:
            return len(self.tx) != 0
        if cond == C_RX_FULL:
            return len(self.rx) >= self.fifo_depth
        if cond == C_RX_NOT_FULL:
            return len(self.rx) < self.fifo_depth
        if cond == C_CRC_OK:
            return self.crc_ok
        if cond == C_STUFF_ERR:
            return self.sticky_stuff
        if cond == C_TIMER_EXPIRED:
            return self.dly_cnt == 0
        return False

    def _timed_delay(self, imm):
        return (imm * self.bp) >> 1

    # -------------------------------------------------------------- step
    def step(self, vpin_level, vpin_rise, vpin_fall,
             host_tx_push=False, host_tx_byte=0, host_rx_pop=False):
        pins = (vpin_level, vpin_rise, vpin_fall)
        self.rx_push = False
        self.irq = False
        self.tx_popped = False
        self.consumed_data = False

        if self.running:
            self._core(pins)

        if host_tx_push and len(self.tx) < self.fifo_depth:
            self.tx.append(host_tx_byte)
        if host_rx_pop and self.rx:
            self.rx.popleft()

    def _shift_complete(self, pins):
        op, cond, target, imm, ss = self._fields(self.instr)
        if self.cd_chain and self.chain_valid:
            # hand over at the completion tick: no FETCH/EXEC gap
            self.instr = self.chain_instr
            if self.cd_autock:
                self._start_chained_ac_shift()
            else:
                self._start_chained_shift(pins)
            return
        self.pc = target if self._eval_cond(cond, pins) else (self.pc + 1)
        self.state = FETCH
        self.crc_app = False
        self.imm_active = False

    def _chain_ok(self, w):
        op = (w >> 28) & 0xF
        imm = (w >> 7) & 0xFF
        if self.cd_autock:
            # auto-clock: only a SHIFT_* successor. A CRC_OP append has no
            # auto-clock form, so chaining into one would invent a phase.
            return op in (OP_SHIFT_OUT, OP_SHIFT_IN, OP_SHIFT_IO,
                          OP_SHIFT_IMM)
        return (op in (OP_SHIFT_OUT, OP_SHIFT_IN, OP_SHIFT_IO, OP_SHIFT_IMM)
                or (op == OP_CRC_OP and (imm & 3) == 1))

    def _prefetch_chain(self):
        nxt = self.prog[self.pc + 1] if self.pc + 1 < len(self.prog) else 0
        self.chain_instr = nxt
        self.chain_valid = self.cd_chain and self._chain_ok(nxt)

    def _start_chained_ac_shift(self):
        """Auto-clock hand-over at the completion tick (CODEC_CFG[9]).

        Mirrors ac_chain_handover in pe_engine.v: the successor's first bit
        lands on this tick, the half-bit grid runs on, and a TX successor is
        re-armed from the TX FIFO (the previous byte consumed the OSR, and a
        POP_TX in between would be the fetch gap the chain exists to remove).
        """
        op, cond, target, imm, ss = self._fields(self.instr)
        c_tx = op in (OP_SHIFT_OUT, OP_SHIFT_IO, OP_SHIFT_IMM)
        c_fifo = op in (OP_SHIFT_OUT, OP_SHIFT_IO)

        self.crc_app = False
        self.imm_active = False

        if op == OP_SHIFT_IMM:
            cnt = 8
            src = ((imm << 24) & 0xFFFFFFFF) if self.cd_msb else imm
        else:
            cnt = imm if imm != 0 else 32
            if c_fifo and self.tx:
                byte = self.tx.popleft()
                self.tx_popped = True
                src = (byte << 24) if self.cd_msb else byte
            else:
                src = self.osr

        if c_tx:
            if not self.cd_cpha:
                # CPHA=0: bit 0 is launched here (the trailing edge of the
                # previous byte's last cell)
                bit = (src >> 31) & 1 if self.cd_msb else src & 1
                self.drv["data"] = (bit, 1)
                self.osr = ((src << 1) & 0xFFFFFFFF) if self.cd_msb \
                    else (src >> 1)
            else:
                # CPHA=1: the leading edge launches; the OSR keeps bit 0
                lvl, _ = self.drv["data"]
                self.drv["data"] = (lvl, 1)
                self.osr = src

        self.bit_cnt = cnt
        self.tx_cnt = (cnt - (0 if self.cd_cpha else 1)) if c_tx else 0
        self.second_half = True          # the next tick is the leading edge
        self.bit_dly = self.half
        self.state = SHIFT
        self.pc += 1
        self._prefetch_chain()

    def _start_chained_shift(self, pins):
        op, cond, target, imm, ss = self._fields(self.instr)
        cnt = imm if imm != 0 else 32
        level = (pins[0] >> self.din) & 1 if self.din < 19 else 0

        if op == OP_SHIFT_IMM:
            self.imm_sh = imm
            self.imm_active = True
            self.crc_app = False
            self.tx_bit_path((imm >> 7) & 1 if self.cd_msb else imm & 1)
            if self.consumed_data:
                self.imm_sh = (((imm << 1) & 0xFF) if self.cd_msb
                               else (imm >> 1))
                self.bit_cnt = 7
            else:
                self.bit_cnt = 8
        elif op == OP_CRC_OP:
            self.imm_active = False
            self.crc_app = True
            self.tx_bit_path((self.crc >> (self.crc_w - 1)) & 1)
            if self.consumed_data:
                self.crc = (self.crc << 1) & self.crc_mask
                self.bit_cnt = self.crc_w - 1
            else:
                self.bit_cnt = self.crc_w
        elif op == OP_SHIFT_IN:
            self.imm_active = False
            self.crc_app = False
            self.rx_sample_path(level)
            self.bit_cnt = cnt - (1 if self.consumed_data else 0)
        else:
            self.imm_active = False
            self.crc_app = False
            self.tx_bit_path(self._tx_osr())
            if self.consumed_data:
                self._tx_osr_advance()
            if op == OP_SHIFT_IO:
                self.rx_sample_path(level)
            self.bit_cnt = cnt - (1 if self.consumed_data else 0)

        self.mid_active = (self.cd_codec == CODEC_MAN) and op != OP_SHIFT_IN
        self.mid_dly = self.half
        self.bit_dly = self.bp
        self.state = SHIFT
        self.pc += 1
        self._prefetch_chain()

    def _core(self, pins):
        self.now = (self.now + 1) & 0xFFFF
        edge_now = bool(pins[1]) or bool(pins[2])
        self._nrzi_sampled = False
        self._step_state(pins)
        # continuous transition tracking, mirroring the RTL's nonblocking
        # order: a sample's clear in the same cycle wins over this set
        if edge_now and not self._nrzi_sampled:
            self.edge_seen = True

    def _step_state(self, pins):
        op, cond, target, imm, ss = self._fields(self.instr)
        level = pins[0]

        if self.state == FETCH:
            # SRAM store: the fetch is a two-stage pipeline (S_FETCH issues
            # the read, S_FETCH2 latches it), matching pe_engine.v.
            self.state = FETCH2
            return

        if self.state == FETCH2:
            self.instr = self.prog[self.pc] if self.pc < len(self.prog) else 0
            self.state = EXEC
            return

        if self.state == EXEC:
            self._apply_sideset(ss)

            if op == OP_NOP_DLY:
                d = self._timed_delay(imm) if cond == C_TIMER_EXPIRED else imm
                if d <= 2:
                    self.pc = target if self._eval_cond(cond, pins) else (self.pc + 1)
                    self.state = FETCH
                else:
                    self.dly_cnt = d - 2
                    self.state = WAIT_DLY
                return

            if op == OP_WAIT_COND:
                self.wd_cnt = self._timed_delay(imm)
                self.wd_active = imm != 0
                if cond == C_TIMER_EXPIRED:
                    self.dly_cnt = self._timed_delay(imm)
                    self.state = WAIT_DLY
                else:
                    self.state = WAIT_COND
                return

            if op == OP_SET_PINS:
                self.drv["data"] = (imm & 0x01, (imm >> 1) & 0x1)
                self.drv["clk"] = ((imm >> 2) & 0x1, (imm >> 3) & 0x1)
                self.drv["aux"] = ((imm >> 4) & 0x1, (imm >> 5) & 0x1)
                self.pc = target if self._eval_cond(cond, pins) else (self.pc + 1)
                self.state = FETCH
                return

            if op in (OP_SHIFT_OUT, OP_SHIFT_IN, OP_SHIFT_IO):
                cnt = imm if imm != 0 else 32
                if self.cd_autock:
                    self.imm_active = False
                    self._prefetch_chain()
                    self.bit_cnt = cnt
                    # CPHA=0 launched bit 0 at the issue tick and still owes
                    # CNT-1 launches; CPHA=1 launches all of them at the
                    # leading edges.
                    self.tx_cnt = (cnt - (0 if self.cd_cpha else 1)) \
                        if self._sh_tx(op) else 0
                    self.second_half = True
                    self.bit_dly = self.half
                    if self._sh_tx(op):
                        if not self.cd_cpha:
                            bit = self._tx_osr()
                            self.drv["data"] = (bit, 1)
                            self._tx_osr_advance()
                        else:
                            # hold DATA: the leading edge launches bit 0
                            lvl, _ = self.drv["data"]
                            self.drv["data"] = (lvl, 1)
                    self.drv["clk"] = (self.sck_idle, 1)
                    self.state = SHIFT
                else:
                    self.imm_active = False
                    if self._sh_tx(op) and not self.crc_app:
                        self.tx_bit_path(self._tx_osr())
                        if self.consumed_data:
                            self._tx_osr_advance()
                    if self._sh_rx(op):
                        self.rx_sample_path((level >> self.din) & 1
                                            if self.din < 19 else 0)
                    # decrement only on consumed DATA bits: a discarded
                    # stuffed sample extends the shift instead of counting
                    if self.consumed_data:
                        self.bit_cnt = cnt - 1
                    else:
                        self.bit_cnt = cnt
                    self._prefetch_chain()
                    if self.bit_cnt == 0:
                        self._shift_complete(pins)
                    else:
                        self.bit_dly = self.bp
                        self.mid_active = (self.cd_codec == CODEC_MAN) \
                            and self._sh_tx(op)
                        self.mid_dly = self.half
                        self.state = SHIFT
                return

            if op == OP_SHIFT_IMM:
                if self.cd_autock:
                    # auto-clock (NRZ): first bit at issue, clock pulses
                    self.imm_active = False
                    self._prefetch_chain()
                    if not self.cd_cpha:
                        if self.cd_msb:
                            self.drv["data"] = ((imm >> 7) & 1, 1)
                            self.osr = (imm & 0x7F) << 25
                        else:
                            self.drv["data"] = (imm & 1, 1)
                            self.osr = imm >> 1
                    else:
                        # CPHA=1: the leading edge launches bit 7/0
                        lvl, _ = self.drv["data"]
                        self.drv["data"] = (lvl, 1)
                        self.osr = ((imm << 24) & 0xFFFFFFFF) if self.cd_msb \
                            else imm
                    self.bit_cnt = 8
                    self.tx_cnt = 8 if self.cd_cpha else 7
                    self.second_half = True
                    self.bit_dly = self.half
                    self.drv["clk"] = (self.sck_idle, 1)
                    self.state = SHIFT
                    return
                # W1 path: imm_sh sources all 8 bits; the OSR survives
                self.imm_sh = imm
                self.imm_active = True
                self.tx_bit_path((imm >> 7) & 1 if self.cd_msb else imm & 1)
                if self.consumed_data:
                    self.imm_sh = (((imm << 1) & 0xFF) if self.cd_msb
                                   else (imm >> 1))
                    self.bit_cnt = 7
                else:
                    self.bit_cnt = 8
                self._prefetch_chain()
                if self.bit_cnt == 0:
                    self._shift_complete(pins)
                else:
                    self.bit_dly = self.bp
                    self.mid_active = (self.cd_codec == CODEC_MAN)
                    self.mid_dly = self.half
                    self.state = SHIFT
                return

            if op == OP_CRC_OP:
                sel = imm & 3
                if sel == 0:
                    self.crc = self.crc_mask if (self.crc_ctrl >> 6) & 1 else 0
                    self.pc = target if self._eval_cond(cond, pins) else (self.pc + 1)
                    self.state = FETCH
                elif sel == 1:
                    # append: LFSR MSB-first through codec+stuffer
                    self.crc_app = True
                    self.imm_active = False
                    self._prefetch_chain()
                    self.tx_bit_path((self.crc >> (self.crc_w - 1)) & 1)
                    if self.consumed_data:
                        self.crc = (self.crc << 1) & self.crc_mask
                    self.bit_cnt = (self.crc_w - 1) if self.consumed_data \
                        else self.crc_w
                    if self.bit_cnt == 0:
                        self.crc_app = False
                        self._shift_complete(pins)
                    else:
                        self.bit_dly = self.bp
                        self.mid_active = (self.cd_codec == CODEC_MAN)
                        self.mid_dly = self.half
                        self.state = SHIFT
                elif sel == 2:
                    ok = (self.crc & self.crc_mask) == \
                        (self.crc_resid & self.crc_mask)
                    self.crc_ok = ok
                    if not ok:
                        self.sticky_crcerr = True
                    self.pc = target if self._eval_cond(cond, pins) else (self.pc + 1)
                    self.state = FETCH
                else:
                    self.crc_ctrl ^= 1 << 7
                    self.pc = target if self._eval_cond(cond, pins) else (self.pc + 1)
                    self.state = FETCH
                return

            if op == OP_POP_TX:
                if self.tx:
                    if self.cd_msb:
                        self.osr = self.tx.popleft() << 24
                    else:
                        self.osr = self.tx.popleft()
                    self.tx_popped = True
                    self.pc = target if self._eval_cond(cond, pins) else (self.pc + 1)
                    self.state = FETCH
                elif imm != 0:
                    self.pc = target
                    self.state = FETCH
                else:
                    self.state = POP_WAIT
                return

            if op == OP_PUSH_RX:
                # IMM[1:0] selects the ISR byte lane (default 0)
                lane = imm & 3
                byte = (self.isr >> (8 * lane)) & 0xFF
                if len(self.rx) < self.fifo_depth:
                    self.rx.append(byte)
                else:
                    self.sticky_rxovr = True
                self.rx_push = True
                self.rx_byte = byte
                self.rx_log.append(byte)
                self.pc = target if self._eval_cond(cond, pins) else (self.pc + 1)
                self.state = FETCH
                return

            if op == OP_MATCH:
                # Masked 8-bit compare against the configured pattern.  imm[0]
                # selects ISR[7:0] (0, received) or OSR[7:0] (1, sent).  The
                # comparison is the branch condition, exactly as BR_BIT's bit
                # test is; `branch when different` swaps the two targets.
                byte = (self.osr & 0xFF) if (imm & 1) else (self.isr & 0xFF)
                same = (byte & self.match_mask) == (self.match_pat & self.match_mask)
                self.pc = target if same else (self.pc + 1)
                self.state = FETCH
                return

            if op == OP_LOAD_CNT:
                self.loop_cnt = imm
                self.pc = target if self._eval_cond(cond, pins) else (self.pc + 1)
                self.state = FETCH
                return

            if op == OP_DEC_JNZ:
                self.loop_cnt = (self.loop_cnt - 1) & 0xFF
                self.pc = target if self.loop_cnt != 0 else (self.pc + 1)
                self.state = FETCH
                return

            if op == OP_BR_BIT:
                sel_isr = (imm >> 5) & 1
                idx = imm & 0x1F
                expected = (imm >> 6) & 1
                reg = self.isr if sel_isr else self.osr
                match = ((reg >> idx) & 1) == expected
                self.pc = target if match else (self.pc + 1)
                self.state = FETCH
                return

            if op == OP_FLAG_SYNC:
                act = (imm >> 3) & 3
                f = imm & 7
                if act == 0:
                    self.flags[f] = 1
                    self.pc = target if self._eval_cond(cond, pins) else (self.pc + 1)
                    self.state = FETCH
                elif act == 1:
                    self.flags[f] = 0
                    self.pc = target if self._eval_cond(cond, pins) else (self.pc + 1)
                    self.state = FETCH
                else:
                    self.state = WAIT_FLAG
                return

            if op == OP_HALT_IRQ:
                if imm == 1:
                    self.running = False
                    self.state = HALTED
                    self.release_pins()
                else:
                    self.irq = True
                    self.pc = target
                    self.state = FETCH
                return

            self.sticky_config = True
            self.running = False
            self.state = HALTED
            self.release_pins()
            return

        if self.state == WAIT_DLY:
            if self.dly_cnt > 0:
                self.dly_cnt -= 1
            if self.dly_cnt == 0:
                self.pc = target if self._eval_cond(cond, pins) else (self.pc + 1)
                self.state = FETCH
            return

        if self.state == WAIT_COND:
            if self._eval_cond(cond, pins):
                self.ts = self.now
                self.pc = self.pc + 1
                self.state = FETCH
            elif self.wd_active:
                if self.wd_cnt > 0:
                    self.wd_cnt -= 1
                if self.wd_cnt == 0:
                    if target == self.pc:
                        self.sticky_timeout = True
                        self.running = False
                        self.state = HALTED
                        self.release_pins()
                    else:
                        self.pc = target
                        self.state = FETCH
            return

        if self.state == WAIT_FLAG:
            want = ((imm >> 3) & 3) == 0b10
            if self.flags[imm & 7] == want:
                self.pc = target if self._eval_cond(cond, pins) else (self.pc + 1)
                self.state = FETCH
            return

        if self.state == SHIFT:
            op = self._fields(self.instr)[0]

            if self.cd_autock:
                # two ticks per bit: second_half selects the edge
                # (1 = leading, away from SCK's idle level)
                if self.bit_dly > 0:
                    self.bit_dly -= 1
                if self.bit_dly == 0:
                    if self.second_half:
                        self.drv["clk"] = (self.sck_idle ^ 1, 1)
                        if self.cd_cpha:
                            # data changes on the leading edge
                            if self._sh_tx(op) and self.tx_cnt != 0:
                                bit = self._tx_osr()
                                self.drv["data"] = (bit, 1)
                                self._tx_osr_advance()
                                self.tx_cnt -= 1
                            self.bit_cnt -= 1
                            self.second_half = False
                            self.bit_dly = self.half
                        elif self.cd_stretch and self._sh_rx(op):
                            self.state = STRETCH
                        else:
                            if self._sh_rx(op):
                                self._rx_funnel((level >> self.din) & 1
                                                if self.din < 19 else 0)
                            self.bit_cnt -= 1
                            self.second_half = False
                            self.bit_dly = self.half
                    else:
                        self.drv["clk"] = (self.sck_idle, 1)
                        if self.cd_cpha:
                            # sample on the trailing edge; completion is here
                            if self._sh_rx(op):
                                self._rx_funnel((level >> self.din) & 1
                                                if self.din < 19 else 0)
                            if self.bit_cnt == 0:
                                self._shift_complete(pins)
                            else:
                                self.second_half = True
                                self.bit_dly = self.half
                        elif self.bit_cnt == 0:
                            self._shift_complete(pins)
                        else:
                            if self._sh_tx(op) and self.tx_cnt != 0:
                                bit = self._tx_osr()
                                self.drv["data"] = (bit, 1)
                                self._tx_osr_advance()
                                self.tx_cnt -= 1
                            self.second_half = True
                            self.bit_dly = self.half
                return

            # -------- W1-style path with codec / stuffer / DPLL
            if self.mid_active:
                if self.mid_dly > 0:
                    self.mid_dly -= 1
                if self.mid_dly == 0:
                    # Manchester second half
                    self.drv["data"] = (self.man_bit, 1)
                    self.mid_dly = self.half

            if self.bit_dly > 0:
                self.bit_dly -= 1
            if self.bit_dly == 0:
                if self.bit_cnt != 0:
                    # data tick (or an owed stuff bit)
                    if self._sh_tx(op):
                        if self.crc_app:
                            self.tx_bit_path((self.crc >> (self.crc_w - 1)) & 1)
                            if self.consumed_data:
                                self.crc = (self.crc << 1) & self.crc_mask
                        elif self.imm_active:
                            self.tx_bit_path((self.imm_sh >> 7) & 1
                                             if self.cd_msb
                                             else self.imm_sh & 1)
                            if self.consumed_data:
                                self.imm_sh = (((self.imm_sh << 1) & 0xFF)
                                               if self.cd_msb
                                               else (self.imm_sh >> 1))
                        else:
                            self.tx_bit_path(self._tx_osr())
                            if self.consumed_data:
                                self._tx_osr_advance()
                    if self._sh_rx(op):
                        self.rx_sample_path((level >> self.din) & 1
                                            if self.din < 19 else 0)
                    # single-site decrement: only consumed DATA bits count
                    if self.consumed_data:
                        self.bit_cnt -= 1
                    self.bit_dly = self.bp
                elif self.tx_stuff_pend and self._sh_tx(op):
                    # trailing stuff bit owed by the stream: drain first
                    self.tx_bit_path(0)
                    self.bit_dly = self.bp
                else:
                    self._shift_complete(pins)

            # DPLL re-anchor LAST so it wins over the reload
            if self.cd_dpll and self._sh_rx(op) and (pins[1] or pins[2]):
                self.bit_dly = self.half
            return

        if self.state == STRETCH:
            cin = (pins[0] >> self.cin) & 1 if self.cin < 19 else 0
            if cin:
                if self._sh_rx(self._fields(self.instr)[0]):
                    self._rx_funnel((pins[0] >> self.din) & 1
                                    if self.din < 19 else 0)
                self.bit_cnt -= 1
                self.second_half = False
                self.bit_dly = self.half
                self.state = SHIFT
            return

        if self.state == POP_WAIT:
            if self.tx:
                if self.cd_msb:
                    self.osr = self.tx.popleft() << 24
                else:
                    self.osr = self.tx.popleft()
                self.tx_popped = True
                self.pc = self.pc + 1
                self.state = FETCH
            return

    # ---------------------------------------------------------- observation
    def outputs(self):
        return {
            "data": self.drv["data"],
            "clk": self.drv["clk"],
            "aux": self.drv["aux"],
            "running": self.running,
            "rx_push": self.rx_push,
            "rx_byte": self.rx_byte,
            "irq": self.irq,
            "tx_count": len(self.tx),
            "rx_count": len(self.rx),
            "sticky_timeout": self.sticky_timeout,
            "sticky_rxovr": self.sticky_rxovr,
            "sticky_config": self.sticky_config,
            "sticky_stuff": self.sticky_stuff,
            "sticky_crcerr": self.sticky_crcerr,
            "pc": self.pc,
            "state": self.state,
            "isr": self.isr,
            "osr": self.osr,
            "crc": self.crc & self.crc_mask,
        }
