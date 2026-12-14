#!/usr/bin/env python3
"""Profile a detailed-routing run pass by pass: how many, of what, and where.

`tools/drt_counts.py` gives the count per pass and `tools/drt_map.py` one pass's
geometry.  This shows the *shape of the convergence*: which class is shrinking,
which is stuck, and whether a change moved the class it was aimed at.  On this
design that is the difference between "it is coming down" and "the number is
coming down but the macro band is not".

    python3 tools/drt_profile.py runs/<tag>
    python3 tools/drt_profile.py runs/<tag> --csv runs/<tag>/maps/profile.csv

Writes <run_dir>/maps/profile.png and prints the table.  Read-only.
"""
from __future__ import annotations

import argparse
import glob
import json
import os
import re
import sys

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt                       # noqa: E402

LAYERS = ("Metal4", "Metal3", "Metal2")


def reports(run_dir):
    pattern = os.path.join(run_dir, "*-openroad-detailedrouting", "drt-run-*", "*.drc-*.rpt")
    found = {}
    for path in glob.glob(pattern):
        m = re.search(r"drc-(\d+)\.rpt$", path)
        if m:
            found[int(m.group(1))] = path
    return dict(sorted(found.items()))


def macro_rows(pdk_root):
    cfg = os.path.join(os.path.dirname(__file__), "..", "src", "config.json")
    data = json.load(open(cfg))
    rows = []
    for macro in data.get("MACROS", {}).values():
        size = None
        for lef in macro.get("lef", []):
            tail = lef.split("::", 1)[-1]
            hits = glob.glob(os.path.join(pdk_root, "**", os.path.basename(tail)), recursive=True)
            if hits:
                m = re.search(r"^\s*SIZE\s+([\d.]+)\s+BY\s+([\d.]+)\s*;", open(hits[0], errors="replace").read(), re.M)
                if m:
                    size = (float(m.group(1)), float(m.group(2)))
                    break
        if not size:
            continue
        w, h = size
        for props in macro.get("instances", {}).values():
            x, y = props["location"]
            rows.append((x, y, x + w, y + h))
    return sorted(rows, key=lambda r: r[1])


def classify(cx, cy, rows):
    for i, (x0, y0, x1, y1) in enumerate(rows):
        if x0 <= cx <= x1:
            if y0 <= cy <= y1:
                return "macro"
    for i in range(len(rows) - 1):
        x0, _, x1, _ = rows[i]
        top, nxt = rows[i][3], rows[i + 1][1]
        if x0 <= cx <= x1 and top <= cy <= nxt:
            return "channel" if (nxt - top) < 0.5 * (rows[0][3] - rows[0][1]) else "open"
    x0, _, x1, _ = rows[0]
    if x0 <= cx <= x1 and cy > rows[-1][3]:
        return "above"
    if x0 <= cx <= x1 and cy < rows[0][1]:
        return "below"
    return "outside"


