#!/usr/bin/env bash
# Run the Tiny Tapeout precheck locally against the hardened GDS.
# For ihp-sg13cmos5l all checks are KLayout/Python (no Magic needed).
set -euo pipefail
REPO=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
source "$REPO/env.sh"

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
python precheck.py --gds "${PROTOEMU_REPO:-$HOME/asic/protoemu}/tt_submission/$TOP_MODULE.gds" --tech ihp-sg13cmos5l
echo PRECHECK_DONE
