#!/usr/bin/env bash
# w2_mutants.sh — mutation checks for the 2b datapath.
#
# Each mutant plants one defect in the RTL; the USB suite MUST go red.
# A mutant that survives means the corresponding check is not really
# testing anything.
#
# Two hard-won rules are enforced here (see docs/W2_PROGRESS.md F22):
#   * the mutation is applied by exact-string replacement and VERIFIED —
#     a pattern that does not occur (or a sed delimiter clash) aborts the
#     run instead of silently testing the unmodified design;
#   * "killed" is decided from results.xml (failures + errors > 0), not
#     from grepping the log — every passing run contains the text
#     "FAIL=0", which a grep-based check mistakes for a failure.
#
# Usage (inside WSL):  bash tools/w2_mutants.sh
# Exit status 0 only if every mutant is killed.
set -uo pipefail

REPO=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)
source "$REPO/env.sh" >/dev/null

# env.sh sets PROTOEMU_REPO from its own location; an inherited value wins,
# else the root computed above is used. No hard-coded absolute path
# (AGENTS.md section 6): a root that does not exist is a named failure.
ROOT=${PROTOEMU_REPO:-$REPO}
if [ ! -d "$ROOT" ]; then
  echo "$(basename "$0"): repo root not found: $ROOT" >&2
  echo "  set PROTOEMU_REPO to the checkout to mutate, or unset it to use $REPO" >&2
  exit 1
fi
export PROTOEMU_REPO=$ROOT
cd "$ROOT" || exit 1
bash "$REPO/sync_wsl.sh" >/dev/null

ENGINE=src/pe_engine.v
LOGDIR=build/logs
mkdir -p "$LOGDIR"
cp "$ENGINE" "$ENGINE.orig"
# A snapshot outside git, so the final check works even with uncommitted RTL.
SNAPSHOT=$(mktemp -d)
cp src/*.v "$SNAPSHOT"/ 2>/dev/null
restore_all() {
  cp "$ENGINE.orig" "$ENGINE" 2>/dev/null
  rm -f "$ENGINE.orig"
}
trap restore_all EXIT INT TERM

# apply_mutation <old> <new> [all]
# Exits non-zero (aborting the whole run) unless the replacement actually
# happened: exactly once by default, or at least once with "all".
apply_mutation() {
  python3 - "$ENGINE" "$1" "$2" "${3:-one}" <<'PY'
import sys
from pathlib import Path

path, old, new, mode = Path(sys.argv[1]), sys.argv[2], sys.argv[3], sys.argv[4]
src = path.read_text()
n = src.count(old)
if n == 0:
    sys.exit(f"FATAL: mutation pattern not found: {old!r}")
if mode == "one" and n != 1:
    sys.exit(f"FATAL: mutation pattern occurs {n} times (need 1): {old!r}")
path.write_text(src.replace(old, new))
print(f"  applied: {old!r} -> {new!r}  ({n} site(s))")
PY
}

# run_suite <logfile> — returns the number of failed+errored tests.
# 99 means the suite did not even produce results.xml (build/elab error,
# which also counts as a kill).
run_suite() {
  local log="$1"
  ( cd verif/engine && bash "$REPO/tools/with_lock.sh" verif-engine \
      sh -c 'rm -rf sim_build results.xml && make SIM=icarus COCOTB_TEST_MODULES=test_usb' ) \
    > "$log" 2>&1
  python3 - <<'PY'
# cocotb writes JUnit XML with no failures= attribute: a failed test is a
# <testcase> that CONTAINS a <failure> or <error> child. Count those.
import xml.etree.ElementTree as ET
try:
    root = ET.parse("verif/engine/results.xml").getroot()
except Exception:
    print(99)
    raise SystemExit
n = 0
for tc in root.iter("testcase"):
    if tc.find("failure") is not None or tc.find("error") is not None:
        n += 1
print(n)
PY
}

# Run the UNMUTATED suite first: if the suite cannot even build or one test
# is permanently erroring, every mutant below would be "killed" for the
# wrong reason and the run would claim success.
baseline_check() {
  local log="$LOGDIR/mutant_baseline.log"
  echo "=== baseline: the unmutated suite must be green first ==="
  local fails
  fails=$(run_suite "$log")
  if [ "${fails:-99}" -ne 0 ]; then
    echo "BASELINE NOT GREEN (failed/errored: $fails, log: $log)"
    echo "every mutant would be 'killed' for the wrong reason — aborting"
    exit 1
  fi
  echo "baseline: 0 failed tests (log: $log)"
}

mutate() {
  local name="$1" from="$2" to="$3" mode="${4:-one}"
  local log="$LOGDIR/mutant_$(echo "$name" | tr ' ' '_' | tr -cd 'A-Za-z0-9_').log"

  echo "------------------------------------------------------------------"
  echo "MUTANT: $name"
  apply_mutation "$from" "$to" "$mode" || {
    echo "MUTANT NOT APPLIED: $name — aborting (a check that cannot fail"
    echo "is worse than no check)"
    exit 1
  }
  fails=$(run_suite "$log")
  cp "$ENGINE.orig" "$ENGINE"          # restore before judging
  echo "  failed/errored tests: $fails   (log: $log)"
  # 99 is run_suite's "no results.xml": a build/elaboration error, i.e. the
  # environment is broken, not the mutant caught. Never report that as a kill.
  if [ "${fails:-99}" -eq 99 ]; then
    echo "MUTANT ERROR: $name — no results.xml (build or environment failure)"
    exit 1
  elif [ "${fails:-0}" -ge 1 ]; then
    echo "MUTANT KILLED: $name"
  else
    echo "MUTANT SURVIVED: $name — CHECK IS DEAD"
    exit 1
  fi
}

baseline_check

# 1. USB stuffer threshold 6 -> 5: a stuff bit inserted one bit early
mutate "USB stuff threshold off-by-one" \
  "3'd6   // USB: after six 1s" \
  "3'd5   // USB: after six 1s"

# 2. NRZI decode inverted: a transition now decodes as 1
mutate "NRZI decode inverted" \
  "decoded = ~edge_seen;" \
  "decoded = edge_seen;"

# 3. CRC fed with inverted data bits
mutate "CRC feed inverted" \
  "crc <= crc_step(crc, decoded) & crc_mask;" \
  "crc <= crc_step(crc, ~decoded) & crc_mask;"

# 4. destuffer threshold 6 -> 5 (both USB and CAN branches)
mutate "destuffer threshold off-by-one" \
  "rx_rle >= stuff_thr" \
  "rx_rle >= stuff_thr - 1" \
  all

echo "------------------------------------------------------------------"
# The suite must be byte-identical to where it started: a crashed or
# interrupted run must not leave mutated RTL in the tree.
for f in src/*.v; do
  cmp -s "$f" "$SNAPSHOT/$(basename "$f")" || {
    echo "SRC NOT RESTORED: $f — copying the baseline back"
    cp "$SNAPSHOT/$(basename "$f")" "$f"
  }
done
rm -rf "$SNAPSHOT"
echo "ALL_MUTANTS_KILLED"
