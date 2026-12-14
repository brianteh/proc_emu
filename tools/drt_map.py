#!/usr/bin/env python3
"""Map a detailed-routing pass: where the violations are, against what owns the layer.

The per-pass DRC reports (`DRT_SAVE_DRC_REPORT_ITERS=1`) carry every violation's
bbox and layer, and the PDN DEF carries the Metal4 stripes.  Drawing them
together answers the question the counts cannot: *is the residual hugging the
power stripes, or is it somewhere else now?*

    python3 tools/drt_map.py runs/sram_g8              # latest pass -> PNG
    python3 tools/drt_map.py runs/sram_g8 --grid       # contact sheet of the run
    python3 tools/drt_map.py runs/sram_g8 --pass 12    # one pass

Output goes to `<run_dir>/maps/` unless --out is given.  Nothing here touches
the flow: it only reads reports, the PDN DEF and src/config.json.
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
from matplotlib.patches import Rectangle              # noqa: E402

LAYER_COLOUR = {
    "Metal1": "#9467bd",
    "Metal2": "#1f77b4",
    "Metal3": "#ff7f0e",
    "Metal4": "#d62728",
    "TopMetal1": "#8c564b",
}
NET_COLOUR = {"VPWR": "#f4a3a3", "VGND": "#9aa4b0"}


def reports(run_dir):
    pattern = os.path.join(run_dir, "*-openroad-detailedrouting", "drt-run-*", "*.drc-*.rpt")
    found = {}
    for path in glob.glob(pattern):
        m = re.search(r"drc-(\d+)\.rpt$", path)
        if m:
            found[int(m.group(1))] = path
    return dict(sorted(found.items()))


def parse_report(path):
    recs = []
    for chunk in open(path, errors="replace").read().split("violation type:")[1:]:
        kind = chunk.split("\n", 1)[0].strip()
        m = re.search(
            r"bbox = \(([-\d.]+), ([-\d.]+)\) - \(([-\d.]+), ([-\d.]+)\) on Layer (\w+)", chunk
        )
        if not m:
            continue
        x0, y0, x1, y1 = map(float, m.groups()[:4])
        recs.append((kind, m.group(5), x0, y0, x1, y1))
    return recs


def resolve(path, pdk_root):
    if path.startswith("pdk_dir::"):
        tail = path.split("::", 1)[1]
        hits = glob.glob(os.path.join(pdk_root, "**", os.path.basename(tail)), recursive=True)
        return hits[0] if hits else None
    if path.startswith("dir::"):
        return os.path.join(os.path.dirname(__file__), "..", path.split("::", 1)[1])
    return path


def lef_size(lef_path):
    m = re.search(r"^\s*SIZE\s+([\d.]+)\s+BY\s+([\d.]+)\s*;", open(lef_path, errors="replace").read(),
                  re.M)
    return (float(m.group(1)), float(m.group(2))) if m else None


def macro_rects(run_dir, pdk_root):
    """FIXED macro instances from src/config.json, sized from their LEF."""
    cfg = os.path.join(os.path.dirname(__file__), "..", "src", "config.json")
    rects = []
    if not os.path.exists(cfg):
        return rects
    data = json.load(open(cfg))
    for name, macro in data.get("MACROS", {}).items():
        size = None
        for lef in macro.get("lef", []):
            p = resolve(lef, pdk_root)
            if p and os.path.exists(p):
                size = lef_size(p)
                if size:
                    break
        if not size:
            continue
        w, h = size
        for inst, props in macro.get("instances", {}).items():
            x, y = props["location"]
            rects.append((inst, x, y, x + w, y + h))
    return rects


def pdn_def(run_dir):
    hits = glob.glob(os.path.join(run_dir, "*project-extendpowerstripes", "tt_um_protoemu.def"))
    return hits[0] if hits else None


def straps_and_die(def_path):
    """(die_w, die_h, [(net, x_centre, width)]) in um, Metal4 only."""
    if not def_path or not os.path.exists(def_path):
        return None, None, []
    text = open(def_path, errors="replace").read().splitlines()
    die = None
    for line in text:
        m = re.match(r"DIEAREA \( 0 0 \) \( (\d+) (\d+) \)", line)
        if m:
            die = (int(m.group(1)) / 1000.0, int(m.group(2)) / 1000.0)
            break
    start = next((i for i, l in enumerate(text) if l.startswith("SPECIALNETS")), None)
    end = next((i for i, l in enumerate(text) if l.startswith("END SPECIALNETS")), None)
    straps = []
    if start is not None and end is not None:
        net = None
        for line in text[start:end]:
            s = line.strip()
            if s.startswith("- "):
                net = s.split()[1]
            m = re.search(r"Metal4\s+(\d+)\s+\+ SHAPE STRIPE \(\s*([\d.]+)\s", s)
            if m and net:
                straps.append((net, float(m.group(2)) / 1000.0, int(m.group(1)) / 1000.0))
    return (die[0] if die else None), (die[1] if die else None), straps


def draw(ax, recs, rects, straps, die, title, crop=None):
    width = die[0] or 1724.16
    height = die[1] or 710.64
    for net, x, w in straps:
        ax.add_patch(Rectangle((x - w / 2, 0), w, height, facecolor=NET_COLOUR.get(net, "#cccccc"),
                               edgecolor="none", alpha=0.35, zorder=0))
    for _, x0, y0, x1, y1 in rects:
        ax.add_patch(Rectangle((x0, y0), x1 - x0, y1 - y0, facecolor="none", edgecolor="black",
                               linewidth=0.9, zorder=2))
    by_layer = {}
    for kind, layer, x0, y0, x1, y1 in recs:
        by_layer.setdefault(layer, []).append(((x0 + x1) / 2, (y0 + y1) / 2))
    for layer, pts in sorted(by_layer.items(), key=lambda kv: -len(kv[1])):
        xs, ys = zip(*pts)
        ax.scatter(xs, ys, s=1.2, alpha=0.65, linewidths=0, c=LAYER_COLOUR.get(layer, "#444444"),
                   label=f"{layer} ({len(pts)})", zorder=3)
    ax.set_xlim(0, width)
    ax.set_ylim(0, height)
    if crop:
        ax.set_xlim(crop[0], crop[2])
        ax.set_ylim(crop[1], crop[3])
    ax.set_aspect("equal")
    ax.set_title(title, fontsize=9)
    ax.set_xlabel("x (µm)", fontsize=7)
    ax.set_ylabel("y (µm)", fontsize=7)
    ax.tick_params(labelsize=6)
    leg = ax.legend(loc="upper right", fontsize=6, markerscale=5, framealpha=0.85)
    leg.set_zorder(5)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("run_dir")
    ap.add_argument("--pass", dest="pass_no", type=int, default=None)
    ap.add_argument("--grid", action="store_true", help="one contact sheet instead of per-pass PNGs")
    ap.add_argument("--out", default=None)
    ap.add_argument("--pdk-root", default=os.environ.get("PDK_ROOT", os.path.expanduser("~/ttsetup/pdk")))
    ap.add_argument("--pdn-def", default=None, help="PDN DEF to take the Metal4 stripes from (default: inside run_dir)")
    ap.add_argument("--crop", nargs=4, type=float, metavar=("X0", "Y0", "X1", "Y1"),
                    help="zoom the plot to this window (um)")
    args = ap.parse_args()

    reps = reports(args.run_dir)
    if not reps:
        sys.exit(f"no per-pass DRC reports under {args.run_dir} (DRT_SAVE_DRC_REPORT_ITERS=1 needed)")

    rects = macro_rects(args.run_dir, args.pdk_root)
    die_w, die_h, straps = straps_and_die(args.pdn_def or pdn_def(args.run_dir))
    die = (die_w, die_h)
    out_dir = args.out or os.path.join(args.run_dir, "maps")
    os.makedirs(out_dir, exist_ok=True)

    counts = {n: len(parse_report(p)) for n, p in reps.items()}
    print(f"{len(reps)} reports, passes {min(reps)}..{max(reps)}, "
          f"macros {len(rects)}, straps {len(straps)}, die {die}")

    if args.grid:
        picks = list(reps)
        if len(picks) > 9:
            step = (len(picks) - 1) / 8
            picks = sorted({picks[round(i * step)] for i in range(9)})
        cols = 3
        rows = (len(picks) + cols - 1) // cols
        fig, axes = plt.subplots(rows, cols, figsize=(13, 3.1 * rows))
        axes = axes.ravel()
        for ax in axes[len(picks):]:
            ax.axis("off")
        for ax, n in zip(axes, picks):
            recs = parse_report(reps[n])
            draw(ax, recs, rects, straps, die, f"pass {n} — {len(recs)} violations")
        fig.tight_layout()
        dest = os.path.join(out_dir, "grid.png")
        fig.savefig(dest, dpi=140)
        print(dest)
        return

    picks = [args.pass_no] if args.pass_no is not None else [max(reps)]
    for n in picks:
        if n not in reps:
            sys.exit(f"no report for pass {n}; have {sorted(reps)}")
        recs = parse_report(reps[n])
        fig, ax = plt.subplots(figsize=(15.5, 6.6))
        draw(ax, recs, rects, straps, die, f"pass {n} — {len(recs)} violations", crop=args.crop)
        fig.tight_layout()
        tag = "" if not args.crop else "-crop"
        dest = os.path.join(out_dir, f"pass-{n:02d}{tag}.png")
        fig.savefig(dest, dpi=160)
        print(dest, counts[n])


if __name__ == "__main__":
    main()
