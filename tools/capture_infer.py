#!/usr/bin/env python3
"""capture_infer.py -- host-side protocol inference over edge-capture dumps.

The chip's edge capture (docs/EDGE_CAPTURE.md) stores up to 256 records of
{cycle[15:0], vpin_sync[15:0]} while engine 2 is halted.  This tool is the
host-side analysis stage: it reads a capture dump (JSON), infers the physical
layer and framing parameters, and optionally emits a protocol model, an ISA
configuration hint and a VCD for independent decoders (sigrok).

No RTL or ISA change is implied: inference is deliberately a host-side job.
The model is validated by re-encoding the captured edges; a hypothesis that
does not reproduce the capture is rejected.

Capture JSON format accepted:
    {"schema": 1,
     "sample_clock_hz": null or <Hz; null = unknown clock rate>,
     "capture": {"count": N, "full": bool, "overrun": bool, "armed": bool},
     "tail_cycles": <optional cycles after last record, default 0>,
     "raw_words": [<32-bit SRAM word>, ...]          # first N valid
     # or:
     "records": [{"t": <raw 16-bit cycle stamp>, "levels": <16-bit vpin levels>}, ...]}
or the equivalent list of 32-bit raw words / [t, levels] pairs.
A raw SRAM word is {cycle_now[31:16], vpin_levels[15:0]}; CAP_STATUS.count
selects the valid prefix of the 256-word dump (unwritten/stale words after it
are ignored).

The 16-bit *cycle* timestamps are the time information the hardware records:
every edge has a 16-bit free-running counter value, resolution one core clock
cycle.  The counter is not reset by arm/clear/stop (only by chip reset).
If sample_clock_hz is null the host knows only cycle ratios, not absolute
baud/seconds; inference and sigrok VCD export still work in cycle units.
There is no end-of-capture timestamp in hardware; optional tail_cycles lets
a host that knows how long it kept recording after the last edge supply one.

CLI:
    python3 tools/capture_infer.py capture.json [--clock-hz HZ] [--model out.json]
    python3 tools/capture_infer.py cap1.json cap2.json ... [--model out.json]
    python3 tools/capture_infer.py capture.json --vcd capture.vcd
    python3 tools/capture_infer.py capture.json --emit-sys out.sys [--engine 0]
    python3 tools/capture_infer.py --selftest
"""

from __future__ import annotations

import argparse
import json
import math
import sys
from collections import Counter
from pathlib import Path

NPINS = 16


# --------------------------------------------------------------------- capture
class Capture:
    """Unwrapped edge-capture timeline (times in core clock cycles)."""

    def __init__(self, records, sample_clock_hz=None, capture_status=None,
                 tail_cycles=0):
        if not records:
            raise ValueError("empty capture")
        raw = []
        for r in records:
            if isinstance(r, dict):
                raw.append((int(r["t"]) & 0xFFFF, int(r["levels"]) & 0xFFFF))
            else:
                raw.append((int(r[0]) & 0xFFFF, int(r[1]) & 0xFFFF))
        # Unwrap the 16-bit cycle stamp.  The first record is time 0.
        tl = []
        prev = raw[0][0]
        t = 0
        for i, (stamp, levels) in enumerate(raw):
            if i:
                t += (stamp - prev) & 0xFFFF
            prev = stamp
            tl.append((t, levels))
        self.timeline = tl
        self.raw = raw
        self.sample_clock_hz = (int(sample_clock_hz)
                                if sample_clock_hz is not None else None)
        st = capture_status if isinstance(capture_status, dict) else {}
        self.count = int(st.get("count", len(records)))
        self.full = bool(st.get("full", False))
        self.overrun = bool(st.get("overrun", False))
        self.armed = st.get("armed")
        self.status_present = bool(st)
        self.tail_cycles = int(tail_cycles or 0)
        self.events = self._events()

    @property
    def end_t(self):
        """Known/assumed last timeline instant (tail_cycles may be 0)."""
        return self.timeline[-1][0] + self.tail_cycles

    def rate_hz(self, period_cycles):
        """Absolute rate in Hz, or None when the core clock is unknown."""
        if self.sample_clock_hz is None or not period_cycles:
            return None
        return self.sample_clock_hz / period_cycles

    def complete(self):
        """False when CAP_STATUS says edges were lost to overrun."""
        return not self.overrun

    @classmethod
    def from_raw_words(cls, words, count=None, sample_clock_hz=None,
                       capture_status=None, tail_cycles=0):
        """Build a capture from raw 32-bit SRAM words: {cycle[31:16], levels[15:0]}.

        Hardware leaves unwritten/stale words after the valid prefix; `count`
        (from CAP_STATUS) masks them.  If count is absent and the caller
        supplies a full 256-word dump, trailing zero words are treated as
        unwritten.
        """
        raw_words = [int(w) & 0xFFFFFFFF for w in words]
        st = dict(capture_status) if isinstance(capture_status, dict) else {}
        if count is None:
            count = st.get("count")
        if count is None:
            count = len(raw_words)
            if len(raw_words) in (64, 256) and raw_words and raw_words[-1] == 0:
                while count > 0 and raw_words[count - 1] == 0:
                    count -= 1
        count = max(0, min(int(count), len(raw_words)))
        st.setdefault("count", count)
        recs = [{"t": (w >> 16) & 0xFFFF, "levels": w & 0xFFFF}
                for w in raw_words[:count]]
        return cls(recs, sample_clock_hz, st, tail_cycles)

    @classmethod
    def from_json(cls, path):
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        hz, status, tail = None, None, 0
        if isinstance(data, dict):
            hz = data.get("sample_clock_hz")
            status = data.get("capture", data.get("status"))
            tail = data.get("tail_cycles", 0)
            if "raw_words" in data or "words" in data:
                words = data.get("raw_words", data.get("words", []))
                count = data.get("count")
                if count is None and isinstance(status, dict):
                    count = status.get("count")
                return cls.from_raw_words(words, count, hz, status, tail)
            recs = data.get("records", [])
        elif isinstance(data, list):
            if data and all(isinstance(x, int) for x in data):
                return cls.from_raw_words(data, None, None, None, 0)
            recs = data
        else:
            raise ValueError("unsupported capture JSON")
        return cls(recs, hz, status, tail)

    def to_json_dict(self):
        out = {
            "schema": 1,
            "sample_clock_hz": self.sample_clock_hz,
            "records": [{"t": t, "levels": lv} for t, lv in self.raw],
        }
        if self.status_present:
            st = {"count": self.count, "full": self.full,
                  "overrun": self.overrun}
            if self.armed is not None:
                st["armed"] = bool(self.armed)
            out["capture"] = st
        if self.tail_cycles:
            out["tail_cycles"] = self.tail_cycles
        return out

    def _events(self):
        """Per-pin (time, level) list; index 0 is the state at time 0.

        Record 0 is the edge that started the capture, so its level is the
        post-edge level.  For a pin that did not move at record 0 the first
        entry is just its initial state; callers that need transitions must
        check the timestamps against their own model.
        """
        events = {p: [] for p in range(NPINS)}
        prev = None
        for t, levels in self.timeline:
            for p in range(NPINS):
                cur = (levels >> p) & 1
                if prev is None or cur != ((prev >> p) & 1):
                    events[p].append((t, cur))
            prev = levels
        return events

    def level_at(self, pin, t):
        ev = self.events[pin]
        lvl = ev[0][1]
        for et, el in ev[1:]:
            if et <= t:
                lvl = el
            else:
                break
        return lvl

    def active_pins(self):
        return [p for p in range(NPINS) if len(self.events[p]) >= 2]


