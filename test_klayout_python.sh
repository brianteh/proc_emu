#!/usr/bin/env bash
# Test whether the embedded Python honors PYTHONHOME / alternate overrides.
set -uo pipefail
R=/home/twj/tools/klayout-deb
export LD_LIBRARY_PATH="$R/lib/x86_64-linux-gnu:$R/usr/lib/x86_64-linux-gnu:$R/usr/lib/klayout"

echo "--- stdlib present?"
ls "$R/usr/lib/python3.10/" 2>/dev/null | head -8
ls -d "$R/usr/lib/python3.10/encodings" 2>/dev/null || echo "NO encodings dir"

echo "--- test: PYTHONHOME inline"
PYTHONHOME="$R/usr" "$R/usr/bin/klayout" -b -r /tmp/probe.rb 2>&1 | tail -5

echo "--- test: PYTHONHOME + PYTHONPATH"
PYTHONHOME="$R/usr" PYTHONPATH="$R/usr/lib/python3.10" "$R/usr/bin/klayout" -b -r /tmp/probe.rb 2>&1 | tail -5
