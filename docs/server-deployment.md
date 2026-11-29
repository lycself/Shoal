# Shoal 服务器部署（Ubuntu 22.04）

本文是 [多用户设计](multi-user-design.md) §11 的操作版，目标机器是课题组的 2 × Xeon X5660（12 物理核 / 24 线程，128 GB 内存，500 GB 硬盘）。

> 课题组机房的实际部署（app 不能出网，经 entry 用 https://shoal.example.org 访问）见 [校内部署](campus-deployment.md)：那里用 entry 的 nginx 代替本文的 Caddy，用 SSH 隧道代理代替直接联网。

## 1. 一次性安装

在服务器上用有 sudo 权限的账号执行：

```bash
git clone https://github.com/lycself/Shoal.git /tmp/shoal-setup
bash /tmp/shoal-setup/deploy/install-ubuntu.sh
```

脚本会：

1. 安装 gfortran、cmake、NetCDF、sqlite3、Caddy，以及 deadsnakes 源的 Python 3.11（22.04 自带 3.10）；
2. 创建系统用户 `shoal` 和目录 `/srv/shoal`；
3. 克隆仓库到 `/srv/shoal/Shoal`，在项目根目录用 `python3.11 -m venv .venv` 建虚拟环境并安装依赖；
4. **在这台机器上编译内核**（CPU 不支持 AVX，绝不能拷贝别处编译的二进制）；
5. 运行 `scripts/smoke_test.py`。依赖如果用到 AVX，会在这一步报 “Illegal instruction”。

## 2. 配置

编辑 `/srv/shoal/shoal.env`（模板见 `deploy/shoal.env.example`，权限 600）：

| 变量 | 说明 |
| --- | --- |
| `SHOAL_MODE=server` | 多用户模式 |
| `SHOAL_WORKSPACE=/srv/shoal/workspace` | 数据目录 |
| `SHOAL_PUBLIC_URL` | 浏览器里访问的地址，例如 `https://shoal.xxx.xmu.edu.cn`；用于 Origin 检查、OAuth 和安装脚本 |
| `SHOAL_EMAIL_DOMAINS` | 允许注册的邮箱域名，默认 `xmu.edu.cn,stu.xmu.edu.cn` |
| `SHOAL_MAIL_MODE` 和 `SHOAL_SMTP_*` | 发验证码用的邮箱。先确认服务器能连出 465 或 587 端口 |

前端：在开发机上 `pnpm build`，把 `frontend/dist` 拷到 `/srv/shoal/Shoal/frontend/dist`（服务器上不需要 Node）。

启动：

```bash
sudo systemctl enable --now shoal
sudo journalctl -u shoal -f
```

## 3. HTTPS

参考 `deploy/Caddyfile.example` 写 `/etc/caddy/Caddyfile`，然后 `sudo systemctl reload caddy`。

- 有校内域名：Caddy 会自动申请证书。
- 只有 IP：把站点地址写成 IP，加 `tls internal`，再让课题组成员信任 Caddy 的根证书。
- 防火墙只开放 443（以及管理员用的 22）。

## 4. 管理员和第一次检查

```bash
sudo -u shoal bash -c 'set -a; . /srv/shoal/shoal.env; cd /srv/shoal/Shoal/backend && ../.venv/bin/python -m shoal.admin create-admin --username ops --email 你的邮箱'
```

其他命令：`reset-password`、`disable` / `enable`、`list-users`、`set-quota`、`import-workspace`（把桌面版工作区导入给某个用户），见 `python -m shoal.admin --help`。

用管理员登录网页 → 左下角“服务器管理” → “系统”页：给自己发一封测试邮件，确认邮件能发出去。

## 5. 吞吐量测试与并行数

```bash
sudo -u shoal bash -c 'set -a; . /srv/shoal/shoal.env; cd /srv/shoal/Shoal && .venv/bin/python scripts/bench_parallel.py'
```

它会分别同时运行 1、6、11、16、22 个相同的模型，结果写进 `workspace/benchmark.json`，并显示在“服务器管理 → 资源”页。全站并行运行数默认 11；选吞吐量最高、而单个运行又不太慢的那一档。

## 6. 备份

```bash
sudo -u shoal crontab -e
# 15 3 * * * /srv/shoal/Shoal/deploy/backup.sh /mnt/backup/shoal
```

每晚备份数据库（`sqlite3 .backup`），以及所有用户的项目（不含 `result.nc`，结果可以重算）。共享缓存不备份。

## 7. 升级

```bash
sudo -u shoal bash -c 'cd /srv/shoal/Shoal && git pull && .venv/bin/python -m pip install -r backend/requirements.txt'
# 内核有变化时：sudo -u shoal bash -c 'cd /srv/shoal/Shoal && .venv/bin/python kernel/build.py'
# 拷入新的 frontend/dist，然后：
sudo systemctl restart shoal
```

重启时正在运行的模型会被标记为“中断”，排队中的会自动恢复。尽量在空闲时段升级（“资源”页能看到当前有多少个在运行）。

## 8. 命令行程序包

见多用户设计 §11.7 和 §12.6：

```bash
sudo -u shoal bash -c 'set -a; . /srv/shoal/shoal.env; cd /srv/shoal/Shoal && .venv/bin/python scripts/sync_cli_downloads.py --version x.y.z'
```

校园网访问不了 GitHub 时，在开发机上下载 Release 里的 `shoal-cli-*` 文件，用 rsync 传到 `/srv/shoal/downloads/cli/<版本>/`，再运行上面的脚本加 `--local <目录>`。

## 9. 安全提醒

- 不要给普通用户开 SSH 账号：这台 CPU 的 MDS / L1TF 漏洞在超线程下没有缓解，能在机器上执行代码就有利用条件。Shoal 用户只能提交模型配置，不能执行代码。
- 应用层面的隔离挡不住服务器 root 直接读盘；使用说明里应写明这一点。
