#!/usr/bin/env bash
# entry: send app's requests for a few overseas sites through clash instead of going direct.
# NOAA ERDDAP (bathymetry for maps and shelf grids) answers 403 to entry's own address, and OpenAI is not
# reachable directly; both work through clash (mixed port 127.0.0.1:10808). Everything else stays direct,
# so apt / pip / most data keep working even when clash is not running. docs/campus-deployment.md.
# Run on entry as relayuser:  sudo bash /tmp/shoal-campus/entry-proxy-upstream.sh
set -euo pipefail
[ "$(id -u)" -eq 0 ] || { echo "请用 sudo 运行"; exit 1; }
CONF=/etc/tinyproxy/tinyproxy.conf
CLASH=${CLASH:-127.0.0.1:10808}
DOMAINS=(".noaa.gov" ".openai.com" ".anthropic.com")

sed -i '/# shoal: via clash$/d' "$CONF"
for d in "${DOMAINS[@]}"; do
  echo "upstream http $CLASH \"$d\"  # shoal: via clash" >> "$CONF"
done
systemctl restart tinyproxy
grep 'shoal: via clash' "$CONF"
echo "tinyproxy 已重启"
