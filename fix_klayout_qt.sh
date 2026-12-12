#!/usr/bin/env bash
# Download the last few jammy debs KLayout needs (Qt multimedia, mbedTLS),
# extract into the klayout-deb prefix, verify the binary runs.
set -euo pipefail
cd "$HOME/tools"

# jammy release + updates + universe indexes
curl -sS --retry 5 --retry-delay 2 -L -o Packages.release.gz "https://archive.ubuntu.com/ubuntu/dists/jammy/main/binary-amd64/Packages.gz"
curl -sS --retry 5 --retry-delay 2 -L -o Packages.universe.gz "https://archive.ubuntu.com/ubuntu/dists/jammy/universe/binary-amd64/Packages.gz"
cat Packages.release.gz Packages.universe.gz Packages.gz > Packages.all.gz

fetch_pkg () {  # fetch_pkg <package-name>
  P=$(zcat Packages.all.gz | awk -v p="$1" '$0 == "Package: " p, /^$/ {if ($1 == "Filename:") print $2}' | tail -1)
  if [ -z "$P" ]; then echo "package $1 not found in index"; return 1; fi
  echo "fetching $1 -> $P"
  curl -sS -L -f -A "Mozilla/5.0" -o "$1.deb" "https://archive.ubuntu.com/ubuntu/$P"
  dpkg-deb -x "$1.deb" klayout-deb
}

fetch_pkg libqt5multimedia5
fetch_pkg libqt5multimediawidgets5
fetch_pkg libmbedtls14
fetch_pkg libmbedx509-1
fetch_pkg libmbedcrypto7 || true   # transitive dep of libmbedtls14, may already resolve

export LD_LIBRARY_PATH="$HOME/tools/klayout-deb/usr/lib/x86_64-linux-gnu:$HOME/tools/klayout-deb/usr/lib/klayout"
echo "--- remaining missing libs:"
ldd klayout-deb/usr/bin/klayout 2>/dev/null | grep 'not found' || echo "(none)"
klayout-deb/usr/bin/klayout -v
echo KLAYOUT_READY
