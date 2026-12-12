#!/usr/bin/env bash
# Fetch the Ruby 3.0 stdlib and expose it via RUBYLIB, then re-probe.
set -euo pipefail
cd "$HOME/tools"

P=$(zcat Packages.all.gz | awk -v p="ruby3.0" '$0 == "Package: " p, /^$/ {if ($1 == "Filename:") print $2}' | tail -1)
echo "fetching ruby3.0 -> $P"
curl -sS -L -f -A "Mozilla/5.0" -o ruby3.0.deb "https://archive.ubuntu.com/ubuntu/$P"
dpkg-deb -x ruby3.0.deb klayout-deb
ls klayout-deb/usr/lib/ruby/3.0.0/ | head -4

# Refresh launcher with RUBYLIB
cat > "$HOME/tools/klayout-bin/klayout" <<'EOF'
#!/usr/bin/env bash
R="$HOME/tools/klayout-deb"
export LD_LIBRARY_PATH="$R/lib/x86_64-linux-gnu:$R/usr/lib/x86_64-linux-gnu:$R/usr/lib/klayout${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}"
export PYTHONHOME="$R/usr"
export RUBYLIB="$R/usr/lib/ruby/3.0.0${RUBYLIB:+:$RUBYLIB}"
exec "$R/usr/bin/klayout" "$@"
EOF
chmod +x "$HOME/tools/klayout-bin/klayout"

cat > /tmp/probe.rb <<'EOF'
require 'pathname'
puts "RUBY_PATHNAME_OK"
EOF
"$HOME/tools/klayout-bin/klayout" -b -r /tmp/probe.rb 2>&1 | tail -4
echo KLAYOUT_RUBY_OK
