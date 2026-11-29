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

cp "$CONF" "$CONF.bak-shoal"
# tinyproxy allows no comment after a directive: the block is marked by comment lines of its own
sed -i -e '/# shoal: via clash$/d' -e '/^# shoal-upstream-begin$/,/^# shoal-upstream-end$/d' "$CONF"
{
  echo "# shoal-upstream-begin"
  for d in "${DOMAINS[@]}"; do echo "upstream http $CLASH \"$d\""; done
  echo "# shoal-upstream-end"
} >> "$CONF"

if systemctl restart tinyproxy; then
  sed -n '/^# shoal-upstream-begin$/,/^# shoal-upstream-end$/p' "$CONF"
  echo "tinyproxy 已重启"
else
  cp "$CONF.bak-shoal" "$CONF"; systemctl restart tinyproxy || true
  echo "tinyproxy 启动失败，已恢复原配置"; exit 1
fi