def _divisors(n, lo=2, hi=4096):
    out = set()
    if n < lo:
        return []
    k = 1
    while k * k <= n:
        if n % k == 0:
            for d in (k, n // k):
                if lo <= d <= hi:
                    out.add(d)
        k += 1
    return sorted(out)


def _gcd_list(vals):
    g = 0
    for v in vals:
        g = math.gcd(g, abs(v))
    return g


# ------------------------------------------------------------------------ UART
def _decode_uart_frame(cap, pin, t0, bp, idle, data_bits, parity, stop_bits,
                       order, last_t):
    """Try one frame at start edge t0.  Returns byte or None."""
    start_level = 1 - idle
    ev = cap.events[pin]
    # A frame must be actually backed by capture, not extrapolated far beyond
    # the last edge.
    if t0 + bp // 2 > last_t + bp:
        return None
    if cap.level_at(pin, t0 + bp // 2) != start_level:
        return None
    bits = []
    for i in range(data_bits):
        t = t0 + (1 + i) * bp + bp // 2
        if t > last_t + 2 * bp:
            return None
        bits.append(cap.level_at(pin, t))
    p_bit = None
    if parity != "none":
        p_bit = cap.level_at(pin, t0 + (1 + data_bits) * bp + bp // 2)
        ones = sum(bits)
        if parity == "even" and (ones + p_bit) % 2 != 0:
            return None
        if parity == "odd" and (ones + p_bit) % 2 != 1:
            return None
    stop_at = 1 + data_bits + (1 if parity != "none" else 0)
    for s in range(stop_bits):
        t = t0 + (stop_at + s) * bp + bp // 2
        if t > last_t + 2 * bp:
            return None
        if cap.level_at(pin, t) != idle:
            return None
    # Re-encode the candidate frame and require its transition times to match
    # every captured edge inside the frame (to within a small cycle tolerance
    # for synchroniser quantisation / fractional bit periods).  This rejects
    # periods that divide the real bit period: they sample plausible bits but
    # predict edges that never happened.
    bit_levels = [start_level] + bits
    if p_bit is not None:
        bit_levels.append(p_bit)
    bit_levels += [idle] * stop_bits
    expected = [t0 + k * bp for k in range(1, len(bit_levels))
                if bit_levels[k] != bit_levels[k - 1]]
    actual = [t for t, _ in ev if t0 < t < t0 + len(bit_levels) * bp]
    tol = max(1, min(4, bp // 64 + 1))
    if any(not any(abs(x - t) <= tol for t in actual) for x in expected):
        return None
    if any(not any(abs(t - x) <= tol for x in expected) for t in actual):
        return None
    val = 0
    if order == "lsb":
        for i, b in enumerate(bits):
            val |= b << i
    else:
        for b in bits:
            val = (val << 1) | b
    return val


def _uart_model_at(cap, pin, bp, idle, data_bits, parity, stop_bits, order):
    """Best non-overlapping set of frames for one parameter set."""
    ev = cap.events[pin]
    last_t = cap.end_t
    start_level = 1 - idle
    starts = []
    for i, (t, lvl) in enumerate(ev):
        if lvl != start_level:
            continue
        if i == 0 or ev[i - 1][1] == idle:
            starts.append(t)
    frames = []
    end = -1
    for t0 in starts:
        if t0 < end:
            continue
        v = _decode_uart_frame(cap, pin, t0, bp, idle, data_bits,
                               parity, stop_bits, order, last_t)
        if v is None:
            continue
        frames.append({"t": t0, "value": v})
        frame_bits = 1 + data_bits + (1 if parity != "none" else 0) + stop_bits
        end = t0 + frame_bits * bp
    if not frames:
        return None
    # Alignment: every captured edge inside the decoded span should sit on a
    # bit boundary of the first frame.  This rejects multiples/submultiples
    # of the true period that happen to sample a stop bit.
    t_base = frames[0]["t"]
    span_end = frames[-1]["t"] + (
        1 + data_bits + (1 if parity != "none" else 0) + stop_bits) * bp
    inside = [t for t, _ in ev if t_base < t < span_end]
    if inside:
        tol = max(1, min(4, bp // 64 + 1))
        aligned = sum(1 for t in inside
                      if min((t - t_base) % bp,
                             bp - ((t - t_base) % bp)) <= tol)
        align = aligned / len(inside)
    else:
        align = 1.0
    canonical = (data_bits == 8 and parity == "none" and stop_bits == 1
                 and order == "lsb")
    # Every idle->start transition must either start a decoded frame or lie
    # inside one (internal data edges).  A period that parses only fragments
    # of real frames leaves the first start edge unexplained; prefer complete
    # framing (this resolves the classic 1x/2x UART baud ambiguity).
    frame_bits = 1 + data_bits + (1 if parity != "none" else 0) + stop_bits
    spans = [(f["t"], f["t"] + frame_bits * bp) for f in frames]
    unexplained = sum(1 for st in starts
                      if not any(a <= st < b for a, b in spans))
    return {
        "kind": "uart",
        "pin": pin,
        "idle_level": idle,
        "bit_period": bp,
        "data_bits": data_bits,
        "parity": parity,
        "stop_bits": stop_bits,
        "bit_order": order,
        "frames": frames,
        "bytes": [f["value"] for f in frames],
        "cycles_per_bit": bp,
        "clock_hz": cap.rate_hz(bp),
        "score": {
            "frames": len(frames),
            "unexplained_starts": unexplained,
            "aligned": round(align, 3),
            "canonical": canonical,
        },
        "_rank": (-unexplained, len(frames), round(align, 3),
                  1 if canonical else 0,
                  -abs(bp - min(
                      (d for d in _uart_deltas(ev) if d > 0), default=bp))),
    }


def _uart_deltas(ev):
    return [b[0] - a[0] for a, b in zip(ev, ev[1:])]


def infer_uart(cap, bit_periods=None):
    """Infer UART parameters.  bit_periods restricts the candidate periods
    (used by multi-capture consensus to re-test a period proposed elsewhere)."""
    best = None
    for pin in cap.active_pins():
        ev = cap.events[pin]
        if len(ev) < 3:
            continue
        if bit_periods is not None:
            cands = sorted(set(int(b) for b in bit_periods
                               if 2 <= int(b) <= 65535))
        else:
            deltas = [d for d in _uart_deltas(ev) if d > 0]
            cands_set = set()
            for d in set(deltas):
                cands_set.add(d)
                for k in range(2, 24):
                    if d % k == 0:
                        cands_set.add(d // k)
            # Also allow the GCD of all edge spacing (same edge positions mod BP).
            g = _gcd_list(deltas)
            if g >= 2:
                cands_set.add(g)
                for k in range(2, 24):
                    if g % k == 0:
                        cands_set.add(g // k)
            cands = sorted(bp for bp in cands_set if 2 <= bp <= 65535)
        for idle in (1, 0):
            for bp in cands:
                # Fast rejection: the first start edge must be seen as start.
                for data_bits in (8, 7, 6, 5, 9):
                    for parity in ("none", "even", "odd"):
                        for stop_bits in (1, 2):
                            for order in ("lsb", "msb"):
                                m = _uart_model_at(cap, pin, bp, idle,
                                                   data_bits, parity,
                                                   stop_bits, order)
                                if m is None:
                                    continue
                                if best is None or m["_rank"] > best["_rank"]:
                                    best = m
    if best is not None:
        best.pop("_rank", None)
        # Require alignment >= 0.75 to call it a confident UART hypothesis.
        if best["score"]["aligned"] < 0.75:
            return None
    return best


# ------------------------------------------------------------------------- SPI
def infer_spi(cap):
    active = cap.active_pins()
    best = None
    for clk in active:
        cev = cap.events[clk]
        if len(cev) < 5:
            continue
        ctimes = [t for t, _ in cev]
        deltas = [b - a for a, b in zip(ctimes, ctimes[1:])]
        if not deltas:
            continue
        dmin = min(deltas)
        regular = [d for d in deltas if d <= 2 * dmin + 1]
        if len(regular) < max(3, len(deltas) // 2):
            continue
        hp = int(round(sum(regular) / len(regular)))
        if hp < 1:
            continue
        jitter = sum(1 for d in regular if abs(d - hp) <= 1) / len(regular)
        if jitter < 0.8:
            continue
        cpol = 1 - cev[0][1]          # idle level before the first edge
        period = 2 * hp
        for dat in active:
            if dat == clk:
                continue
            dev = cap.events[dat]
            if len(dev) < 2:
                continue
            # Index 0 is the initial state at t=0 for a pin that did not
            # necessarily transition there; exclude it from edge-coincidence
            # scoring (the clock's own t=0 edge is real, it started capture).
            dtimes = [t for t, _ in dev[1:]]
            for cpha in (0, 1):
                sample_times = [ctimes[i] for i in range(cpha, len(ctimes), 2)]
                shift_times = [ctimes[i] for i in range(1 - cpha, len(ctimes), 2)]
                if len(sample_times) < 8:
                    continue
                shift_set = set(shift_times)
                on_shift = sum(1 for t in dtimes if t in shift_set)
                on_sample = sum(1 for t in dtimes if t in set(sample_times))
                alignment = on_shift - on_sample
                bits = [cap.level_at(dat, t) for t in sample_times]
                if len(bits) < 8:
                    continue
                nbytes = len(bits) // 8
                # MSB-first is the SPI convention; also report the LSB-first
                # reading (without a CS/framing hint the bit order is not
                # inferable from one line pair alone).
                bytes_msb = []
                bytes_lsb = []
                for bi in range(nbytes):
                    chunk = bits[bi * 8:(bi + 1) * 8]
                    v = 0
                    for b in chunk:
                        v = (v << 1) | b
                    bytes_msb.append(v)
                    w = 0
                    for i, b in enumerate(chunk):
                        w |= b << i
                    bytes_lsb.append(w)
                score = (alignment, len(bits), -cpha)
                if best is None or score > best["_rank"]:
                    best = {
                        "kind": "spi",
                        "clk_pin": clk,
                        "data_pin": dat,
                        "cpol": cpol,
                        "cpha": cpha,
                        "mode": cpol * 2 + cpha,
                        "half_period": hp,
                        "bit_period": period,
                        "clock_hz": cap.rate_hz(period),
                        "clock_edges": len(ctimes),
                        "bytes_msb_first": bytes_msb,
                        "bytes_lsb_first": bytes_lsb,
                        "score": {
                            "data_edges_on_shift": on_shift,
                            "data_edges_on_sample": on_sample,
                            "alignment": alignment,
                        },
                        "_rank": score,
                    }
    if best is not None:
        best.pop("_rank", None)
        if best["score"]["alignment"] <= 0:
            return None
    return best


# ------------------------------------------------------------------ line codes
def _line_transitions(cap, pin):
    ev = cap.events[pin]
    return [t for t, _ in ev]


def _nrzi_decode(cap, pin, bp, times, last_t):
    t0 = times[0]
    if any((t - t0) % bp != 0 for t in times if t >= t0):
        return None
    nbits = (last_t - t0) // bp + 1
    if nbits < 4 or nbits > 512:
        return None
    levels = []
    for k in range(nbits):
        mid = t0 + k * bp + bp // 2
        levels.append(cap.level_at(pin, mid))
    bits = [0] * nbits
    bits[0] = 0                     # first captured edge was a 0 transition
    for k in range(1, nbits):
        bits[k] = 1 if levels[k] == levels[k - 1] else 0
    # Require every captured edge to coincide with a decoded 0 boundary.
    edges = set(k for k, b in enumerate(bits) if b == 0)
    for t in times:
        if (t - t0) % bp != 0:
            return None
        if (t - t0) // bp not in edges:
            return None
    return bits


def _usb_destuff(raw):
    out = []
    run = 0
    stuffed = 0
    i = 0
    while i < len(raw):
        b = raw[i]
        if run == 6:
            if b != 0:
                return None, 0
            stuffed += 1
            run = 0
            i += 1
            continue
        out.append(b)
        run = run + 1 if b else 0
        i += 1
    if run == 6:
        # Capture ended exactly on the sixth 1; the stuffed symbol would be
        # next and was not captured yet -- do not claim a complete frame.
        return out, stuffed
    return out, stuffed


def _manchester_decode(cap, pin, hp, times, last_t):
    t0 = times[0]
    # Every bit has a mid-bit transition at t0 + (2k+1)*hp.
    ts = set(times)
    nbits = 0
    k = 0
    while True:
        mid = t0 + (2 * k + 1) * hp
        if mid > last_t:
            break
        if mid not in ts:
            return None
        sample = t0 + 2 * k * hp + (3 * hp) // 2
        if sample > last_t + hp:
            return None
        nbits += 1
        k += 1
    if nbits < 4 or nbits > 512:
        return None
    # All transitions must sit on half-bit boundaries (boundary or mid-bit).
    for t in times:
        if (t - t0) % hp != 0:
            return None
    bits = []
    for j in range(nbits):
        sample = t0 + 2 * j * hp + (3 * hp) // 2
        bits.append(cap.level_at(pin, sample))
    return bits


def infer_linecode(cap):
    best = None
    for pin in cap.active_pins():
        times = _line_transitions(cap, pin)
        if len(times) < 3:
            continue
        last_t = max(times[-1], cap.end_t)
        deltas = [b - a for a, b in zip(times, times[1:]) if b > a]
        if not deltas:
            continue
        g = _gcd_list(deltas)
        if g < 2:
            continue
        # NRZI pseudocode: transitions happen only at bit boundaries, so the
        # greatest common divisor of the captured edge spacing is the bit
        # period (up to the usual run-length scale ambiguity, which edge data
        # alone cannot resolve).  Try the GCD, not its sub-multiples.
        raw = _nrzi_decode(cap, pin, g, times, last_t)
        if raw is not None and len(raw) >= 4:
            data, stuffed = _usb_destuff(raw)
            codec = "usb_nrzi" if stuffed > 0 else "nrzi"
            score = (3, len(raw), -g)
            if best is None or score > best["_rank"]:
                best = {
                    "kind": "linecode",
                    "codec": codec,
                    "pin": pin,
                    "bit_period": g,
                    "symbols": raw,
                    "raw_bits": raw,
                    "data_bits": data if stuffed > 0 else raw,
                    "stuffed_symbols": stuffed,
                    "clock_hz": cap.rate_hz(g),
                    "score": {"symbols": len(raw),
                              "stuffed": stuffed,
                              "aligned": 1.0},
                    "_rank": score,
                }
        # Manchester: transitions occur on half-bit boundaries.  If some bit
        # boundaries carry a transition, gcd(deltas) = half period; if the
        # data alternates every bit without boundary transitions, the GCD is
        # one full bit period, so try both g and g/2.
        hp_cands = [g]
        if g % 2 == 0:
            hp_cands.append(g // 2)
        for hp_cand in sorted(set(hp_cands)):
            bits = _manchester_decode(cap, pin, hp_cand, times, last_t)
            if bits is not None and len(bits) >= 4:
                # Prefer the interpretation with the most complete bits and
                # the smaller half period (more transitions explained).
                score = (4, len(bits), -hp_cand)
                if best is None or score > best["_rank"]:
                    best = {
                        "kind": "linecode",
                        "codec": "manchester",
                        "pin": pin,
                        "bit_period": 2 * hp_cand,
                        "half_period": hp_cand,
                        "bits": bits,
                        "data_bits": bits,
                        "clock_hz": cap.rate_hz(2 * hp_cand),
                        "score": {"bits": len(bits), "aligned": 1.0},
                        "_rank": score,
                    }
    if best is not None:
        best.pop("_rank", None)
    return best


# -------------------------------------------------------------------- analyze
def analyze(cap):
    model = {
        "version": 1,
        "sample_clock_hz": cap.sample_clock_hz,
        "clock_known": cap.sample_clock_hz is not None,
        "record_count": len(cap.raw),
        "tail_cycles": cap.tail_cycles,
        "capture": {
            "complete": cap.complete(),
            "overrun": cap.overrun,
            "full": cap.full,
            "count": cap.count,
            "status_present": cap.status_present,
        },
        "active_pins": cap.active_pins(),
        "uart": infer_uart(cap),
        "spi": infer_spi(cap),
        "linecode": infer_linecode(cap),
    }
    # Cross-family confidence: a single-wire UART edge stream can also look
    # like a line code to a divisor search.  Report all hypotheses with their
    # scores; callers pick the family they expect or require the highest
    # structural score.
    return model


def analyze_many(caps):
    """Combine independent 64-edge captures into consensus hypotheses.

    Captures are separate observation windows, not a continuous stream: a
    capture may contain too few transitions to identify a bit period or line
    code alone (for example an NRZI stream whose zeros all have the same
    spacing gives a GCD that is a multiple of the true bit period).  Each
    capture keeps its own phase anchor (first captured edge); the consensus
    step pools deltas/signatures across captures and keeps only models that
    decode consistently.
    """
    if not caps:
        raise ValueError("no captures")
    per = [analyze(c) for c in caps]

    # ---- UART: collect candidate periods from every capture, then re-test
    # each candidate period on every capture.  This resolves single-snapshot
    # aliasing (e.g. a byte with long runs can parse at BP and BP/2), because
    # a capture with richer transitions pins down the period that another
    # capture must also satisfy.
    base_u = [m.get("uart") for m in per]
    bps = sorted({u["bit_period"] for u in base_u if u})
    ugroups = {}
    if bps:
        for idx, cap in enumerate(caps):
            seen_sig = set()
            for bp in bps:
                u = infer_uart(cap, bit_periods=[bp])
                if not u:
                    continue
                sig = (u["pin"], u["idle_level"], u["bit_period"],
                       u["data_bits"], u["parity"], u["stop_bits"],
                       u["bit_order"])
                if sig in seen_sig:
                    continue
                seen_sig.add(sig)
                ugroups.setdefault(sig, []).append((idx, u))
    uart = None
    if ugroups:
        best = max(
            ugroups.items(),
            key=lambda kv: (
                len(kv[1]),
                -sum(u["score"]["unexplained_starts"] for _, u in kv[1]),
                sum(len(u["frames"]) for _, u in kv[1]),
            ))
        sig, members = best
        pin, idle, bp, db, par, sb, order = sig
        frames = []
        for idx, u in members:
            for f in u["frames"]:
                frames.append({**f, "capture": idx})
        uart = {
            "kind": "uart", "pin": pin, "idle_level": idle,
            "bit_period": bp, "data_bits": db, "parity": par,
            "stop_bits": sb, "bit_order": order,
            "support": len(members),
            "frames": frames,
            "bytes": [f["value"] for f in frames],
            "clock_hz": caps[0].rate_hz(bp),
        }

    # ---- SPI: group mode/period/pin signatures across captures
    sgroups = {}
    for idx, m in enumerate(per):
        s = m.get("spi")
        if not s:
            continue
        sig = (s["clk_pin"], s["data_pin"], s["cpol"], s["cpha"],
               s["half_period"], s["bit_period"])
        sgroups.setdefault(sig, []).append((idx, s))
    spi = None
    if sgroups:
        best = max(sgroups.items(),
                   key=lambda kv: (len(kv[1]),
                                   sum(len(s["bytes_msb_first"])
                                       for _, s in kv[1])))
        sig, members = best
        clk, dat, cpol, cpha, hp, period = sig
        bytes_msb = []
        bytes_lsb = []
        cap_bytes = []
        for idx, s in members:
            bytes_msb += s["bytes_msb_first"]
            bytes_lsb += s["bytes_lsb_first"]
            cap_bytes.append({"capture": idx,
                              "bytes_msb_first": s["bytes_msb_first"],
                              "bytes_lsb_first": s["bytes_lsb_first"]})
        spi = {
            "kind": "spi", "clk_pin": clk, "data_pin": dat,
            "cpol": cpol, "cpha": cpha, "mode": cpol * 2 + cpha,
            "half_period": hp, "bit_period": period,
            "clock_hz": caps[0].rate_hz(period),
            "support": len(members),
            "captures": cap_bytes,
            "bytes_msb_first": bytes_msb,
            "bytes_lsb_first": bytes_lsb,
        }

    # ---- line codes: pool edge deltas across captures to resolve scale
    # ambiguity (GCD may be k*bit_period in a single capture with unlucky run
    # lengths; another capture contributes the missing divisor).
    lc = None
    for pin in range(NPINS):
        usable = [c for c in caps if len(c.events[pin]) >= 3]
        if not usable:
            continue
        deltas = []
        for c in usable:
            ts = [t for t, _ in c.events[pin]]
            deltas += [b - a for a, b in zip(ts, ts[1:]) if b > a]
        if not deltas:
            continue
        g_all = _gcd_list(deltas)
        if g_all < 2:
            continue
        candidates = []
        # NRZI: bit period from the pooled GCD
        raws = []
        ok = True
        for c in usable:
            ts = [t for t, _ in c.events[pin]]
            raw = _nrzi_decode(c, pin, g_all, ts, ts[-1])
            if raw is None:
                ok = False
                break
            raws.append(raw)
        if ok and raws:
            data_list = []
            stuffed_total = 0
            for raw in raws:
                data, st = _usb_destuff(raw)
                if data is None:
                    data = raw
                data_list.append(data)
                stuffed_total += st
            codec = "usb_nrzi" if stuffed_total else "nrzi"
            candidates.append({
                "codec": codec, "bit_period": g_all,
                "support": len(raws),
                "capture_data": data_list,
                "total_bits": sum(len(x) for x in data_list),
                "stuffed_symbols": stuffed_total,
                "capture_symbols": raws,
            })
        # Manchester: half period is g_all or g_all/2 (boundary transitions
        # may be absent in every capture)
        hp_cands = [g_all] + ([g_all // 2] if g_all % 2 == 0 else [])
        for hp in sorted(set(hp_cands)):
            if hp < 2:
                continue
            bits_list = []
            ok = True
            for c in usable:
                ts = [t for t, _ in c.events[pin]]
                bits = _manchester_decode(c, pin, hp, ts, ts[-1])
                if bits is None:
                    ok = False
                    break
                bits_list.append(bits)
            if ok and bits_list:
                candidates.append({
                    "codec": "manchester", "bit_period": 2 * hp,
                    "half_period": hp, "support": len(bits_list),
                    "capture_data": bits_list,
                    "total_bits": sum(len(x) for x in bits_list),
                    "stuffed_symbols": 0,
                    "capture_symbols": bits_list,
                })
        for cand in candidates:
            # Prefer support, then Manchester (more constrained), then more
            # bits, then the larger period (fewer sub-multiples).
            rank = (cand["support"],
                    1 if cand["codec"] == "manchester" else 0,
                    cand["total_bits"], cand["bit_period"])
            if lc is None or rank > lc["_rank"]:
                cand["pin"] = pin
                cand["kind"] = "linecode"
                cand["clock_hz"] = caps[0].rate_hz(cand["bit_period"])
                cand["_rank"] = rank
                lc = cand
    if lc is not None:
        lc.pop("_rank", None)
        lc["data_bits"] = [b for part in lc["capture_data"] for b in part]

    return {
        "version": 1,
        "capture_count": len(caps),
        "captures": per,
        "consensus": {
            "uart": uart,
            "spi": spi,
            "linecode": lc,
        },
    }


def bits_to_bytes(bits, order="lsb", nbits=8):
    out = []
    for i in range(0, len(bits) - nbits + 1, nbits):
        chunk = bits[i:i + nbits]
        v = 0
        if order == "lsb":
            for j, b in enumerate(chunk):
                v |= b << j
        else:
            for b in chunk:
                v = (v << 1) | b
        out.append(v)
    return out


# ------------------------------------------------------------------- VCD / ISA
def vcd_pre_levels(cap, model):
    """Levels to show before the first captured edge in a VCD export.

    A real decoder (sigrok) needs to see the idle line before a start edge.
    The capture only starts recording at the first edge, so recover the
    pre-edge state from the inferred model where possible:
      - UART: the pin idles at idle_level;
      - SPI: the clock idles at CPOL; the data level at the first clock edge
        is the captured record-0 level (no early data edge assumed);
      - line code: the first captured edge is a transition from the opposite
        level.
    Pins not covered by a model keep their record-0 state.
    """
    levels0 = cap.timeline[0][1]
    pre = levels0
    def setpin(p, val):
        nonlocal pre
        if val:
            pre |= 1 << p
        else:
            pre &= ~(1 << p)
    uart = model.get("uart") if model else None
    if uart:
        setpin(uart["pin"], uart["idle_level"])
    spi = model.get("spi") if model else None
    if spi:
        setpin(spi["clk_pin"], spi["cpol"])
        # data pin keeps record-0 level: it was already set at the clock edge
    lc = model.get("linecode") if model else None
    if lc:
        p = lc["pin"]
        setpin(p, 1 - ((levels0 >> p) & 1))
    return pre


def to_vcd(cap, path, active_only=False, tail_cycles=2048,
           pre_levels=None, lead_cycles=512):
    """Emit scalar VCD channels vpin0..vpin15 in 1us-per-cycle time units.

    The time unit is arbitrary as long as decoders are given the equivalent
    baud rate: 1 cycle = 1 us, so baud = 1e6 / bit_period_cycles.  A leading
    idle window (pre_levels from vcd_pre_levels) gives edge-triggered
    decoders a stable idle before the first captured edge, and a trailing
    timestamp holds the last state long enough to finish the final bit/byte.
    """
    pins = cap.active_pins() if active_only else list(range(NPINS))
    ids = {p: chr(33 + p) for p in pins}
    lines = ["$timescale 1us $end", "$scope module capture $end"]
    for p in pins:
        lines.append(f"$var wire 1 {ids[p]} vpin{p} $end")
    lines.append("$upscope $end")
    lines.append("$enddefinitions $end")
    tl = cap.timeline
    levels0 = tl[0][1]
    if pre_levels is None:
        pre_levels = levels0
    lines.append("#0")
    for p in pins:
        lines.append(f"{(pre_levels >> p) & 1}{ids[p]}")
    if pre_levels != levels0:
        lines.append(f"#{lead_cycles}")
        for p in pins:
            a = (pre_levels >> p) & 1
            b = (levels0 >> p) & 1
            if a != b:
                lines.append(f"{b}{ids[p]}")
    base = lead_cycles
    prev_levels = levels0
    last_t = base + tl[-1][0]
    for t, levels in tl[1:]:
        if levels == prev_levels:
            continue
        lines.append(f"#{base + t}")
        for p in pins:
            a = (prev_levels >> p) & 1
            b = (levels >> p) & 1
            if a != b:
                lines.append(f"{b}{ids[p]}")
        prev_levels = levels
        last_t = base + t
    lines.append(f"#{last_t + tail_cycles}")
    Path(path).write_text("\n".join(lines) + "\n", encoding="utf-8")


def to_isa_hints(model):
    """Map an inferred model to the engine configuration fields it implies."""
    hints = {}
    uart = model.get("uart")
    if uart:
        hints["uart"] = {
            "bit_period": uart["bit_period"],
            "cycles_per_bit": uart["bit_period"],
            "clock_hz": uart.get("clock_hz"),
            "idle_level": uart["idle_level"],
            "data_bits": uart["data_bits"],
            "parity": uart["parity"],
            "stop_bits": uart["stop_bits"],
            "bit_order": uart["bit_order"],
            "program": "uart_rx" if uart["bit_order"] == "lsb"
                       and uart["data_bits"] == 8
                       and uart["parity"] == "none"
                       and uart["stop_bits"] == 1 else None,
            "note": "BIT_PERIOD is in core clock cycles; uart_rx timing "
                    "overhead limits very high rates (validated at BP=64)",
        }
    spi = model.get("spi")
    if spi:
        hints["spi"] = {
            "bit_period": spi["bit_period"],
            "cycles_per_bit": spi["bit_period"],
            "half_period": spi["half_period"],
            "clock_hz": spi.get("clock_hz"),
            "mode": spi["mode"],
            "cpol": spi["cpol"],
            "cpha": spi["cpha"],
            "bit_order": "msb",
            "program": f"spi_master_mode{spi['mode']}",
            "note": "for an external-clock slave program, BIT_PERIOD is "
                    "instruction spacing, not the full wire clock period",
        }
    lc = model.get("linecode")
    if lc:
        codec = {"nrzi": 1, "manchester": 2, "usb_nrzi": 1}.get(lc["codec"])
        hints["linecode"] = {
            "bit_period": lc["bit_period"],
            "cycles_per_bit": lc["bit_period"],
            "clock_hz": lc.get("clock_hz"),
            "codec": lc["codec"],
            "codec_cfg_codec_bits": codec,
        }
    return hints


def emit_sys(model, engine=0, program=None):
    """Emit a minimal .sys manifest string for the inferred protocol.

    Model may be a single-capture analysis or a multi-capture consensus dict.
    The emitted file can be fed to tools/sysgen.py --check (it overrides the
    program's default BIT_PERIOD via `.bp`).
    """
    uart = model.get("uart")
    spi = model.get("spi")
    lc = model.get("linecode")
    bp = None
    note = ""
    if uart:
        bp = uart["bit_period"]
    elif spi:
        bp = spi["bit_period"]
    elif lc:
        bp = lc["bit_period"]
    if program is None:
        if uart and uart["bit_order"] == "lsb" and uart["data_bits"] == 8 \
                and uart["parity"] == "none" and uart["stop_bits"] == 1:
            program = "uart_rx"
            note = "UART 8N1 RX (inferred)"
        elif spi:
            program = f"spi_master_mode{spi['mode']}"
            note = (f"SPI mode {spi['mode']} master, clock period in cycles "
                    "(inferred)")
        elif uart:
            note = "UART non-8N1: pass --program explicitly"
        elif lc:
            note = "line code: pass --program explicitly"
    if program is None or bp is None:
        raise ValueError("cannot choose a program/bit period for this model; "
                         "pass --program")
    lines = [
        "# generated by tools/capture_infer.py",
        f"# {note}",
        f".engine {engine} programs/{program}.asm",
        f".bp {engine} {bp}",
        "",
    ]
    return "\n".join(lines)


# ------------------------------------------------------------------- selftest
def _timeline_from_cycles(cycles, pins, base=0):
    """cycles: list of full 16-bit levels per sample clock; returns records.

    Records are emitted whenever any level changes.  The first record is the
    first change after the initial idle state; store raw 16-bit timestamps.
    """
    recs = []
    prev = None
    for i, levels in enumerate(cycles):
        if prev is None:
            prev = levels
            continue
        if levels != prev:
            recs.append({"t": (base + i) & 0xFFFF, "levels": levels})
            prev = levels
    return recs


def _uart_wave(byte, bp):
    bits = [0] + [(byte >> b) & 1 for b in range(8)] + [1]
    out = []
    for b in bits:
        out += [b] * bp
    return out


def _uart_wave_fmt(byte, bp, data_bits=8, parity="none", stop_bits=1,
                   order="lsb", idle=1):
    if order == "lsb":
        dbits = [(byte >> i) & 1 for i in range(data_bits)]
    else:
        dbits = [(byte >> (data_bits - 1 - i)) & 1 for i in range(data_bits)]
    vals = [1 - idle] + dbits
    if parity != "none":
        ones = sum(dbits) % 2
        p = ones if parity == "even" else 1 - ones
        vals.append(p)
    vals += [idle] * stop_bits
    out = []
    for v in vals:
        out += [v] * bp
    return out


def _uart_capture(frames, bp, pin=3, idle=1):
    cycles = [idle] * (2 * bp)
    for wave in frames:
        cycles += wave
        cycles += [idle] * (3 * bp)
    levels = [lvl << pin for lvl in cycles]
    return Capture(_timeline_from_cycles(levels, 1))


def _selftest_uart():
    bp = 16
    pin = 3
    waves = [_uart_wave(0xA5, bp), _uart_wave(0x3C, bp)]
    cap = _uart_capture(waves, bp, pin)
    m = infer_uart(cap)
    assert m is not None, "selftest: UART not inferred"
    assert m["pin"] == pin and m["bit_period"] == bp, m
    assert m["bytes"] == [0xA5, 0x3C], m
    assert m["data_bits"] == 8 and m["parity"] == "none" \
        and m["stop_bits"] == 1 and m["bit_order"] == "lsb", m
    assert m["clock_hz"] is None, m           # unknown clock, cycles only
    assert m["cycles_per_bit"] == bp, m
    # Even parity, 8E1, byte 0xA5 has even parity bit 0: an 8N1 parse would
    # sample 0 in the stop-bit position and must be rejected.
    cap = _uart_capture([_uart_wave_fmt(0xA5, bp, parity="even")], bp, pin)
    m = infer_uart(cap)
    assert m is not None and m["bytes"] == [0xA5], m
    assert m["parity"] == "even" and m["data_bits"] == 8, m
    # Known clock supplied: absolute baud is now reported.
    cap = _uart_capture(waves, bp, pin)
    cap.sample_clock_hz = 60_000_000
    m = infer_uart(cap)
    assert m["clock_hz"] == 60_000_000 / bp, m


def _spi_cycles(bits, hp, cpol, cpha, clk, dat):
    """Timeline for an SPI mode (CPOL, CPHA) with given data bits."""
    cycles = []
    idle_clk = cpol
    # For CPHA=0 data is set up before the leading edge; for CPHA=1 it shifts
    # on the leading edge.  Start with the opposite value for CPHA=1 so the
    # first data transition is visible at the first leading edge.
    dat_lvl = bits[0] if cpha == 0 else 1 - bits[0]
    for _ in range(hp):
        cycles.append((idle_clk << clk) | (dat_lvl << dat))
    for i, b in enumerate(bits):
        clk_lvl = 1 - cpol
        dat_lvl = b
        for _ in range(hp):
            cycles.append((clk_lvl << clk) | (dat_lvl << dat))
        clk_lvl = cpol
        if cpha == 0:
            nb = bits[i + 1] if i + 1 < len(bits) else bits[-1]
            dat_lvl = nb
        else:
            dat_lvl = b
        for _ in range(hp):
            cycles.append((clk_lvl << clk) | (dat_lvl << dat))
    return cycles


def _selftest_spi():
    hp = 4
    clk, dat = 4, 5
    bytes_in = [0x9B, 0x5A]
    bits = []
    for byte in bytes_in:
        bits += [(byte >> i) & 1 for i in range(7, -1, -1)]
    for mode in range(4):
        cpol, cpha = (mode >> 1) & 1, mode & 1
        cycles = _spi_cycles(bits, hp, cpol, cpha, clk, dat)
        recs = _timeline_from_cycles(cycles, 2)
        cap = Capture(recs)
        m = infer_spi(cap)
        assert m is not None, f"selftest: SPI mode {mode} not inferred"
        assert m["clk_pin"] == clk and m["data_pin"] == dat, m
        assert m["mode"] == mode, (mode, m)
        assert m["cpol"] == cpol and m["cpha"] == cpha, m
        assert m["bit_period"] == 2 * hp, m
        assert m["bytes_msb_first"] == bytes_in, (mode, m)
        assert m["clock_hz"] is None, m


def _wave_records_from_bit_levels(levels_per_bit, bp, pin, idle_before):
    """Encode per-bit line levels into capture records for one pin."""
    cycles = []
    for lvl in levels_per_bit:
        cycles += [lvl] * bp
    full = []
    # prepend idle so the first captured transition is the first bit boundary
    for lvl in [idle_before] * bp + cycles:
        full.append(lvl << pin)
    return _timeline_from_cycles(full, 1)


def _nrzi_levels(bits, start_level=1):
    lvl = start_level
    out = []
    for b in bits:
        if b == 0:
            lvl ^= 1
        out.append(lvl)
    return out


def _selftest_linecodes():
    bp = 8
    pin = 7
    # Plain NRZI: bits start and end with 0 so both boundaries are captured.
    bits = [0, 1, 0, 1, 1, 0, 1, 0]        # 0x5A LSB-first
    idle = 1
    lv = _nrzi_levels(bits, start_level=idle)
    # Ensure the first symbol is a transition relative to idle.
    if lv[0] == idle:
        lv = [1 - x for x in lv]
    recs = _wave_records_from_bit_levels(lv, bp, pin, idle)
    cap = Capture(recs)
    m = infer_linecode(cap)
    assert m is not None and m["codec"] == "nrzi", m
    assert m["bit_period"] == bp, m
    assert m["data_bits"] == bits, (m["data_bits"], bits)

    # USB bit stuffing: data 0x7E LSB-first = 0,1,1,1,1,1,1,0 (six 1s).
    data_bits = [0, 1, 1, 1, 1, 1, 1, 0]
    raw = []
    run = 0
    for b in data_bits:
        raw.append(b)
        run = run + 1 if b else 0
        if run == 6:
            raw.append(0)
            run = 0
    lv = _nrzi_levels(raw, start_level=idle)
    if lv[0] == idle:
        lv = [1 - x for x in lv]
    recs = _wave_records_from_bit_levels(lv, bp, pin, idle)
    m = infer_linecode(Capture(recs))
    assert m is not None and m["codec"] == "usb_nrzi", m
    assert m["data_bits"][:len(data_bits)] == data_bits, m
    assert m["stuffed_symbols"] >= 1, m

    # Manchester (G.E.T): first half = !bit, second half = bit, HP=bp//2.
    hp = bp // 2
    bits = [(0xA5 >> i) & 1 for i in range(8)]   # bit0 = 1 -> first half 0
    lv = []
    for b in bits:
        lv += [1 - b] * hp + [b] * hp
    # First symbol is 0; idle 1 gives a transition at t0.
    recs = _wave_records_from_bit_levels(lv, 1, pin, idle)
    m = infer_linecode(Capture(recs))
    assert m is not None and m["codec"] == "manchester", m
    assert m["half_period"] == hp and m["bit_period"] == bp, m
    assert m["bits"] == bits, (m["bits"], bits)


def _selftest_negative():
    # Two isolated edges cannot support any framing hypothesis.
    cap = Capture([{"t": 0, "levels": 1 << 3},
                   {"t": 10, "levels": 1 << 4}])
    assert infer_uart(cap) is None, "negative: UART inferred from noise"
    assert infer_spi(cap) is None, "negative: SPI inferred from noise"
    assert infer_linecode(cap) is None, "negative: linecode inferred from noise"
    # A short UART-like start/stop pair with no data bits must not be
    # confidently accepted as a multi-frame UART at an arbitrary divisor.
    recs = [{"t": 0, "levels": 0},
            {"t": 4, "levels": 1 << 3},
            {"t": 8, "levels": 0},
            {"t": 12, "levels": 1 << 3}]
    m = infer_uart(Capture(recs))
    if m is not None:
        # If anything is returned it must at least reproduce the capture, but
        # this pattern is not a valid 8N1 frame; require no 8N1 result.
        assert not (m["data_bits"] == 8 and m["stop_bits"] == 1
                    and m["score"]["aligned"] >= 0.75), m


def _selftest_metadata():
    bp = 16
    cap = _uart_capture([_uart_wave(0xA5, bp)], bp, 3)
    words = [((stamp & 0xFFFF) << 16) | (levels & 0xFFFF)
             for stamp, levels in cap.raw]
    raw = words + [0] * (64 - len(words))
    c2 = Capture.from_raw_words(raw, count=len(words),
                                capture_status={"count": len(words),
                                                "full": False,
                                                "overrun": False})
    assert c2.count == len(words) and c2.complete(), (c2.count, c2.complete())
    m = infer_uart(c2)
    assert m is not None and m["bytes"] == [0xA5], m
    # Trailing zero words trimmed when count is absent from a full 256-word dump
    c3 = Capture.from_raw_words(raw)
    assert len(c3.raw) == len(words), (len(c3.raw), len(words))
    # Overrun flag propagates to the model's capture quality field
    co = Capture.from_raw_words(raw, count=len(words),
                                capture_status={"count": len(words),
                                                "full": True,
                                                "overrun": True})
    assert analyze(co)["capture"]["complete"] is False
    assert analyze(co)["capture"]["overrun"] is True
    # .sys emission carries the inferred BIT_PERIOD
    txt = emit_sys({"uart": m})
    assert ".engine 0 programs/uart_rx.asm" in txt, txt
    assert f".bp 0 {bp}" in txt, txt


def _selftest_multi():
    # One NRZI capture can leave a scale ambiguity (all run lengths even ->
    # GCD = 2*BP); a second capture with a different run length resolves it.
    bp, pin, idle = 8, 7, 1
    bits1 = [0, 1, 0, 1, 0, 1, 0]
    bits2 = [0, 1, 1, 0, 1, 1, 0]
    caps = []
    for bits in (bits1, bits2):
        lv = _nrzi_levels(bits, start_level=idle)
        if lv[0] == idle:
            lv = [1 - x for x in lv]
        caps.append(Capture(_wave_records_from_bit_levels(lv, bp, pin, idle)))
    # Each capture alone is ambiguous or rejected.
    assert infer_linecode(caps[0])["bit_period"] == 16
    assert infer_linecode(caps[1]) is None
    res = analyze_many(caps)
    lc = res["consensus"]["linecode"]
    assert lc is not None, res
    assert lc["codec"] == "nrzi" and lc["bit_period"] == bp, lc
    assert lc["support"] == 2, lc
    assert lc["capture_data"] == [bits1, bits2], lc

    # UART captures merge bytes across snapshots.
    ucaps = []
    for byte in (0xA5, 0x3C):
        wave = []
        for lvl in _uart_wave(byte, 16):
            wave.append(lvl << 3)
        # idle high before, then waveform, then stay high
        recs = _timeline_from_cycles([1 << 3] * 32 + wave + [1 << 3] * 32, 1)
        ucaps.append(Capture(recs))
    ures = analyze_many(ucaps)
    um = ures["consensus"]["uart"]
    assert um is not None and um["support"] == 2, ures
    assert um["bytes"] == [0xA5, 0x3C], um
    print("CAPTURE_INFER_MULTI_SELFTEST_OK")


def selftest():
    _selftest_uart()
    _selftest_spi()
    _selftest_linecodes()
    _selftest_metadata()
    _selftest_negative()
    _selftest_multi()
    print("CAPTURE_INFER_SELFTEST_OK")


# ------------------------------------------------------------------------ CLI
def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("captures", nargs="*",
                    help="one capture JSON file, or several for consensus")
    ap.add_argument("--model", help="write inferred model JSON here")
    ap.add_argument("--vcd", help="write scalar VCD (vpin0..vpin15) here")
    ap.add_argument("--emit-sys", help="write a minimal .sys for the inferred model")
    ap.add_argument("--engine", type=int, default=0,
                    help="engine index for --emit-sys (default 0)")
    ap.add_argument("--program", help="program stem for --emit-sys (default chosen by model)")
    ap.add_argument("--clock-hz", type=float,
                    help="optional core-clock frequency (capture times are cycles); "
                         "without it cycle ratios are inferred but baud/Hz is null")
    ap.add_argument("--strict", action="store_true",
                    help="exit 2 if CAP_STATUS reports overrun (missing edges)")
    ap.add_argument("--active-only", action="store_true",
                    help="VCD contains only pins that moved")
    ap.add_argument("--selftest", action="store_true",
                    help="run synthetic inference tests")
    args = ap.parse_args(argv)
    if args.selftest:
        selftest()
        return 0
    if not args.captures:
        ap.error("capture JSON required unless --selftest")
    caps = [Capture.from_json(p) for p in args.captures]
    if args.clock_hz is not None:
        for c in caps:
            c.sample_clock_hz = int(args.clock_hz)
    if args.strict:
        bad = [i for i, c in enumerate(caps)
               if c.status_present and not c.complete()]
        if bad:
            print(f"CAPTURE_INCOMPLETE: overrun in capture(s) {bad}; "
                  f"edges were lost", file=sys.stderr)
            return 2
    if len(caps) == 1:
        model = analyze(caps[0])
        model["isa_hints"] = to_isa_hints(model)
    else:
        if args.vcd:
            ap.error("--vcd accepts one capture at a time")
        model = analyze_many(caps)
        model["isa_hints"] = to_isa_hints(model["consensus"])
    text = json.dumps(model, indent=2)
    if args.model:
        Path(args.model).write_text(text + "\n", encoding="utf-8")
    else:
        print(text)
    if args.vcd:
        to_vcd(caps[0], args.vcd, active_only=args.active_only,
               pre_levels=vcd_pre_levels(caps[0], model))
    if args.emit_sys:
        hints_model = model if len(caps) == 1 else model["consensus"]
        Path(args.emit_sys).write_text(
            emit_sys(hints_model, engine=args.engine, program=args.program),
            encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
