#!/usr/bin/env python3
"""Where and what: a per-pass bottleneck report for a detailed-routing run.

`drt_counts.py` says how many, `drt_map.py` says roughly where, `drt_profile.py`
shows the trend.  This says *which area and which components*, in a form that can
be filed for every run and diffed between them:

  * region  - inside macro 0/1/2, the channels between them, the cell area above
              the band, the cell area right of it;
  * layer x type;
  * what the shapes are - signal vs signal, against the power grid, against a
              macro pin/obstruction;
  * the macro instances named in the records (e0/e1/e2);
  * the nets that appear most often;
  * the 10 hottest 100 x 100 um tiles.

Writes `<run_dir>/maps/focus-pass<N>.md` and appends one line to
`<run_dir>/maps/focus.md`, so a run leaves a bottleneck record behind.

    python3 tools/drt_focus.py runs/<tag> [--pass N] [--pdk-root DIR]
"""
from __future__ import annotations

import argparse
import collections
import glob
import json
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))


def reports(run_dir):
    found = {}
    for p in glob.glob(os.path.join(run_dir, "*-openroad-detailedrouting", "drt-run-*", "*.drc-*.rpt")):
        m = re.search(r"drc-(\d+)\.rpt$", p)
        if m:
            found[int(m.group(1))] = p
    return dict(sorted(found.items()))


def parse(path):
    out = []
    for chunk in open(path, errors="replace").read().split("violation type:")[1:]:
        kind = chunk.split("\n", 1)[0].strip()
        m = re.search(r"bbox = \(([-\d.]+), ([-\d.]+)\) - \(([-\d.]+), ([-\d.]+)\) on Layer (\w+)",
                      chunk)
        if not m:
            continue
        x0, y0, x1, y1 = map(float, m.groups()[:4])
        srcs = (re.search(r"srcs: (.*)", chunk) or [None, ""])[1].strip()
        out.append(dict(kind=kind, layer=m.group(5), x0=x0, y0=y0, x1=x1, y1=y1,
                        x=(x0 + x1) / 2, y=(y0 + y1) / 2, srcs=srcs))
    return out


def macro_rects(pdk_root):
    cfg = os.path.join(HERE, "..", "src", "config.json")
    data = json.load(open(cfg))
    rects = []
    for macro in data.get("MACROS", {}).values():
        size = None
        for lef in macro.get("lef", []):
            tail = lef.split("::", 1)[-1]
            hits = glob.glob(os.path.join(pdk_root, "**", os.path.basename(tail)), recursive=True)
            if hits:
                m = re.search(r"^\s*SIZE\s+([\d.]+)\s+BY\s+([\d.]+)\s*;",
                              open(hits[0], errors="replace").read(), re.M)
                if m:
                    size = (float(m.group(1)), float(m.group(2)))
                    break
        if not size:
            continue
        w, h = size
        for inst, props in macro.get("instances", {}).items():
            x, y = props["location"]
            rects.append((inst, x, y, x + w, y + h))
    return sorted(rects, key=lambda r: r[2])


def classify(x, y, rects):
    if not rects:
        return "unknown"
    x0, x1 = rects[0][1], rects[0][3]
    if x < x0:
        return "left margin"
    if x > x1:
        return "cell area right of the band"
    for i, (_, a, b, _, d) in enumerate(rects):
        if b <= y <= d:
            return f"inside macro {i}"
    for i in range(len(rects) - 1):
        top, nxt = rects[i][4], rects[i + 1][2]
        if top <= y <= nxt:
            return f"channel {i}"
    return "cell area above the band" if y > rects[-1][4] else "elsewhere"


def category(srcs):
    if "u_macro" in srcs:
        return "against a macro pin/obstruction"
    if "VPWR" in srcs or "VGND" in srcs:
        return "against the power grid"
    return "signal against signal"


