#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""bench_hw.py — PC-side driver for the Z7-Lite JTAG/AXI hardware bench.

Runs z7010_bench_top on the FPGA and talks to bench_core over the existing
USB-JTAG cable via Xilinx XSDB (`JTAG2AXI` target). No Pico/header wiring is
needed: bench_core drives the chip's host SPI, plays cycle-accurate pin
patterns on vpins 0..12 and records all 19 vpins with cycle timestamps.

Usage:
  python fpga/bench_hw.py id
  python fpga/bench_hw.py read 0x0
  python fpga/bench_hw.py write 0x28 0x0008
"""

from __future__ import annotations

import json
import os
import queue
import re
import subprocess
import sys
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BUILD = ROOT / "build"

XSDB_DEFAULT = os.environ.get(
    "XSDB_BAT",
    r"D:\programs\Xilinx\Vivado\2024.1\bin\xsdb.bat",
)

# bench_core register map
A_ID = 0x00
A_STATUS = 0x04
A_CTRL = 0x08
A_SPI_TX = 0x10
A_SPI_CMD = 0x14
A_SPI_RX = 0x18
A_SPI_STAT = 0x1C
A_PAT_CTRL = 0x20
A_PAT_LEN = 0x24
A_PAT_MAN = 0x28
A_PAT_STAT = 0x2C
A_REC_CTRL = 0x30
A_REC_COUNT = 0x34
A_REC_STAT = 0x38
A_PINS = 0x3C
A_EXT_LOW = 0x40
A_PAT_MEM = 0x1000
A_REC_MEM = 0x5000

BENCH_ID = 0x5A374231
HOST_ID = 0x50450001


def tcl_hex(v: int) -> str:
    return f"0x{int(v) & 0xFFFFFFFF:x}"


class XsdbError(RuntimeError):
    pass


class Xsdb:
    """Persistent xsdb session with a line/queue reader for marker framing."""

    def __init__(self, xsdb_path: str = XSDB_DEFAULT, verbose: bool = False):
        self.verbose = verbose
        self._seq = 0
        self.proc = subprocess.Popen(
            [xsdb_path],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            encoding="utf-8",
            errors="replace",
            bufsize=1,
        )
        self._q: queue.Queue[str | None] = queue.Queue()
        self._reader = threading.Thread(target=self._read_loop, daemon=True)
        self._reader.start()
        self.log: list[str] = []
        self.send("connect", timeout=30.0)
        self._select_jtag_axi()
        self._define_procs()

    def _read_loop(self):
        assert self.proc.stdout is not None
        for line in self.proc.stdout:
            self._q.put(line)
        self._q.put(None)

    def _raw_send(self, lines: list[str], timeout: float = 20.0) -> list[str]:
        assert self.proc.stdin is not None
        self._seq += 1
        marker = f"__BENCH_MKR_{self._seq}__"
        payload = "".join(line.rstrip("\n") + "\n" for line in lines)
        payload += f'puts "{marker}"\n'
        self.proc.stdin.write(payload)
        self.proc.stdin.flush()
        out: list[str] = []
        deadline = time.monotonic() + timeout
        while True:
            rem = deadline - time.monotonic()
            if rem <= 0:
                raise XsdbError(
                    "timeout waiting for marker; output tail: "
                    + "".join(out[-20:])
                )
            try:
                line = self._q.get(timeout=rem)
            except queue.Empty:
                continue
            if line is None:
                raise XsdbError(
                    "xsdb closed stdout; output tail: " + "".join(out[-20:])
                )
            self.log.append(line)
            if self.verbose:
                sys.stderr.write(line)
            if marker in line:
                break
            out.append(line)
        return out

    def send(self, cmd: str, timeout: float = 20.0) -> list[str]:
        return self._raw_send(cmd.splitlines(), timeout=timeout)

    def _select_jtag_axi(self):
        out = self.send('puts "TGT=[targets]"', timeout=10.0)
        nums = []
        for line in out:
            m = re.search(r"(\d+)\s+JTAG2AXI\s*$", line)
            if m:
                nums.append(int(m.group(1)))
        if not nums:
            raise XsdbError(
                "JTAG2AXI target not found (is z7010_bench.bit programmed?); "
                "targets output:\n" + "".join(out)
            )
        self.target = nums[0]
        self.send(f"target {self.target}")

    def _define_procs(self):
        procs = """
