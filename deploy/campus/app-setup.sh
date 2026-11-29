#!/usr/bin/env bash
# One-time root set-up of the APP machine (behind the jump host, no internet of its own). docs/campus-deployment.md.
# Run AFTER entry-setup.sh, on the app machine as its existing sudo user:
#   sudo bash /tmp/shoal-campus/app-setup.sh
# Reads site.env, tunnel.pub (made on the entry machine) and admin.pub from the directory holding this script.
#
# What it does:
#   1. creates the single account `shoal` (key login only; runs the service; a few password-free sudo commands)
#      with its home /srv/shoal bind-mounted from the big /home disk;
#   2. authorizes the entry machine's tunnel key (port forwarding only) and the admin key(s);
#   3. makes sshd notice dead tunnels quickly, maps the SMTP host to the tunnel;
#   4. waits for the tunnel's outbound proxy, then installs the toolchain through it;
#   5. installs shoal.service (not started: the code is deployed afterwards as user shoal).
set -euo pipefail

[ "$(id -u)" -eq 0 ] || { echo "请用 sudo 运行"; exit 1; }
HERE=$(cd "$(dirname "$0")" && pwd)
for f in site.env tunnel.pub admin.pub; do [ -s "$HERE/$f" ] || { echo "缺少 $HERE/$f"; exit 1; }; done
. "$HERE/site.env"
TUNNEL_KEY=$(grep -vE '^\s*(#|$)' "$HERE/tunnel.pub" | head -1)
mapfile -t ADMIN_KEYS < <(grep -vE '^\s*(#|$)' "$HERE/admin.pub")
set -- "${ADMIN_KEYS[@]}"
PROXY=http://127.0.0.1:7890
DATA=/home/shoal-srv          # real location (755 GB disk)
HOME_DIR=/srv/shoal           # path used everywhere else (unit file, docs, backup.sh)

echo "== 1. 账号 shoal 与目录"
mkdir -p "$DATA" "$HOME_DIR"
if ! grep -qE "^$DATA[[:space:]]+$HOME_DIR[[:space:]]" /etc/fstab; then
  echo "$DATA $HOME_DIR none bind 0 0" >> /etc/fstab
fi
mountpoint -q "$HOME_DIR" || mount "$HOME_DIR"
if ! id shoal >/dev/null 2>&1; then
  useradd --create-home --home-dir "$HOME_DIR" --shell /bin/bash --comment "Shoal server" shoal
fi
[ -f "$HOME_DIR/.profile" ] || cp /etc/skel/.bashrc /etc/skel/.profile /etc/skel/.bash_logout "$HOME_DIR/"
passwd -l shoal >/dev/null                 # no password: key login only
usermod -aG systemd-journal shoal          # read its own logs without sudo
mkdir -p "$HOME_DIR"/{workspace,downloads/cli,backup,.ssh}
chown -R shoal:shoal "$DATA"
chmod 750 "$HOME_DIR"

echo "== 2. SSH 公钥"
# the tunnel key may only forward: entry -> app:8765 (web), app:7890 -> proxy, app:2465 -> SMTP
{
  echo "restrict,port-forwarding,permitopen=\"127.0.0.1:8765\",permitlisten=\"127.0.0.1:7890\",permitlisten=\"127.0.0.1:2465\",command=\"/usr/sbin/nologin\" $TUNNEL_KEY"
  for k in "$@"; do echo "$k"; done
} > "$HOME_DIR/.ssh/authorized_keys"
chown -R shoal:shoal "$HOME_DIR/.ssh"
chmod 700 "$HOME_DIR/.ssh"; chmod 600 "$HOME_DIR/.ssh/authorized_keys"

echo "== 3. sudo 白名单（只有启停服务）"
cat > /etc/sudoers.d/shoal <<'EOF'
# Shoal on the app machine: the service account may only start/stop/restart its own service.
# (status and logs need no sudo: `systemctl status shoal`, `journalctl -u shoal`)
shoal ALL=(root) NOPASSWD: /usr/bin/systemctl start shoal, /usr/bin/systemctl stop shoal, /usr/bin/systemctl restart shoal
EOF
chmod 440 /etc/sudoers.d/shoal
visudo -cf /etc/sudoers.d/shoal

