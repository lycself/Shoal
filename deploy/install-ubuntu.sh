#!/usr/bin/env bash
# One-time set-up of a Shoal server on Ubuntu 22.04 (docs/server-deployment.md). Run as a sudo user:
#   bash deploy/install-ubuntu.sh
# It installs the toolchain, creates the `shoal` system user and /srv/shoal, clones the repository,
# creates the project .venv with Python 3.11, builds the kernel ON THIS MACHINE and runs the smoke test.
set -euo pipefail
REPO_URL=${REPO_URL:-https://github.com/lycself/Shoal.git}
BRANCH=${BRANCH:-main}

sudo apt-get update
sudo apt-get install -y build-essential gfortran cmake git rsync sqlite3 libnetcdff-dev netcdf-bin \
  software-properties-common debian-keyring debian-archive-keyring apt-transport-https curl
# Ubuntu 22.04 ships Python 3.10; Shoal is tested with 3.11
sudo add-apt-repository -y ppa:deadsnakes/ppa
sudo apt-get install -y python3.11 python3.11-venv python3.11-dev

# Caddy (HTTPS reverse proxy)
if ! command -v caddy >/dev/null; then
  curl -1sLf 'https://dl.cloudsmith.io/public/caddy/stable/gpg.key' | sudo gpg --dearmor -o /usr/share/keyrings/caddy-stable-archive-keyring.gpg
  curl -1sLf 'https://dl.cloudsmith.io/public/caddy/stable/debian.deb.txt' | sudo tee /etc/apt/sources.list.d/caddy-stable.list
  sudo apt-get update && sudo apt-get install -y caddy
fi

id shoal >/dev/null 2>&1 || sudo useradd --system --create-home --home-dir /srv/shoal --shell /bin/bash shoal
sudo mkdir -p /srv/shoal/workspace /srv/shoal/downloads/cli /srv/shoal/backup
sudo chown -R shoal:shoal /srv/shoal

sudo -u shoal bash -s <<SH
set -euo pipefail
cd /srv/shoal
[ -d Shoal ] || git clone --branch "$BRANCH" "$REPO_URL" Shoal
cd Shoal
[ -d .venv ] || python3.11 -m venv .venv
.venv/bin/python -m pip install --upgrade pip
.venv/bin/python -m pip install -r backend/requirements.txt
# the CPU has no AVX: never copy a kernel built elsewhere
.venv/bin/python kernel/build.py
.venv/bin/python scripts/smoke_test.py
SH

[ -f /srv/shoal/shoal.env ] || { sudo cp /srv/shoal/Shoal/deploy/shoal.env.example /srv/shoal/shoal.env; sudo chown shoal:shoal /srv/shoal/shoal.env; sudo chmod 600 /srv/shoal/shoal.env; }
sudo cp /srv/shoal/Shoal/deploy/shoal.service /etc/systemd/system/shoal.service
sudo systemctl daemon-reload
echo
echo "下一步："
echo "  1. 编辑 /srv/shoal/shoal.env（访问地址、SMTP）"
echo "  2. 把前端构建产物 frontend/dist 拷到 /srv/shoal/Shoal/frontend/dist（在开发机上 pnpm build）"
echo "  3. sudo systemctl enable --now shoal"
echo "  4. 配置 /etc/caddy/Caddyfile（参考 deploy/Caddyfile.example），sudo systemctl reload caddy"
echo "  5. 创建管理员：sudo -u shoal bash -c 'set -a; . /srv/shoal/shoal.env; cd /srv/shoal/Shoal/backend && ../.venv/bin/python -m shoal.admin create-admin --username ops --email you@xmu.edu.cn'"
echo "  6. 吞吐量测试：sudo -u shoal bash -c 'set -a; . /srv/shoal/shoal.env; cd /srv/shoal/Shoal && .venv/bin/python scripts/bench_parallel.py'"