def parse(path):
    out = []
    for chunk in open(path, errors="replace").read().split("violation type:")[1:]:
        m = re.search(r"bbox = \(([-\d.]+), ([-\d.]+)\) - \(([-\d.]+), ([-\d.]+)\) on Layer (\w+)", chunk)
        if not m:
            continue
        x0, y0, x1, y1 = map(float, m.groups()[:4])
        srcs = re.search(r"srcs: (.*)", chunk)
        srcs = srcs.group(1) if srcs else ""
        power = any(k in srcs for k in ("VPWR", "VGND", "u_macro", "VDD", "VSS"))
        out.append((m.group(5), (x0 + x1) / 2, (y0 + y1) / 2, power))
    return out


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("run_dir")
    ap.add_argument("--pdk-root", default=os.environ.get("PDK_ROOT", os.path.expanduser("~/ttsetup/pdk")))
    ap.add_argument("--csv", default=None)
    ap.add_argument("--out", default=None)
    args = ap.parse_args()

    rows = macro_rows(args.pdk_root)
    reps = reports(args.run_dir)
    if not reps:
        sys.exit("no per-pass reports")
    if not rows:
        sys.exit("could not read the macro placements from src/config.json")

    series = []
    for n, path in reps.items():
        recs = parse(path)
        layers = {L: sum(1 for r in recs if r[0] == L) for L in LAYERS}
        regions = {"macro": 0, "channel": 0, "above": 0, "open": 0, "outside": 0, "below": 0}
        for _, cx, cy, _ in recs:
            regions[classify(cx, cy, rows)] += 1
        series.append(dict(pass_no=n, total=len(recs), **layers,
                           power=sum(1 for r in recs if r[3]),
                           signal=sum(1 for r in recs if not r[3]),
                           in_macro=regions["macro"], channel=regions["channel"],
                           above=regions["above"], outside=regions["outside"] + regions["open"] + regions["below"]))

    hdr = ("pass", "total", "M4", "M3", "M2", "signal", "power", "inMacro", "channel", "above", "elsewhere")
    print("{:>4} {:>6} {:>6} {:>6} {:>6} {:>6} {:>6} {:>8} {:>8} {:>6} {:>9}".format(*hdr))
    for s in series:
        print("{:>4} {:>6} {:>6} {:>6} {:>6} {:>6} {:>6} {:>8} {:>8} {:>6} {:>9}".format(
            s["pass_no"], s["total"], s["Metal4"], s["Metal3"], s["Metal2"],
            s["signal"], s["power"], s["in_macro"], s["channel"], s["above"], s["outside"]))

    out_dir = args.out or os.path.join(args.run_dir, "maps")
    os.makedirs(out_dir, exist_ok=True)
    if args.csv:
        with open(args.csv, "w") as fh:
            fh.write(",".join(hdr) + "\n")
            for s in series:
                fh.write(",".join(str(s[k]) for k in
                                  ("pass_no", "total", "Metal4", "Metal3", "Metal2", "signal", "power",
                                   "in_macro", "channel", "above", "outside")) + "\n")

    xs = [s["pass_no"] for s in series]
    fig, (ax1, ax2) = plt.subplots(2, 1, figsize=(13, 8), sharex=True)
    ax1.plot(xs, [s["total"] for s in series], color="black", linewidth=1.8, label="total")
    for layer, colour in zip(LAYERS, ("#d62728", "#ff7f0e", "#1f77b4")):
        ax1.plot(xs, [s[layer] for s in series], linewidth=1.1, color=colour, label=layer)
    ax1.set_ylabel("violations")
    ax1.set_title(os.path.basename(os.path.normpath(args.run_dir)) + ": convergence, by layer")
    ax1.grid(alpha=0.3)
    ax1.legend(fontsize=8, ncol=4)

    ax2.plot(xs, [s["in_macro"] for s in series], color="#8c564b", linewidth=1.4, label="inside a macro")
    ax2.plot(xs, [s["channel"] for s in series], color="#2ca02c", linewidth=1.4, label="channel between macros")
    ax2.plot(xs, [s["above"] for s in series], color="#9467bd", linewidth=1.4, label="above the band")
    ax2.plot(xs, [s["outside"] for s in series], color="#7f7f7f", linewidth=1.2, label="elsewhere")
    ax2.plot(xs, [s["signal"] for s in series], color="#d62728", linewidth=1.0, linestyle="--", label="signal vs signal")
    ax2.plot(xs, [s["power"] for s in series], color="#1f77b4", linewidth=1.0, linestyle="--", label="touches power/pin")
    ax2.set_xlabel("DRT optimisation pass")
    ax2.set_ylabel("violations")
    ax2.set_title("where they are, and what they touch")
    ax2.grid(alpha=0.3)
    ax2.legend(fontsize=8, ncol=3)
    dest = os.path.join(out_dir, "profile.png")
    fig.tight_layout()
    fig.savefig(dest, dpi=150)
    print(dest)


if __name__ == "__main__":
    main()