proc bspi {cmd data} {
    mwr 0x10 $data
    mwr 0x14 $cmd
    while {1} {
        set st [mrd -value 0x1C]
        if {$st & 2} { break }
    }
    return [mrd -value 0x18]
}
proc bspi_w {addr data} {
    bspi [expr {$addr & 0x7F}] $data
    return ""
}
proc bspi_r {addr} {
    return [bspi [expr {0x80 | ($addr & 0x7F)}] 0]
}
proc bwait_pat {} {
    while {1} {
        set st [mrd -value 0x04]
        if {$st & 8} { break }
    }
    return $st
}
proc bwait_spi {} {
    while {1} {
        set st [mrd -value 0x1C]
        if {$st & 2} { break }
    }
    return $st
}
"""
        self._raw_send([line for line in procs.strip().splitlines()])

    def call_int(self, cmd: str, timeout: float = 30.0) -> int:
        out = self._raw_send(
            [f"set _bench_res [{cmd}]", 'puts "RES=$_bench_res"'],
            timeout=timeout,
        )
        for line in reversed(out):
            m = re.match(r"^RES=(-?0x[0-9a-fA-F]+|-?\d+)", line.strip())
            if m:
                return int(m.group(1), 0)
        raise XsdbError(f"no RES from {cmd!r}; output: {''.join(out[-10:])}")

    def read(self, addr: int) -> int:
        return self.call_int(f"mrd -value {tcl_hex(addr)}")

    def write(self, addr: int, value: int):
        self._raw_send([f"mwr {tcl_hex(addr)} {tcl_hex(value)}"])

    def read_many(self, base: int, count: int) -> list[int]:
        lines = [
            f'puts "REC{i} [mrd -value {tcl_hex(base + 4 * i)}]"'
            for i in range(count)
        ]
        out = self._raw_send(lines, timeout=max(30.0, count * 0.05))
        vals = {}
        for line in out:
            m = re.match(r"^REC(\d+)\s+(-?\d+|0x[0-9a-fA-F]+)", line.strip())
            if m:
                vals[int(m.group(1))] = int(m.group(2), 0)
        if len(vals) != count:
            raise XsdbError(f"short read_many: got {len(vals)}/{count}")
        return [vals[i] for i in range(count)]

    def write_many(self, base: int, values: list[int]):
        lines = [
            f"mwr {tcl_hex(base + 4 * i)} {tcl_hex(v)}"
            for i, v in enumerate(values)
        ]
        self._raw_send(lines, timeout=max(30.0, len(values) * 0.05))

    def batch_lines(self, lines: list[str], timeout: float = 60.0) -> list[str]:
        return self._raw_send(lines, timeout=timeout)

    def close(self):
        try:
            if self.proc.stdin:
                self.proc.stdin.write("exit\n")
                self.proc.stdin.flush()
            self.proc.wait(timeout=5)
        except Exception:
            self.proc.kill()


class Bench:
    def __init__(self, xsdb: Xsdb | None = None, verbose: bool = False):
        self.x = xsdb or Xsdb(verbose=verbose)

    # ------------------------------------------------------------- registers
    def read(self, addr: int) -> int:
        return self.x.read(addr)

    def write(self, addr: int, value: int):
        self.x.write(addr, value)

    def bench_id(self) -> int:
        return self.read(A_ID)

    def status(self) -> int:
        return self.read(A_STATUS)

    def pattern_idle(self, ext_low: int = 0):
        """Apply an idle pin level immediately (manual value + release)."""
        self.write(A_PAT_MAN, ext_low & 0x1FFF)
        self.write(A_PAT_CTRL, 0x2)   # abort: ext_low -> manual

    def dut_reset(self, hold_cycles: int = 4):
        # Hold the DUT in reset via BENCH_CTRL[1], then release. Also park
        # the pattern generator at all-released (ext_low=0) and clear the
        # recorder so each test starts from a known pin/bench state.
        self.write(A_CTRL, 0x2)
        self.write(A_CTRL, 0x0)
        self.pattern_idle(0)
        self.recorder_clear()

    # --------------------------------------------------------------- host SPI
    def spi_write(self, addr: int, data: int):
        self.x.batch_lines(
            [f"bspi_w {tcl_hex(addr & 0x7F)} {tcl_hex(data)}"]
        )

    def spi_read(self, addr: int) -> int:
        return self.x.call_int(f"bspi_r {tcl_hex(addr & 0x7F)}")

    def spi_xfer(self, cmd: int, data: int = 0) -> int:
        return self.x.call_int(
            f"bspi {tcl_hex(cmd & 0xFF)} {tcl_hex(data)}"
        )

    def load_engine(self, engine: int, stem: str, bp: int | None = None,
                    maps: dict | None = None, verify: bool = False):
        """Mirror verif/top/harness_top.load_engine through the real SPI."""
        from host_spi import load_program, in_map, out_map, scaled_bit_period

        words, cfg = load_program(BUILD, stem)
        if maps:
            cfg["map"] = {**cfg["map"], **maps}
        base = 0x10 + 0x10 * engine
        if bp is None:
            bp = scaled_bit_period(cfg["bit_period"], 50_000_000)
        lines = [f"bspi_w 0x{base + 0xD:02x} 0"]
        lines += [f"bspi_w 0x{base + 0xE:02x} {tcl_hex(w)}" for w in words]
        regs = [
            (base + 0x1, in_map(cfg)),
            (base + 0x3, bp),
            (base + 0x4, cfg.get("codec", 0)),
            (base + 0x5, cfg.get("crc_poly", 0) & 0xFFFF),
            (base + 0x6, cfg.get("crc_ctrl", 0)),
            (base + 0x8, cfg.get("crc_resid", 0) & 0xFFFF),
            (base + 0x0, ((cfg.get("crc_resid", 0) >> 16) & 0xFFFF) << 16
             | ((cfg.get("crc_poly", 0) >> 16) & 0xFFFF)),
            (base + 0xF, out_map(cfg)),
        ]
        lines += [f"bspi_w 0x{a:02x} {tcl_hex(v)}" for a, v in regs]
        self.x.batch_lines(lines, timeout=max(30.0, len(lines) * 0.02))
        if verify:
            got = self.spi_read(base + 0x1)
            if got != in_map(cfg):
                raise RuntimeError(
                    f"engine {engine} IN_MAP readback {got:#x} != {in_map(cfg):#x}"
                )
            got = self.spi_read(base + 0x3)
            if got != bp:
                raise RuntimeError(
                    f"engine {engine} BIT_PERIOD readback {got} != {bp}"
                )
        return words, cfg, bp

    def start_engine(self, engine: int):
        base = 0x10 + 0x10 * engine
        self.spi_write(base + 0x7, 0x0001)

    def stop_engine(self, engine: int):
        base = 0x10 + 0x10 * engine
        self.spi_write(base + 0x7, 0x0000)

    def push_tx(self, engine: int, byte: int):
        base = 0x10 + 0x10 * engine
        self.spi_write(base + 0x9, byte & 0xFF)

    def pop_rx(self, engine: int) -> int:
        base = 0x10 + 0x10 * engine
        return self.spi_read(base + 0xA) & 0xFFFFFFFF

    def rx_status(self, engine: int) -> int:
        base = 0x10 + 0x10 * engine
        return self.spi_read(base + 0xC)

    def tx_status(self, engine: int) -> int:
        base = 0x10 + 0x10 * engine
        return self.spi_read(base + 0xB)

    def route(self, index: int, value: int):
        self.spi_write(0x08 + index, value)

    def bridge_enable(self, mask: int):
        self.spi_write(0x07, mask)

    def host_status(self) -> int:
        return self.spi_read(0x01)

    def host_tx_push(self, byte: int):
        self.spi_write(0x03, byte & 0xFF)

    def host_rx_status(self) -> int:
        return self.spi_read(0x06)

    def host_rx_pop(self) -> int:
        return self.spi_read(0x04) & 0xFF

    # -------------------------------------------------------------- pattern
    @staticmethod
    def pattern_word(ext_low: int, hold_cycles: int) -> int:
        assert 1 <= hold_cycles <= 65536
        return (((ext_low & 0x1FFF) << 16) | ((hold_cycles - 1) & 0xFFFF)) & 0xFFFFFFFF

    def pattern_load(self, entries: list[tuple[int, int]]):
        """entries = [(ext_low[12:0], hold_cycles), ...]"""
        if not entries:
            raise ValueError("empty pattern")
        words = [self.pattern_word(lvl, hold) for lvl, hold in entries]
        self.x.write_many(A_PAT_MEM, words)

    def pattern_set_manual(self, ext_low: int):
        self.write(A_PAT_MAN, ext_low & 0x1FFF)

    def pattern_start(self, entries: list[tuple[int, int]] | None = None,
                      manual: int | None = None, wait: bool = True):
        if manual is not None:
            self.write(A_PAT_MAN, manual & 0x1FFF)
        if entries is not None:
            if len(entries) > 4096:
                raise ValueError("pattern too long for 4096-entry RAM")
            self.pattern_load(entries)
            self.write(A_PAT_LEN, len(entries))
        self.write(A_PAT_CTRL, 0x1)
        if wait:
            self.wait_pattern()

    def pattern_runs(self, levels: list[int], pin: int, hold_cycles: int,
                     initial_idle: int = 1) -> list[tuple[int, int]]:
        """Build a pattern with RLE merging for one pin driven at levels."""
        entries = []
        prev = None
        run = 0
        for lvl in levels:
            if lvl == prev:
                run += 1
                continue
            if prev is not None:
                entries.append((((~prev) & 1) << pin, run * hold_cycles))
            prev = lvl
            run = 1
        if prev is not None:
            entries.append((((~prev) & 1) << pin, run * hold_cycles))
        return entries

    def wait_pattern(self, timeout: float = 5.0):
        self.x.call_int("bwait_pat", timeout=timeout)

    # ------------------------------------------------------------- recorder
    def recorder_start(self):
        self.write(A_REC_CTRL, 0x1)

    def recorder_stop(self):
        self.write(A_REC_CTRL, 0x2)

    def recorder_clear(self):
        self.write(A_REC_CTRL, 0x4)

    def recorder_count(self) -> int:
        return self.read(A_REC_COUNT) & 0x1FFF

    def recorder_status(self) -> int:
        return self.read(A_REC_STAT) & 0x3

    def recorder_read(self, count: int | None = None) -> list[int]:
        if count is None:
            count = self.recorder_count()
        return self.x.read_many(A_REC_MEM, count)

    def pins_live(self) -> int:
        return self.read(A_PINS) & 0x7FFFF

    def recorder_events(self) -> list[dict]:
        """Decode recorder memory into absolute-cycle events.

        Each event: {"t": cycle relative to recorder start, "pins": raw19,
        "delta": raw delta field}. Entry 0 is the initial state at t=0.
        """
        words = self.recorder_read()
        events = []
        t = 0
        for i, w in enumerate(words):
            delta = (w >> 19) & 0x1FFF
            pins = w & 0x7FFFF
            if i > 0:
                t += delta
            events.append({"t": t, "delta": delta, "pins": pins})
        return events

    # ------------------------------------------------------------ DUT capture
    def capture_clear_arm(self):
        self.spi_write(0x0F, 0x02)
        self.spi_write(0x0F, 0x01)

    def capture_stop(self):
        self.spi_write(0x0F, 0x04)

    def capture_status(self) -> int:
        return self.spi_read(0x0F)

    def capture_dump(self, count: int) -> list[int]:
        # engine 2 base 0x30 + 0xE is the capture read pointer
        lines = []
        for i in range(count):
            lines.append(f'set _c [bspi_r 0x3E]; puts "CAPD{i}=$_c"')
        out = self.x.batch_lines(lines, timeout=max(30.0, count * 0.02))
        vals = {}
        for line in out:
            m = re.match(r"^CAPD(\d+)=(-?\d+|0x[0-9a-fA-F]+)", line.strip())
            if m:
                vals[int(m.group(1))] = int(m.group(2), 0)
        if len(vals) != count:
            raise RuntimeError(f"capture_dump got {len(vals)}/{count}")
        return [vals[i] for i in range(count)]


# --------------------------------------------------------------- CLI smoke
def main(argv=None) -> int:
    import argparse
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("-v", "--verbose", action="store_true")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("id")
    p = sub.add_parser("read")
    p.add_argument("addr", type=lambda s: int(s, 0))
    p = sub.add_parser("write")
    p.add_argument("addr", type=lambda s: int(s, 0))
    p.add_argument("value", type=lambda s: int(s, 0))
    p = sub.add_parser("host-id")
    p.add_argument("addr", type=lambda s: int(s, 0), nargs="?", default=0)
    p = sub.add_parser("status")
    args = ap.parse_args(argv)

    b = Bench(verbose=args.verbose)
    try:
        if args.cmd == "id":
            v = b.bench_id()
            print(f"BENCH_ID = 0x{v:08x}")
            if v != BENCH_ID:
                print(f"expected 0x{BENCH_ID:08x}", file=sys.stderr)
                return 1
        elif args.cmd == "status":
            st = b.status()
            print(f"BENCH_STATUS = 0x{st:08x}")
            print(f"  spi_busy={(st >> 0) & 1} spi_done={(st >> 1) & 1} "
                  f"pat_busy={(st >> 2) & 1} pat_done={(st >> 3) & 1} "
                  f"rec_active={(st >> 4) & 1} rec_full={(st >> 5) & 1} "
                  f"host_irq={(st >> 6) & 1} dut_rst_hold={(st >> 7) & 1}")
        elif args.cmd == "read":
            print(f"[0x{args.addr:x}] = 0x{b.read(args.addr):08x}")
        elif args.cmd == "write":
            b.write(args.addr, args.value)
            print(f"[0x{args.addr:x}] <- 0x{args.value:08x}")
        elif args.cmd == "host-id":
            v = b.spi_read(args.addr)
            print(f"host_spi[0x{args.addr:02x}] = 0x{v:08x}")
            if args.addr == 0 and v != HOST_ID:
                print(f"expected 0x{HOST_ID:08x}", file=sys.stderr)
                return 1
    finally:
        b.x.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
