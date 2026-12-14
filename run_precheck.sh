#!/usr/bin/env bash
# Run the Tiny Tapeout precheck locally against the hardened GDS.
# For ihp-sg13cmos5l all checks are KLayout/Python (no Magic needed).
set -euo pipefail
REPO=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
source "$REPO/env.sh"

# env.sh exports PROTOEMU_REPO (the directory holding env.sh) unless one was
# inherited; this script sits at the top level, so its own directory IS the
# repo root. PROTOEMU_REPO wins, else the root computed above. No hard-coded
# absolute path (AGENTS.md section 6): a root that does not exist is a NAMED
# failure, not a blind `cd` into nothing.
ROOT=${PROTOEMU_REPO:-$REPO}
if [ ! -d "$ROOT" ]; then
  echo "$(basename "$0"): repo root not found: $ROOT" >&2
  echo "  set PROTOEMU_REPO to the checkout to precheck, or unset it to use $REPO" >&2
  exit 1
fi
export PROTOEMU_REPO=$ROOT
cd "$ROOT" || exit 1

TOP_MODULE=$(./tt/tt_tool.py --pdk "$PDK" --print-top-module)
echo "TOP_MODULE=$TOP_MODULE"

# 1) Package the submission (GDS + LEF + netlist + info.yaml) in the MAIN venv
./tt/tt_tool.py --pdk "$PDK" --create-tt-submission 2>&1 | tail -5

# 2) Run the precheck in a dedicated venv (pinned klayout >=0.30.8,<0.31)
if [ ! -f "$HOME/ttsetup/precheck-venv/bin/activate" ]; then
  uv venv --python 3.12 "$HOME/ttsetup/precheck-venv"
fi
source "$HOME/ttsetup/precheck-venv/bin/activate"
uv pip install -r tt/precheck/requirements.txt
python -c "import gdstk, klayout; print('gdstk', gdstk.__version__, '/ klayout', klayout.__version__)"

export PDK_ROOT="$CIEL_PDK_ROOT"
# ~/tools/klayout-bin/klayout: deb-extracted KLayout 0.30.14 with Ruby support
# (the .drc decks are Ruby macros; conda-forge klayout is Python-only).
# Appended so nothing shadows the precheck venv's python.
export PATH="$PATH:$HOME/tools/klayout-bin"
cd tt/precheck
python precheck.py --gds "$ROOT/tt_submission/$TOP_MODULE.gds" --tech ihp-sg13cmos5l
echo PRECHECK_DONE
