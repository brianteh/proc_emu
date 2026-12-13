#!/usr/bin/env bash
# Environment for the Tiny Tapeout IHP CMOS5L flow (WSL, native Linux or nix).
# Source this before any tt_tool.py / make / cocotb command:
#   source env.sh          (from the repo root; every script does this itself)
#
# Under `nix develop` nothing here needs to be installed by hand: the
# simulators and cocotb 2.1.0 are already on PATH, there is no OSS CAD Suite
# directory and no venv, so those two blocks do nothing. Only the PDK paths
# and the repo root are set, which is what the flow scripts read.

# The repo root is the directory holding this file, so a checkout anywhere
# works. PROTOEMU_REPO overrides it for a script that must run elsewhere.
_env_dir="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
export PROTOEMU_REPO="${PROTOEMU_REPO:-$_env_dir}"

export PDK_ROOT="${PDK_ROOT:-$HOME/ttsetup/pdk}"
export PDK="${PDK:-ihp-sg13cmos5l}"
export LIBRELANE_TAG="${LIBRELANE_TAG:-3.1.0.dev8}"

# ciel stores the actual PDK files in a versioned directory; this hash matches
# the one pinned by the tt-gds-action precheck (ttihp27a). Point PDK_ROOT here
# for anything that reads the PDK files directly (GL sim, precheck).
export CIEL_PDK_ROOT="${CIEL_PDK_ROOT:-$HOME/ttsetup/pdk/ciel/ihp-sg13/versions/e73adb4045731ddec21634146d536380057f6a26}"

# A pip-managed venv, when one exists (the SETUP_*.md path). Nix supplies
# cocotb itself, so there is nothing to activate there.
if [ -z "${PROTOEMU_SKIP_VENV:-}" ] && [ -f "$HOME/ttsetup/venv/bin/activate" ]; then
  # shellcheck disable=SC1091
  source "$HOME/ttsetup/venv/bin/activate"
fi

# OSS CAD Suite, when it is installed the documented way.
if [ -d "$HOME/tools/oss-cad-suite/bin" ]; then
  case ":$PATH:" in
    *":$HOME/tools/oss-cad-suite/bin:"*) ;;
    *) export PATH="$HOME/tools/oss-cad-suite/bin:$PATH" ;;
  esac
fi

if [ -d "$PROTOEMU_REPO" ]; then
  cd "$PROTOEMU_REPO" || true
else
  echo "env: no working copy at $PROTOEMU_REPO" >&2
  echo "env:  Windows -> run sync_wsl.sh;  Linux -> clone the repo" >&2
fi
echo "env ready: PDK=$PDK PDK_ROOT=$PDK_ROOT librelane=$LIBRELANE_TAG repo=$PROTOEMU_REPO"
