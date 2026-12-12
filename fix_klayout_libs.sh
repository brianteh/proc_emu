#!/usr/bin/env bash
# Fetch libruby3.0 and libpython3.10 (jammy builds) for the KLayout .deb,
# extract into the klayout-deb prefix, and verify KLayout + Ruby run.
set -euo pipefail
cd "$HOME/tools"

get_deb () {  # get_deb <url> <local-name>
  curl -sS -L -f -A "Mozilla/5.0" -o "$2" "$1"
  dpkg-deb -x "$2" klayout-deb
  echo "extracted $2"
}

get_deb "https://archive.ubuntu.com/ubuntu/pool/main/r/ruby3.0/libruby3.0_3.0.2-7ubuntu2.14_amd64.deb" ruby.deb

# Find the current libpython3.10 build in the pool (try https listing)
curl -sS -L -A "Mozilla/5.0" -o py.html "https://archive.ubuntu.com/ubuntu/pool/main/p/python3.10/"
PY_DEB=$(grep -o 'libpython3\.10[^"<]*amd64\.deb' py.html | sort -V | tail -1)
echo "python deb: $PY_DEB"
get_deb "https://archive.ubuntu.com/ubuntu/pool/main/p/python3.10/$PY_DEB" python.deb

export LD_LIBRARY_PATH="$HOME/tools/klayout-deb/usr/lib/x86_64-linux-gnu:$HOME/tools/klayout-deb/usr/lib/klayout"
"$HOME/tools/klayout-deb/usr/bin/klayout" -v
echo LIBS_OK
