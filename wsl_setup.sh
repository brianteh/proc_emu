#!/usr/bin/env bash
# One-time setup for the Tiny Tapeout IHP flow inside WSL (kali-linux).
set -euo pipefail

source ~/ttsetup/venv/bin/activate
cd ~/asic/protoemu

uv pip install -r tt/requirements.txt librelane==3.1.0.dev8
python - <<'EOF'
import librelane
print("librelane", librelane.__version__)
EOF
echo SETUP_OK
