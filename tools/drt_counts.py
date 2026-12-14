"""Per-pass detailed-routing violation counts, read from the router's own reports.

OpenROAD's stdout reaches the step log block-buffered, so anything that watches
the log can be an hour behind the router.  With ``DRT_SAVE_DRC_REPORT_ITERS=1``
(config.json) the router writes a violation report after every pass, and those
files are flushed when the pass ends.  They are the only current source.

The report is the one the router appends a pass number to, e.g. ``design.drc.3``
or ``drc_3.rpt``; the count is the number of ``violation type`` records in it.
The reports are preferred whenever any exist, because they are per-pass and
flushed when a pass ends: the step log also prints ``Number of violations = N``
during the initial route, so a list built from it starts a few entries *before*
pass 1 and silently shifts every pass number.  The log is now only the fallback
for a run that has no reports at all (an older run, or a pass still in flight).

    python3 tools/drt_counts.py <run_dir>    -> "count0 count1 ..."

Idea taken from the sibling project's ci/harden/drt_counts.py; the counting
rules are the same so the two projects' numbers stay comparable.
"""
import glob
import os
import re
import sys


def from_reports(run_dir):
    per = {}
    pattern = os.path.join(run_dir, "*-openroad-detailedrouting", "**", "*.drc*")
    for name in glob.glob(pattern, recursive=True):
        m = re.search(r"(\d+)\D*$", os.path.basename(name))
        if not m:
            continue
        text = open(name, errors="replace").read()
        per[int(m.group(1))] = len(re.findall(r"violation type", text))
    if not per:
        return []
    base = min(per)                     # the router may number passes from 0 or 1
    return [per[k] for k in sorted(per) if k - base < len(per)]


def from_log(run_dir):
    counts = []
    pattern = os.path.join(run_dir, "*-openroad-detailedrouting", "*.log")
    for name in glob.glob(pattern):
        text = open(name, errors="replace").read()
        counts += [int(x) for x in re.findall(r"Number of violations = (\d+)", text)]
    return counts


def counts(run_dir):
    reports, log = from_reports(run_dir), from_log(run_dir)
    return reports if reports else log


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit("usage: drt_counts.py <run_dir>")
    print(" ".join(str(x) for x in counts(sys.argv[1])))
