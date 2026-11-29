#!/usr/bin/env bash
# Let's Encrypt certificate for $SHOAL_DOMAIN (site.env) via the Aliyun DNS API (DNS-01: the campus firewall
# blocks inbound traffic, so HTTP-01 cannot work). docs/campus-deployment.md.
# Run ONCE on the entry machine as user shoal; renewal is automatic (acme.sh cron job of user shoal):
#   sudo -u shoal -H bash /tmp/shoal-campus/entry-cert.sh
# It asks for a RAM AccessKey that has only AliyunDNSFullAccess; acme.sh keeps it in ~/.acme.sh/account.conf (600).
set -euo pipefail

[ "$(id -un)" = shoal ] || { echo "请以 shoal 身份运行：sudo -u shoal -H bash $0"; exit 1; }
HERE=$(cd "$(dirname "$0")" && pwd)
[ -s "$HERE/site.env" ] || { echo "缺少 $HERE/site.env：复制 site.env.example 并填好真实值"; exit 1; }
. "$HERE/site.env"
DOMAIN=$SHOAL_DOMAIN
SSL_DIR=/etc/nginx/ssl/$DOMAIN
ACME_VERSION=${ACME_VERSION:-3.1.7}
ACME=~/.acme.sh/acme.sh

if [ ! -x "$ACME" ]; then
  tmp=$(mktemp -d)
  git clone --quiet --depth 1 --branch "$ACME_VERSION" https://github.com/acmesh-official/acme.sh.git "$tmp/acme.sh"
  (cd "$tmp/acme.sh" && ./acme.sh --install --home ~/.acme.sh)
  rm -rf "$tmp"
fi
"$ACME" --set-default-ca --server letsencrypt

if [ -z "${Ali_Key:-}" ] || [ -z "${Ali_Secret:-}" ]; then
  read -rp  "阿里云 AccessKey ID: " Ali_Key
  read -rsp "阿里云 AccessKey Secret（不回显）: " Ali_Secret; echo
fi
export Ali_Key Ali_Secret

"$ACME" --issue --dns dns_ali -d "$DOMAIN" -d "www.$DOMAIN" --keylength ec-256 || [ $? -eq 2 ]   # 2 = already valid
"$ACME" --install-cert -d "$DOMAIN" --ecc \
  --key-file       "$SSL_DIR/key.pem" \
  --fullchain-file "$SSL_DIR/fullchain.pem" \
  --reloadcmd      "sudo /usr/sbin/nginx -t && sudo /usr/bin/systemctl reload nginx"
chmod 640 "$SSL_DIR"/*.pem

echo
openssl x509 -in "$SSL_DIR/fullchain.pem" -noout -subject -issuer -enddate
crontab -l | grep acme.sh && echo "自动续期已登记在 shoal 的 crontab"
