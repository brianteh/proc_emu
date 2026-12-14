#!/usr/bin/env bash
# DEPRECATED. This is pre-Nix WSL setup (venv + a fixed ~/asic/protoemu copy)
# and is kept only as archaeology; TRIAGE.md \u00a75 lists it as dead weight.
# Use `nix develop` (or `direnv allow`) instead -- docs/SETUP_NIX.md.
set -euo pipefail

source ~/ttsetup/venv/bin/activate
cd ~/asic/protoemu

uv pip install -r tt/requirements.txt librelane==3.1.0.dev8
python - <<'EOF'
import librelane
print("librelane", librelane.__version__)
EOF
echo SETUP_OK