def engine_of(srcs):
    m = re.findall(r"u_e([0-2])\b", srcs)
    return "e" + m[0] if m else "-"


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("run_dir")
    ap.add_argument("--pass", dest="pass_no", type=int, default=None)
    ap.add_argument("--pdk-root", default=os.environ.get("PDK_ROOT", os.path.expanduser("~/ttsetup/pdk")))
    ap.add_argument("--tile", type=float, default=100.0, help="hotspot tile size in um")
    args = ap.parse_args()

    reps = reports(args.run_dir)
    if not reps:
        sys.exit("no per-pass DRC reports")
    n = args.pass_no if args.pass_no is not None else max(reps)
    recs = parse(reps[n])
    rects = macro_rects(args.pdk_root)
    total = len(recs)

    regions = collections.Counter(classify(r["x"], r["y"], rects) for r in recs)
    layers = collections.Counter((r["layer"], r["kind"]) for r in recs)
    cats = collections.Counter(category(r["srcs"]) for r in recs)
    engines = collections.Counter(engine_of(r["srcs"]) for r in recs)
    nets = collections.Counter()
    for r in recs:
        for m in re.findall(r"net:(\S+)", r["srcs"]):
            nets[m] += 1
    tiles = collections.Counter((int(r["x"] // args.tile) * int(args.tile),
                                 int(r["y"] // args.tile) * int(args.tile)) for r in recs)

    out = []
    tag = os.path.basename(os.path.normpath(args.run_dir))
    out.append(f"# DRT bottleneck report - {tag}, pass {n}\n")
    out.append(f"{total} violations\n")
    out.append("## Where (region)\n")
    out.append("| region | count | share |")
    out.append("|---|---|---|")
    for reg, c in regions.most_common():
        out.append(f"| {reg} | {c} | {100 * c / total:.1f} % |")
    out.append("\n## What (layer x type)\n")
    out.append("| layer | type | count |")
    out.append("|---|---|---|")
    for (lay, kind), c in layers.most_common(10):
        out.append(f"| {lay} | {kind} | {c} |")
    out.append("\n## What it touches\n")
    out.append("| category | count | share |")
    out.append("|---|---|---|")
    for cat, c in cats.most_common():
        out.append(f"| {cat} | {c} | {100 * c / total:.1f} % |")

    out.append("\n## Region x what (the bottleneck cell)\n")
    cross = collections.Counter((classify(r["x"], r["y"], rects), category(r["srcs"])) for r in recs)
    out.append("| region | signal vs signal | vs power grid | vs macro pin/obstruction |")
    out.append("|---|---|---|---|")
    for reg, _ in regions.most_common():
        row = [cross.get((reg, k), 0) for k in
               ("signal against signal", "against the power grid", "against a macro pin/obstruction")]
        out.append(f"| {reg} | {row[0]} | {row[1]} | {row[2]} |")
    out.append("\n## Which engine's nets/instances appear\n")
    out.append("| engine | count |")
    out.append("|---|---|")
    for e, c in engines.most_common():
        out.append(f"| {e} | {c} |")
    out.append("\n## Hottest 100 um tiles\n")
    out.append("| x (um) | y (um) | region | count |")
    out.append("|---|---|---|---|")
    for (tx, ty), c in tiles.most_common(10):
        out.append(f"| {tx} | {ty} | {classify(tx + 50, ty + 50, rects)} | {c} |")
    out.append("\n## Most frequent nets (top 12)\n")
    for net, c in nets.most_common(12):
        out.append(f"- `{net}` - {c}")

    text = "\n".join(out) + "\n"
    maps = os.path.join(args.run_dir, "maps")
    os.makedirs(maps, exist_ok=True)
    dest = os.path.join(maps, f"focus-pass{n:02d}.md")
    open(dest, "w", encoding="utf-8").write(text)
    with open(os.path.join(maps, "focus.md"), "a", encoding="utf-8") as fh:
        top_region, top_c = regions.most_common(1)[0]
        fh.write(f"- pass {n}: {total} violations; worst region {top_region} "
                 f"({top_c}, {100 * top_c / total:.0f} %); "
                 f"worst layer {layers.most_common(1)[0][0][0]}; "
                 f"signal-vs-signal {cats.get('signal against signal', 0)}\n")

    print(text)
    print(f"written: {dest}")


if __name__ == "__main__":
    main()
