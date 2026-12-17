#!/usr/bin/env python3
"""Prepare and check the USB-LS pair waveform for sigrok `usb_signalling`.

Two subcommands:

  prepare  Extract the resolved D+/D- pins (`usb_dp`, `usb_dm` scalar probes
           in verif/top/tb_top.v) from the fst_to_vcd.py output into a
           scalar-only VCD and rescale its time axis to real USB low-speed
           1.5 Mbit/s.

           Why rescale: the cocotb top bench runs the chip at the model's
           10 ns clock with BIT_PERIOD = 8 -> 80 ns/bit = 12.5 Mbit/s (the
           program comment says BP=40 at 60 MHz is the real 1.5 Mbit/s
           point).  sigrok's `usb_signalling` low-speed option computes its
           sample bit-width from the fixed 1.5 Mbit/s rate
           (samplerate / 1500000), so the VCD time axis must be stretched by
           25/3.  We express the result in ns (samplerate 1 GHz) to keep the
           capture small: target_ns = round(source_ps * 25 / 3000).

  check    Verify the sigrok-cli annotation log: SYNC=0x01, PID=0x03,
           payload=0xFF, CRC-16/CCITT = 0xB00F, 6-ones USB stuffing, one
           stuff bit, and a single SOP/EOP with no error annotation.
"""
from __future__ import annotations

import argparse
import binascii
import re
import sys
from pathlib import Path

SOURCE_RATE_FACTOR = (25, 3000)  # source ps -> target ns (12.5 -> 1.5 Mbit/s)


def _var_ids(lines: list[str]) -> dict[str, str]:
    ids: dict[str, str] = {}
    pat = re.compile(r"^\$var\s+\S+\s+1\s+(\S+)\s+(usb_dp|usb_dm)\s+\$end$")
    for line in lines:
        m = pat.match(line.strip())
        if m:
            ids[m.group(2)] = m.group(1)
    if set(ids) != {"usb_dp", "usb_dm"}:
        raise SystemExit(f"prepare: usb_dp/usb_dm scalar probes not found "
                         f"in VCD header (found {sorted(ids)})")
    return ids


