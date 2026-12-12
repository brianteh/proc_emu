#!/usr/bin/env bash
# Find + download the current jammy libpython3.10 deb via the Packages index,
# extract it into the klayout-deb prefix, verify KLayout runs with Ruby.
set -euo pipefail
cd "$HOME/tools"

curl -sS -L -o Packages.gz "https://archive.ubuntu.com/ubuntu/dists/jammy-updates/main/binary-amd64/Packages.gz"
PY_PATH=$(zcat Packages.gz | awk '/^Package: libpython3.10$/,/^$/' | awk '/^Filename:/ {print $2}' | tail -1)
echo "pool path: $PY_PATH"
curl -sS -L -f -A "Mozilla/5.0" -o python.deb "https://archive.ubuntu.com/ubuntu/$PY_PATH"
dpkg-deb -x python.deb klayout-deb
echo "extracted python.deb"

export LD_LIBRARY_PATH="$HOME/tools/klayout-deb/usr/lib/x86_64-linux-gnu:$HOME/tools/klayout-deb/usr/lib/klayout"
"$HOME/tools/klayout-deb/usr/bin/klayout" -v
echo LIBS_OK
