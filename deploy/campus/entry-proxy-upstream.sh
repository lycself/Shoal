#!/usr/bin/env bash
# Entry machine: send the app machine's requests for a few sites through another proxy instead of direct.
# On the campus network NOAA ERDDAP (bathymetry for maps and shelf grids) answers 403 to the entry machine's own
# address, and OpenAI is not reachable directly; both work through a proxy already running on the entry machine
# (UPSTREAM_PROXY in site.env). Everything else stays direct, so apt / pip / most data keep working even when
# that proxy is down. docs/campus-deployment.md.
# Run on the entry machine as its sudo user:  sudo bash /tmp/shoal-campus/entry-proxy-upstream.sh
set -euo pipefail
[ "$(id -u)" -eq 0 ] || { echo "请用 sudo 运行"; exit 1; }
HERE=$(cd "$(dirname "$0")" && pwd)
[ -s "$HERE/site.env" ] || { echo "缺少 $HERE/site.env：复制 site.env.example 并填好真实值"; exit 1; }
. "$HERE/site.env"
CONF=/etc/tinyproxy/tinyproxy.conf

cp "$CONF" "$CONF.bak-shoal"
# tinyproxy allows no comment after a directive: the block is marked by comment lines of its own
sed -i -e '/# shoal: via clash$/d' -e '/^# shoal-upstream-begin$/,/^# shoal-upstream-end$/d' "$CONF"
if [ -n "${UPSTREAM_PROXY:-}" ]; then
  {
    echo "# shoal-upstream-begin"
    for d in ${UPSTREAM_DOMAINS:-}; do echo "upstream http $UPSTREAM_PROXY \"$d\""; done
    echo "# shoal-upstream-end"
  } >> "$CONF"
fi

if systemctl restart tinyproxy; then
  sed -n '/^# shoal-upstream-begin$/,/^# shoal-upstream-end$/p' "$CONF"
  echo "tinyproxy 已重启"
else
  cp "$CONF.bak-shoal" "$CONF"; systemctl restart tinyproxy || true
  echo "tinyproxy 启动失败，已恢复原配置"; exit 1
fi