def _scale_ps_to_ns(ps: int) -> int:
    num, den = SOURCE_RATE_FACTOR
    return (ps * num + den // 2) // den


def prepare(src: str, dst: str) -> int:
    lines = Path(src).read_text().splitlines()
    ids = _var_ids(lines)
    in_defs = True
    t_ps = 0
    max_ps = 0
    events: list[tuple[int, str, str]] = []
    for line in lines:
        s = line.strip()
        if in_defs:
            if s.startswith("$enddefinitions"):
                in_defs = False
            continue
        if not s or s.startswith("$"):
            continue
        if s.startswith("#"):
            t_ps = int(s[1:])
            if t_ps > max_ps:
                max_ps = t_ps
            continue
        if len(s) >= 2 and s[0] in "01xzXZ":
            ident = s[1:]
            for name, vid in ids.items():
                if ident == vid:
                    events.append((t_ps, s[0], name))
                    break
    if not events:
        raise SystemExit("prepare: no usb_dp/usb_dm events found")
    if any(v not in "01" for _, v, _ in events):
        raise SystemExit("prepare: usb_dp/usb_dm contains X/Z values")

    out = [
        "$version",
        "tools/sigrok_usb_pair.py: scalar usb_dp/usb_dm, rescaled 25/3 to 1.5 Mbit/s",
        "$end",
        "$timescale",
        "1ns",
        "$end",
        "$scope module tb_top $end",
        "$var wire 1 ! usb_dp $end",
        '$var wire 1 " usb_dm $end',
        "$upscope $end",
        "$enddefinitions $end",
    ]
    cur_t: int | None = None
    chunk: list[str] = []
    prev: dict[str, str] = {}

    def emit(tt: int) -> None:
        if chunk:
            out.append(f"#{tt}")
            out.extend(chunk)
            chunk.clear()

    for ps, val, name in events:
        t = _scale_ps_to_ns(ps)
        if cur_t is None:
            cur_t = t
        if t != cur_t:
            emit(cur_t)
            cur_t = t
        if prev.get(name) != val:
            vcd_id = "!" if name == "usb_dp" else '"'
            chunk.append(f"{val}{vcd_id}")
            prev[name] = val
    emit(cur_t if cur_t is not None else 0)
    end_t = _scale_ps_to_ns(max_ps)
    if end_t > (cur_t if cur_t is not None else 0):
        out.append(f"#{end_t}")
    Path(dst).write_text("\n".join(out) + "\n")
    print(f"sigrok VCD written: {dst} ({len(events)} pin events, "
          f"{end_t} ns, 25/3 time scale to 1.5 Mbit/s)")
    return 0


def _bits_of(byte: int) -> list[int]:
    return [(byte >> (7 - i)) & 1 for i in range(8)]


def _stuff_stream(bits: list[int]) -> list[str]:
    out: list[str] = []
    run = 0
    for b in bits:
        out.append(str(b))
        run = run + 1 if b else 0
        if run == 6:
            out.append("0")
            run = 0
    return out


def _destuff(bits: list[str]) -> list[int]:
    out: list[int] = []
    run = 0
    for ch in bits:
        b = int(ch)
        if run == 6:
            if b != 0:
                raise ValueError("stuff error: expected 0 after six 1s")
            run = 0
            continue
        out.append(b)
        run = run + 1 if b else 0
    return out


def _expected() -> tuple[list[str], int, int, int]:
    pid, payload = 0x03, 0xFF
    crc = binascii.crc_hqx(bytes([0x01, pid, payload]), 0xFFFF)
    logical = (_bits_of(0x01) + _bits_of(pid) + _bits_of(payload) +
               _bits_of(crc >> 8) + _bits_of(crc & 0xFF))
    return _stuff_stream(logical), pid, payload, crc


def check(log_path: str) -> int:
    text = Path(log_path).read_text()
    tokens: list[str] = []
    pat = re.compile(r"usb_signalling-\d+:\s*(.*)$")
    for line in text.splitlines():
        m = pat.search(line)
        if m:
            tokens.append(m.group(1).strip())
    bits: list[str] = []
    stuffs = 0
    sops = eops = 0
    errors: list[str] = []
    symbols: list[str] = []
    for tok in tokens:
        if tok in ("0", "1"):
            bits.append(tok)
        elif tok.startswith("Stuff bit"):
            bits.append("0")
            stuffs += 1
        elif tok == "SOP":
            sops += 1
        elif tok == "EOP":
            eops += 1
        elif tok in ("J", "K", "SE0", "SE1"):
            symbols.append(tok)
        elif "error" in tok.lower() or "err" in tok.lower():
            errors.append(tok)
        else:
            errors.append(f"unexpected annotation: {tok!r}")
    expected, pid, payload, crc = _expected()
    problems: list[str] = []
    if not tokens:
        problems.append("sigrok produced no usb_signalling annotations")
    if sops != 1:
        problems.append(f"SOP count {sops} != 1")
    if eops != 1:
        problems.append(f"EOP count {eops} != 1")
    if errors:
        problems.append(f"decoder error annotations: {errors[:5]}")
    if stuffs != 1:
        problems.append(f"stuff-bit count {stuffs} != 1")
    if bits != expected:
        problems.append(
            f"decoded stream mismatch: got {''.join(bits)!r}, "
            f"expected {''.join(expected)!r}")
    parsed = None
    if not problems:
        logical = _destuff(bits)
        if len(logical) != 40:
            problems.append(f"destuffed length {len(logical)} != 40")
        else:
            sync = int("".join(map(str, logical[0:8])), 2)
            rpid = int("".join(map(str, logical[8:16])), 2)
            rpay = int("".join(map(str, logical[16:24])), 2)
            rcrc = int("".join(map(str, logical[24:40])), 2)
            parsed = (sync, rpid, rpay, rcrc)
            if (sync, rpid, rpay, rcrc) != (0x01, pid, payload, crc):
                problems.append(
                    f"fields sync={sync:#04x} pid={rpid:#04x} "
                    f"payload={rpay:#04x} crc={rcrc:#06x}, expected "
                    f"0x01/{pid:#04x}/{payload:#04x}/{crc:#06x}")
    if problems:
        for p in problems:
            print(f"sigrok usb_signalling FAIL: {p}", file=sys.stderr)
        print(f"sigrok usb_signalling FAIL: {len(tokens)} annotations, "
              f"{len(bits)} bits, symbols={symbols[:8]}", file=sys.stderr)
        return 1
    assert parsed is not None
    sync, rpid, rpay, rcrc = parsed
    print(
        "sigrok usb_signalling PASS: SOP + "
        f"{len(bits)} wire bits ({len(bits) - stuffs} data + "
        f"{stuffs} stuff bit) + EOP; SYNC={sync:08b} PID={rpid:#04x} "
        f"DATA={rpay:#04x} CRC16={rcrc:#06x} (crc_hqx match); "
        f"{len(symbols)} J/K/SE0 symbols")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("prepare")
    p.add_argument("src")
    p.add_argument("dst")
    c = sub.add_parser("check")
    c.add_argument("log")
    args = ap.parse_args()
    if args.cmd == "prepare":
        return prepare(args.src, args.dst)
    return check(args.log)


if __name__ == "__main__":
    raise SystemExit(main())
