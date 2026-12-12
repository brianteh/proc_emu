#!/usr/bin/env bash
# Add the arch-specific Ruby lib dir (rbconfig, compiled extensions) to RUBYLIB.
set -euo pipefail

cat > "$HOME/tools/klayout-bin/klayout" <<'EOF'
#!/usr/bin/env bash
R="$HOME/tools/klayout-deb"
export LD_LIBRARY_PATH="$R/lib/x86_64-linux-gnu:$R/usr/lib/x86_64-linux-gnu:$R/usr/lib/klayout${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}"
export PYTHONHOME="$R/usr"
export RUBYLIB="$R/usr/lib/ruby/3.0.0:$R/usr/lib/x86_64-linux-gnu/ruby/3.0.0${RUBYLIB:+:$RUBYLIB}"
exec "$R/usr/bin/klayout" "$@"
EOF
chmod +x "$HOME/tools/klayout-bin/klayout"

cat > /tmp/probe.rb <<'EOF'
require 'pathname'
require 'digest'
puts "RUBY_STDLIB_OK"
EOF
"$HOME/tools/klayout-bin/klayout" -b -r /tmp/probe.rb 2>&1 | tail -4
echo PROBE_DONE
