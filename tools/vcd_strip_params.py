#!/usr/bin/env python3
"""
vcd_strip_params.py — remove `$var parameter` entries from a VCD.

iverilog emits every module parameter as a `$var parameter` declaration. Older
sigrok builds ignored unknown variable types; the sigrok-cli in this dev shell
(the 0.8.0-unstable build) aborts with "Unsupported signal type: 'parameter'"
and refuses the whole file, so the sigrok path in
`docs/EXTERNAL_CROSSCHECK.md` cannot be run against a fresh dump without this
step.

Nothing about the waveform changes: only declarations of compile-time
constants (plus their value changes, which carry no information about the pins)
are removed. Every real signal survives.

Usage: python3 tools/vcd_strip_params.py in.vcd out.vcd
"""
import re
import sys
from pathlib import Path


def main(argv):
    if len(argv) != 3:
        sys.exit("usage: vcd_strip_params.py <in.vcd> <out.vcd>")
    src, dst = Path(argv[1]), Path(argv[2])
    text = src.read_text(errors="replace")

    ids = set()
    out, i = [], 0
    # declarations: `$var parameter <type> <id> <name> [range] $end`
    for m in re.finditer(r"\$var\s+parameter\s+\S+\s+(\S+)\s+\S+", text):
        ids.add(m.group(1))

    lines = text.splitlines(keepends=True)
    skipping = False
    for line in lines:
        stripped = line.lstrip()
        if not skipping and stripped.startswith("$var") and " parameter " in stripped:
            skipping = not stripped.rstrip().endswith("$end")
            continue
        if skipping:
            if stripped.rstrip().endswith("$end"):
                skipping = False
            continue
        # scalar value change: `<id><value>`, vector: `b<bits> <id>`
        head = stripped.split()
        if head:
            token = head[-1] if head[0].startswith("b") else head[0][1:] or head[0]
            if token in ids or head[0].startswith(("0", "1")) and stripped[1:].strip() in ids:
                continue
        out.append(line)

    dropped = len(lines) - len(out)
    dst.write_text("".join(out))
    print(f"VCD_STRIP_OK dropped {dropped} line(s), {len(ids)} parameter signal(s) -> {dst}")


if __name__ == "__main__":
    main(sys.argv)
