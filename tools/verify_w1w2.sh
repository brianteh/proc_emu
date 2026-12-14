#!/usr/bin/env bash
# verify_w1w2.sh — one-command re-verification of the Week-1 + Week-2 work.
#
# Runs, in order:
#   1. assembly of all six example programs
#   2. the full RTL-vs-golden co-simulation on Icarus      (7 suites)
#   3. the same suite on Verilator                         (7 suites)
#   4. the mutation checks                                 (4 mutants)
#   5. the synthesis probe on the IHP CMOS5L worst corner
#
# Usage (inside WSL):
#   bash tools/verify_w1w2.sh              # everything
#   bash tools/verify_w1w2.sh --no-synth   # skip the yosys probe (~2 min)
#   bash tools/verify_w1w2.sh --no-mutants # skip the mutation runs
#
# Exit status is 0 only if every requested section reports success.
set -uo pipefail

REPO=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)
RUN_SYNTH=1
RUN_MUTANTS=1
for arg in "$@"; do
  case "$arg" in
    --no-synth)   RUN_SYNTH=0 ;;
    --no-mutants) RUN_MUTANTS=0 ;;
    -h|--help)    sed -n '2,17p' "$0"; exit 0 ;;
    *) echo "unknown option: $arg" >&2; exit 2 ;;
  esac
done

source "$REPO/env.sh" >/dev/null

# env.sh sets PROTOEMU_REPO from its own location; an inherited value wins,
# else the root computed above is used. No hard-coded absolute path
# (AGENTS.md section 6): a root that does not exist is a named failure.
ROOT=${PROTOEMU_REPO:-$REPO}
if [ ! -d "$ROOT" ]; then
  echo "$(basename "$0"): repo root not found: $ROOT" >&2
  echo "  set PROTOEMU_REPO to the checkout to verify, or unset it to use $REPO" >&2
  exit 1
fi
export PROTOEMU_REPO=$ROOT
cd "$ROOT" || exit 1
bash "$REPO/sync_wsl.sh" >/dev/null || exit 1
mkdir -p build/logs
LOG=build/logs/verify_w1w2.log
: > "$LOG"

FAILED=0

section() {
  local title="$1"
  shift
  echo ""
  echo "=================================================================="
  echo " $title"
  echo "=================================================================="
  "$@" 2>&1 | tee -a "$LOG"
  local rc=${PIPESTATUS[0]}
  if [ "$rc" -ne 0 ]; then
    echo "!! section failed: $title (rc=$rc)" | tee -a "$LOG"
    FAILED=1
  fi
}

# ---------------------------------------------------------------- 1. Icarus
section "1/4  ASSEMBLE + ICARUS CO-SIMULATION" \
  bash "$REPO/tools/w1_build.sh"

ICARUS_TESTS=$(grep -oE 'TESTS=[0-9]+' "$LOG" | tail -1 | cut -d= -f2)
ICARUS_PASS=$(grep -oE 'PASS=[0-9]+' "$LOG" | tail -1 | cut -d= -f2)
ICARUS_FAIL=$(grep -oE 'FAIL=[0-9]+' "$LOG" | tail -1 | cut -d= -f2)
[ "${ICARUS_TESTS:-0}" -ge 7 ] && [ "${ICARUS_FAIL:-1}" -eq 0 ] || FAILED=1

# -------------------------------------------------------------- 2. Verilator
verilator_suite() {
  cd "$ROOT/verif/engine" || return 1
  bash "$REPO/tools/with_lock.sh" verif-engine \
    sh -c 'rm -rf sim_build results.xml && make -B SIM=verilator'
}
section "2/4  VERILATOR CO-SIMULATION" verilator_suite

VLT_TESTS=$(grep -oE 'TESTS=[0-9]+' "$LOG" | tail -1 | cut -d= -f2)
VLT_PASS=$(grep -oE 'PASS=[0-9]+' "$LOG" | tail -1 | cut -d= -f2)
VLT_FAIL=$(grep -oE 'FAIL=[0-9]+' "$LOG" | tail -1 | cut -d= -f2)
[ "${VLT_TESTS:-0}" -ge 7 ] && [ "${VLT_FAIL:-1}" -eq 0 ] || FAILED=1

# ---------------------------------------------------------------- 3. Mutants
if [ "$RUN_MUTANTS" -eq 1 ]; then
  section "3/4  MUTATION CHECKS (planted defects must turn the suite red)" \
    bash "$REPO/tools/w2_mutants.sh"
  grep -q 'ALL_MUTANTS_KILLED' "$LOG" || FAILED=1
else
  echo "(mutation checks skipped)" | tee -a "$LOG"
fi

# ----------------------------------------------------------------- 4. Synth
if [ "$RUN_SYNTH" -eq 1 ]; then
  section "4/4  SYNTHESIS PROBE (IHP SG13CMOS5L worst corner)" \
    bash "$REPO/tools/w1_build.sh" --synth
  if grep -q 'SYNTH_PROBE_SKIPPED_NO_PDK' "$LOG"; then
    SYNTH_SKIPPED=1
  elif ! grep -q 'SYNTH_PROBE_OK' "$LOG"; then
    FAILED=1
  fi
else
  echo "(synthesis probe skipped)" | tee -a "$LOG"
fi

# ------------------------------------------------------------------ verdict
echo ""
echo "=================================================================="
{
echo " VERDICT"
echo "=================================================================="
echo "  Icarus     TESTS=${ICARUS_TESTS:-?} PASS=${ICARUS_PASS:-?} FAIL=${ICARUS_FAIL:-?}"
echo "  Verilator  TESTS=${VLT_TESTS:-?} PASS=${VLT_PASS:-?} FAIL=${VLT_FAIL:-?}"
if [ "$RUN_MUTANTS" -eq 1 ]; then
  echo "  Mutants    $(grep -c 'MUTANT KILLED' "$LOG") killed / $(grep -c 'MUTANT ' "$LOG") run"
fi
if [ "$RUN_SYNTH" -eq 1 ]; then
  if [ "${SYNTH_SKIPPED:-0}" = 1 ]; then
    echo "  Synth      SKIPPED (no PDK; run on a machine with CIEL_PDK_ROOT)"
  else
    echo "  Synth      $(grep 'Chip area' "$LOG" | tail -1 | sed 's/^ *//')"
  fi
fi
echo "  Log        $ROOT/$LOG"
if [ "$FAILED" -eq 0 ]; then
  if [ "${SYNTH_SKIPPED:-0}" = 1 ]; then
    echo "  RESULT     ALL GREEN (synthesis skipped: no PDK)"
  else
    echo "  RESULT     ALL GREEN"
  fi
else
  echo "  RESULT     FAILURES PRESENT (see log)"
fi
} | tee -a "$LOG"
exit "$FAILED"
