#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""usb_sigrok_hw.py — run sigrok's usb_signalling decoder on a real-board trace.

Captures the hardened design's USB low-speed D+/D- pair-mode packet from the
Z7-Lite with the JTAG/AXI hardware bench (fpga/bench_hw.py), writes a scalar
VCD of D+ (vpin 8) / D- (vpin 9), rescales the 50 MHz cycle axis to USB
low-speed 1.5 Mbit/s, runs sigrok-cli usb_signalling (locally or in WSL),
and verifies the annotation stream with tools/sigrok_usb_pair.py check.

Run:
  python fpga/usb_sigrok_hw.py
"""

from __future__ import annotations

import os
import re
import shlex
import shutil
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(ROOT / "tools"))

from bench_hw import Bench, BUILD
from hw_bench_tests import RecView
import sigrok_usb_pair

DP_PIN, DM_PIN = 8, 9
USB_BP_CYCLES = 8          # usb_tx_pair.asm bit_period at 50 MHz
CLK_NS = 20                # 50 MHz PL clock


def capture_pair_view(b: Bench, payload: int = 0xFF) -> RecView:
    b.dut_reset()
    b.spi_write(0x0C, 1 << 9)          # D- (vpin 9) open-drain class
    b.load_engine(0, "usb_tx_pair", bp=USB_BP_CYCLES)
    codec = b.spi_read(0x14)
    if codec != 0x4215:
        raise RuntimeError(f"CODEC_CFG readback {codec:#x} != 0x4215")
    b.push_tx(0, payload)
    b.recorder_start()
    b.start_engine(0)
    time.sleep(0.02)
    b.recorder_stop()
    return RecView(b.recorder_events())


def pair_timeline(view: RecView):
    times = sorted({t for p in (DP_PIN, DM_PIN)
                    for t, _ in view.transitions(p)[1:]})

    def pair_at(t):
        return (view.level_at(DP_PIN, t), view.level_at(DM_PIN, t))

    return times, pair_at


def scaled_ps(cycles: int) -> int:
    """50 MHz cycles -> picoseconds, rescaled by 25/6 to 1.5 Mbit/s.

    One 8-cycle bit is 160 ns at 50 MHz; USB low-speed is 1/1.5e6 s =
    666.667 ns, so the time scale factor is (2e6/3)/160000 = 25/6.
    """
    return (cycles * 250_000 + 1) // 3


def write_vcd(view: RecView, path: Path) -> dict:
    times, pair_at = pair_timeline(view)
    # Find the J idle before the first J->K transition (first SYNC 0 edge).
    prev_pair = pair_at(0)
    j_start = 0 if prev_pair == (0, 1) else None
    k_start = None
    for t in times:
        pair = pair_at(t)
        if pair == prev_pair:
            continue
        if pair == (0, 1):
            j_start = t
        elif pair == (1, 0) and prev_pair == (0, 1):
            k_start = t
            break
        prev_pair = pair
    if k_start is None:
        raise RuntimeError("D+/D- never left idle J (no J->K SYNC edge)")
    if j_start is None:
        j_start = max(0, k_start - USB_BP_CYCLES)
    # Find EOP SE0 interval after the packet and the following return to J.
    in_se0 = False
    eop_j = None
    for t in times:
        if t <= k_start:
            continue
        pair = pair_at(t)
        if pair == (0, 0):
            in_se0 = True
        elif in_se0 and pair != (0, 0):
            eop_j = t
            break
    if eop_j is None:
        raise RuntimeError("no EOP SE0 observed in recorder trace")
    # Keep at least one J bit tail, but stop before a later transient
    # (the USB program releases D+ after HALT_IRQ, which appears as SE1 on
    # the pull-up pad model).
    next_change = next((t for t in times if t > eop_j), None)
    end_cycle = eop_j + USB_BP_CYCLES
    if next_change is not None and next_change <= end_cycle:
        end_cycle = next_change - 1
    if end_cycle <= eop_j:
        end_cycle = eop_j + 1

    start_cycle = j_start
    init_pair = pair_at(start_cycle)
    events = []
    for t in times:
        if t <= start_cycle or t > end_cycle:
            continue
        pair = pair_at(t)
        events.append((t, pair))

    out = [
        "$version",
        "Z7-Lite hardware bench USB-LS pair capture "
        "(50 MHz cycles, time-rescaled 25/6 to 1.5 Mbit/s)",
        "$end",
        "$timescale",
        "1ps",
        "$end",
        "$scope module tb_top $end",
        "$var wire 1 ! usb_dp $end",
        '$var wire 1 " usb_dm $end',
        "$upscope $end",
        "$enddefinitions $end",
        "#0",
        f"{init_pair[0]}!",
        f'{init_pair[1]}"',
    ]
    prev = init_pair
    for t, pair in events:
        t_ps = scaled_ps(t - start_cycle)
        out.append(f"#{t_ps}")
        if pair[0] != prev[0]:
            out.append(f"{pair[0]}!")
        if pair[1] != prev[1]:
            out.append(f'{pair[1]}"')
        prev = pair
    out.append(f"#{scaled_ps(end_cycle - start_cycle)}")
    path.write_text("\n".join(out) + "\n", encoding="utf-8")
    return {
        "start_cycle": start_cycle,
        "end_cycle": end_cycle,
        "events": len(events),
        "duration_ns_source": (end_cycle - start_cycle) * CLK_NS,
    }


def _to_wsl_path(p: Path) -> str:
    s = str(p.resolve())
    m = re.match(r"^([A-Za-z]):\\(.*)$", s)
    if m:
        return "/mnt/" + m.group(1).lower() + "/" + m.group(2).replace("\\", "/")
    return s.replace("\\", "/")


def run_sigrok(vcd: Path, log: Path, err: Path):
    local = shutil.which("sigrok-cli")
    if local:
        cmd = [local, "-i", str(vcd), "-I", "vcd",
               "-P", "usb_signalling:dp=usb_dp:dm=usb_dm:signalling=low-speed",
               "-A", "usb_signalling"]
    else:
        wsl = shutil.which("wsl.exe") or shutil.which("wsl")
        if not wsl:
            raise RuntimeError(
                "sigrok-cli not found locally and wsl.exe not found. "
                "Install sigrok-cli in this Python environment or in WSL "
                "(set SIGROK_WSL_DISTRO if needed).")
        distro = os.environ.get("SIGROK_WSL_DISTRO", "Ubuntu-22.04")
        wsl_vcd = _to_wsl_path(vcd)
        q = shlex.quote
        script = vcd.with_suffix(vcd.suffix + ".run.sh")
        script.write_text(
            "#!/usr/bin/env bash\n"
            'LOCAL="$HOME/sigrok-local"\n'
            'if [ -x "$LOCAL/usr/bin/sigrok-cli" ]; then\n'
            '  export LD_LIBRARY_PATH="$LOCAL/usr/lib/x86_64-linux-gnu'
            '${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}"\n'
            '  export SIGROKDECODE_DIR="$LOCAL/usr/share/libsigrokdecode/decoders"\n'
            '  SIGROK="$LOCAL/usr/bin/sigrok-cli"\n'
            'else\n'
            '  SIGROK="$(command -v sigrok-cli)"\n'
            'fi\n'
            'if [ -z "$SIGROK" ]; then\n'
            '  echo "sigrok-cli not installed in WSL" >&2; exit 127\n'
            'fi\n'
            'exec "$SIGROK" -i ' + q(wsl_vcd) + ' -I vcd -P '
            + q("usb_signalling:dp=usb_dp:dm=usb_dm:signalling=low-speed")
            + ' -A usb_signalling\n',
            encoding="utf-8", newline="\n")
        wsl_script = _to_wsl_path(script)
        cmd = [wsl, "-d", distro, "--", "bash", wsl_script]
    res = subprocess.run(cmd, capture_output=True, text=True, timeout=180)
    log.write_text(res.stdout, encoding="utf-8")
    err.write_text(res.stderr, encoding="utf-8")
    if res.returncode != 0:
        raise RuntimeError(
            f"sigrok-cli failed rc={res.returncode}: {res.stderr.strip()}")
    return res.stdout


def main() -> int:
    b = Bench()
    try:
        print(f"bench id 0x{b.bench_id():08x}, xsdb target {b.x.target}")
        view = capture_pair_view(b)
    finally:
        b.x.close()
    BUILD.mkdir(exist_ok=True)
    vcd = BUILD / "sigrok_hw_usb_pair.vcd"
    log = BUILD / "sigrok_hw_usb_pair.log"
    err = BUILD / "sigrok_hw_usb_pair.err"
    info = write_vcd(view, vcd)
    print(f"hardware capture: cycles {info['start_cycle']}..{info['end_cycle']} "
          f"({info['duration_ns_source'] * 25 // 6} ns after 25/6 rescale, "
          f"{info['events']} pin transitions)")
    print(f"sigrok VCD: {vcd}")
    run_sigrok(vcd, log, err)
    rc = sigrok_usb_pair.check(str(log))
    if rc != 0:
        print(f"sigrok log: {log}", file=sys.stderr)
        if err.exists() and err.read_text(encoding="utf-8").strip():
            print("sigrok stderr: " + err.read_text(encoding="utf-8").strip(),
                  file=sys.stderr)
        return rc
    print(f"HARDWARE_SIGROK_USB_LS_PASS (log {log})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
