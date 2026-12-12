#!/usr/bin/env bash
# Extract jammy libexpat1 (newer expat with XML_SetHashSalt16Bytes) so the
# bundled libpython3.10 resolves, then verify KLayout runs.
set -euo pipefail
cd "$HOME/tools"

P=$(zcat Packages.all.gz | awk -v p="libexpat1" '$0 == "Package: " p, /^$/ {if ($1 == "Filename:") print $2}' | tail -1)
echo "fetching libexpat1 -> $P"
curl -sS -L -f -A "Mozilla/5.0" -o libexpat1.deb "https://archive.ubuntu.com/ubuntu/$P"
dpkg-deb -x libexpat1.deb klayout-deb

export LD_LIBRARY_PATH="$HOME/tools/klayout-deb/usr/lib/x86_64-linux-gnu:$HOME/tools/klayout-deb/usr/lib/klayout"
echo "--- remaining missing libs:"
ldd klayout-deb/usr/bin/klayout 2>/dev/null | grep 'not found' || echo "(none)"
klayout-deb/usr/bin/klayout -v
echo KLAYOUT_READY