echo "== 4. sshd 心跳 + SMTP 主机名"
# a dead tunnel must release its ports within ~90 s, otherwise the reconnecting tunnel cannot listen again
cat > /etc/ssh/sshd_config.d/60-shoal-tunnel.conf <<'EOF'
ClientAliveInterval 30
ClientAliveCountMax 3
EOF
sshd -t && systemctl reload ssh
# Shoal connects to smtp host:2465 -> tunnel -> entry machine -> real host:465, so the TLS name still matches
if ! grep -qE "^127\.0\.0\.1[[:space:]]+$SMTP_HOST\$" /etc/hosts; then
  echo "127.0.0.1 $SMTP_HOST" >> /etc/hosts
fi

echo "== 5. 等待隧道（入口机上的 shoal-tunnel 服务每 10 秒重连一次）"
for i in $(seq 1 60); do
  if curl -s -o /dev/null -m 5 -x "$PROXY" https://pypi.org/simple/; then echo "代理可用"; break; fi
  [ "$i" -eq 60 ] && { echo "10 分钟内没等到代理：检查入口机上 systemctl status shoal-tunnel，以及跳板机上的公钥"; exit 1; }
  sleep 10
done

echo "== 6. 安装工具链（经隧道代理）"
APT=(apt-get -o "Acquire::http::Proxy=$PROXY" -o "Acquire::https::Proxy=$PROXY")
# deadsnakes for Python 3.11 (22.04 ships 3.10); written by hand because add-apt-repository ignores the proxy
install -d -m 755 /etc/apt/keyrings
curl -fsSL -x "$PROXY" "https://keyserver.ubuntu.com/pks/lookup?op=get&search=0xF23C5A6CF475977595C89F51BA6932366A755776" \
  | gpg --dearmor --yes -o /etc/apt/keyrings/deadsnakes.gpg
echo "deb [signed-by=/etc/apt/keyrings/deadsnakes.gpg] https://ppa.launchpadcontent.net/deadsnakes/ppa/ubuntu jammy main" \
  > /etc/apt/sources.list.d/deadsnakes.list
# the entry machine cannot reach security.ubuntu.com: for this install use a temporary list with the TUNA mirror for
# every pocket (the system's own sources.list is left as it is)
TMP_APT=$(mktemp -d)
cat > "$TMP_APT/sources.list" <<'EOF'
deb https://mirrors.tuna.tsinghua.edu.cn/ubuntu/ jammy main restricted universe multiverse
deb https://mirrors.tuna.tsinghua.edu.cn/ubuntu/ jammy-updates main restricted universe multiverse
deb https://mirrors.tuna.tsinghua.edu.cn/ubuntu/ jammy-security main restricted universe multiverse
deb [signed-by=/etc/apt/keyrings/deadsnakes.gpg] https://ppa.launchpadcontent.net/deadsnakes/ppa/ubuntu jammy main
EOF
mkdir -p "$TMP_APT/parts"
APT+=(-o "Dir::Etc::sourcelist=$TMP_APT/sources.list" -o "Dir::Etc::sourceparts=$TMP_APT/parts" -o "Acquire::Retries=3")
"${APT[@]}" update
"${APT[@]}" install -y build-essential gfortran cmake git rsync sqlite3 libnetcdff-dev netcdf-bin \
  python3.11 python3.11-venv python3.11-dev

echo "== 7. systemd 服务（先不启动）"
cat > /etc/systemd/system/shoal.service <<'EOF'
# Shoal multi-user server on the app machine (docs/campus-deployment.md). Reached only through the tunnel.
[Unit]
Description=Shoal multi-user server
After=network-online.target
Wants=network-online.target
RequiresMountsFor=/srv/shoal

[Service]
User=shoal
Group=shoal
WorkingDirectory=/srv/shoal/Shoal/backend
EnvironmentFile=/srv/shoal/shoal.env
# one process: the scheduler, event bus and assistant state live in memory
ExecStart=/srv/shoal/Shoal/.venv/bin/uvicorn shoal.server:app --host 127.0.0.1 --port 8765 --workers 1 --proxy-headers --forwarded-allow-ips 127.0.0.1
KillMode=control-group
TimeoutStopSec=20
Restart=on-failure
RestartSec=5
LimitNOFILE=65536
NoNewPrivileges=true
PrivateTmp=true
ProtectSystem=full
ProtectHome=true
ReadWritePaths=/srv/shoal

[Install]
WantedBy=multi-user.target
EOF
systemctl daemon-reload
systemctl enable shoal

echo
echo "完成。接下来以 shoal 身份部署代码（不需要 sudo），见 docs/campus-deployment.md §4。"
