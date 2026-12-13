#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""
results.py — turn cocotb's results.xml files into one machine-readable verdict.

The suites already write JUnit XML (`verif/engine/results.xml`,
`verif/top/results.xml`), and the mutant scripts decide "killed" from it
rather than from log text — for good reason: every passing run prints
"FAIL=0", which a grep-based check can read as a failure. This script exists
so a caller (a person, CI, or an agent) can do the same thing in one line.

Usage:
  python3 tools/results.py                # all suites that have results.xml
  python3 tools/results.py verif/top      # one suite
  python3 tools/results.py --json         # JSON only
  python3 tools/results.py --strict       # exit 1 unless every suite passed

Exit status: 1 if a suite is missing, unparsable, or has failures (with
--strict); 0 otherwise. A missing results.xml is reported as "missing", never
as a pass.
"""

import argparse
import json
import sys
from pathlib import Path
from xml.etree import ElementTree

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_SUITES = ["verif/engine", "verif/top"]


def _suite_name(path):
    parent = path.parent
    try:
        return str(parent.relative_to(ROOT))
    except ValueError:
        return str(parent)


def read_suite(path):
    """One results.xml -> a dict; never raises for malformed input."""
    name = _suite_name(path)
    if not path.is_file():
        return {"suite": name, "status": "missing", "tests": 0,
                "failures": 0, "skipped": 0, "names": [], "failed": []}
    try:
        root = ElementTree.parse(path).getroot()
    except ElementTree.ParseError as exc:
        return {"suite": name, "status": "unparsable",
                "error": str(exc), "tests": 0, "failures": 0,
                "skipped": 0, "names": [], "failed": []}

    # cocotb writes a <testsuite>; accept a <testsuites> wrapper too.
    cases = root.iter("testcase")
    names, failed, skipped = [], [], 0
    for case in cases:
        case_name = case.get("name") or "?"
        names.append(case_name)
        if case.find("failure") is not None or case.find("error") is not None:
            msg = ""
            for tag in ("failure", "error"):
                node = case.find(tag)
                if node is not None and node.get("message"):
                    msg = node.get("message").splitlines()[0][:200]
                    break
            failed.append({"name": case_name, "message": msg})
        if case.find("skipped") is not None:
            skipped += 1

    tests = len(names)
    status = "passed" if tests and not failed else (
        "failed" if failed else "empty")
    return {"suite": name, "status": status,
            "tests": tests, "failures": len(failed), "skipped": skipped,
            "names": names, "failed": failed}


def main(argv=None):
    ap = argparse.ArgumentParser(add_help=True)
    ap.add_argument("suites", nargs="*", default=None,
                    help="suite directories (default: verif/engine, verif/top)")
    ap.add_argument("--json", action="store_true", help="JSON only")
    ap.add_argument("--strict", action="store_true",
                    help="exit 1 unless every requested suite passed")
    args = ap.parse_args(argv)

    suites = args.suites or DEFAULT_SUITES
    out = [read_suite(ROOT / s / "results.xml") for s in suites]

    for item in out:
        if args.json:
            continue
        head = f"{item['suite']}: {item['status']}"
        if item["tests"]:
            head += f"  ({item['tests']} tests, {item['failures']} failed)"
        print(head)
        for f in item["failed"]:
            print(f"  FAIL {f['name']}: {f['message']}")

    if args.json:
        print(json.dumps(out, indent=2))

    if not args.strict:
        return 0
    bad = [i for i in out if i["status"] != "passed"]
    if bad:
        print(f"\nSTRICT: {len(bad)} suite(s) not passed: "
              + ", ".join(i["suite"] for i in bad), file=sys.stderr)
        return 1
    print(f"\nSTRICT: all {len(out)} suite(s) passed")
    return 0


if __name__ == "__main__":
    sys.exit(main())
