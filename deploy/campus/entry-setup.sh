#!/usr/bin/env bash
# One-time root set-up of the ENTRY machine: HTTPS for $SHOAL_DOMAIN, the tunnel to the app machine and the
# app machine's outbound proxy. docs/campus-deployment.md.
# Run on the entry machine as its sudo user, after copying this directory (with site.env and admin.pub):
#   sudo bash /tmp/shoal-campus/entry-setup.sh
# Reads site.env and the admin public key(s) in admin.pub next to this script; writes the new tunnel key to
# tunnel.pub there.
#
# Touches nothing of the other sites on the machine: it only ADDS the account `shoal`, tinyproxy, one nginx
# site (server_name $SHOAL_DOMAIN, chosen by SNI) and the systemd unit shoal-tunnel.
set -euo pipefail

[ "$(id -u)" -eq 0 ] || { echo "请用 sudo 运行"; exit 1; }
HERE=$(cd "$(dirname "$0")" && pwd)
[ -s "$HERE/site.env" ] || { echo "缺少 $HERE/site.env：复制 site.env.example 并填好真实值"; exit 1; }
set -a; . "$HERE/site.env"; set +a
[ -s "$HERE/admin.pub" ] || { echo "缺少 $HERE/admin.pub（管理员公钥）"; exit 1; }
mapfile -t ADMIN_KEYS < <(grep -vE '^\s*(#|$)' "$HERE/admin.pub")
SSL_DIR=/etc/nginx/ssl/$SHOAL_DOMAIN

echo "== 1. 账号 shoal（只能密钥登录，不进 sudo/docker 组）"
id shoal >/dev/null 2>&1 || useradd --create-home --shell /bin/bash --comment "Shoal entry (tunnel, certificate)" shoal
passwd -l shoal >/dev/null
install -d -m 700 -o shoal -g shoal /home/shoal/.ssh
printf '%s\n' "${ADMIN_KEYS[@]}" > /home/shoal/.ssh/authorized_keys
chown shoal:shoal /home/shoal/.ssh/authorized_keys; chmod 600 /home/shoal/.ssh/authorized_keys

echo "== 2. 隧道密钥与 SSH 配置"
if [ ! -f /home/shoal/.ssh/id_ed25519_tunnel ]; then
  sudo -u shoal ssh-keygen -q -t ed25519 -N '' -C "shoal-tunnel@entry" -f /home/shoal/.ssh/id_ed25519_tunnel
fi
cat > /home/shoal/.ssh/config <<EOF
# entry -> jump -> app. The jump host only relays (its authorized_keys allows forwarding to $APP_HOST:22 only).
Host shoal-jump
  HostName $JUMP_HOST
  User $JUMP_USER
  IdentityFile ~/.ssh/id_ed25519_tunnel
  IdentitiesOnly yes
Host shoal-app
  HostName $APP_HOST
  User shoal
  ProxyJump shoal-jump
  IdentityFile ~/.ssh/id_ed25519_tunnel
  IdentitiesOnly yes
Host *
  StrictHostKeyChecking accept-new
  ServerAliveInterval 15
  ServerAliveCountMax 3
EOF
chown shoal:shoal /home/shoal/.ssh/config; chmod 600 /home/shoal/.ssh/config

echo "== 3. tinyproxy（只听 127.0.0.1:8888，给计算节点出网用）"
apt-get install -y tinyproxy
CONF=/etc/tinyproxy/tinyproxy.conf
sed -i -E 's/^#?Port .*/Port 8888/; s/^#?Listen .*/Listen 127.0.0.1/' "$CONF"
grep -q '^Listen 127.0.0.1' "$CONF" || echo 'Listen 127.0.0.1' >> "$CONF"
sed -i -E '/^Allow /d' "$CONF"; echo 'Allow 127.0.0.1' >> "$CONF"
systemctl enable tinyproxy; systemctl restart tinyproxy
bash "$HERE/entry-proxy-upstream.sh"   # sites the entry machine's own address cannot reach

echo "== 4. sudo 白名单"
cat > /etc/sudoers.d/shoal <<'EOF'
# Shoal entry: check/reload nginx after certificate renewal, restart the tunnel.
shoal ALL=(root) NOPASSWD: /usr/sbin/nginx -t, /usr/bin/systemctl reload nginx, /usr/bin/systemctl restart shoal-tunnel
EOF
chmod 440 /etc/sudoers.d/shoal
visudo -cf /etc/sudoers.d/shoal

echo "== 5. 隧道服务"
[ -f /etc/default/shoal-tunnel ] || echo "SMTP_HOST=$SMTP_HOST" > /etc/default/shoal-tunnel
install -m 644 "$HERE/shoal-tunnel.service" /etc/systemd/system/shoal-tunnel.service
systemctl daemon-reload
systemctl enable --now shoal-tunnel   # keeps retrying every 10 s until the jump host and the app machine accept the key

echo "== 6. 证书目录（先放自签证书，让 nginx 能加载；acme.sh 之后覆盖）"
install -d -m 750 -o shoal -g root "$SSL_DIR"
if [ ! -f "$SSL_DIR/fullchain.pem" ]; then
  openssl req -x509 -newkey rsa:2048 -nodes -days 7 -subj "/CN=$SHOAL_DOMAIN" \
    -keyout "$SSL_DIR/key.pem" -out "$SSL_DIR/fullchain.pem" 2>/dev/null
  chown shoal:root "$SSL_DIR"/*.pem; chmod 640 "$SSL_DIR"/*.pem
fi

echo "== 7. nginx 站点"
sed -e "s/__DOMAIN__/$SHOAL_DOMAIN/g" -e "s/__SITE__/$NGINX_SITE/g" "$HERE/nginx-shoal.conf.in" \
  > "/etc/nginx/sites-available/$NGINX_SITE"
chmod 644 "/etc/nginx/sites-available/$NGINX_SITE"
ln -sf "/etc/nginx/sites-available/$NGINX_SITE" "/etc/nginx/sites-enabled/$NGINX_SITE"
if nginx -t; then
  systemctl reload nginx
else
  rm -f "/etc/nginx/sites-enabled/$NGINX_SITE"
  echo "nginx -t 失败，已撤下 $NGINX_SITE 站点，其他站点不受影响"; exit 1
fi

install -m 644 /home/shoal/.ssh/id_ed25519_tunnel.pub "$HERE/tunnel.pub"
echo
echo "完成。隧道公钥已写到 $HERE/tunnel.pub，下一步把它放到跳板机和计算节点（docs/campus-deployment.md 第 4 步）。"
