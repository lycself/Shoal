# Shoal 校内部署：入口机 → 跳板机 → 计算节点

本文是 [服务器部署](server-deployment.md) 针对“计算节点不能出网、只能经跳板机到达”这种机房的做法。通用步骤（管理员、吞吐量测试、备份、升级）仍以那篇为准，这里只写不同的地方。

真实的域名、地址和账号名不写在仓库里：它们放在 `deploy/campus/site.env`（被 git 忽略），模板是 [deploy/campus/site.env.example](../deploy/campus/site.env.example)。下文用 `site.env` 里的变量名指代它们。

## 1. 结构

三种角色：

| 角色 | site.env 里的变量 | 作用 |
| --- | --- | --- |
| 入口机 | `ENTRY_IP` | 浏览器访问的机器：nginx 终止 HTTPS、发起 SSH 隧道、给计算节点当出网代理、续期证书。上面可以已有别的网站 |
| 跳板机 | `JUMP_HOST`、`JUMP_USER` | 只做 SSH 跳转，什么都不装 |
| 计算节点 | `APP_HOST` | 跑 Shoal；只能从跳板机连到，自己不能出网 |

```
校园网 / 校园 VPN 里的浏览器
  → https://$SHOAL_DOMAIN（A 记录 → $ENTRY_IP）
  → 入口机 nginx :443  按域名选站点；机器上原有的站点不动
  → 127.0.0.1:18765
  ══ shoal-tunnel：一条 SSH 连接 入口机 → 跳板机 → 计算节点，断线 10 秒后自动重连 ══
  → 计算节点 127.0.0.1:8765（uvicorn，Shoal）
```

同一条连接还给计算节点反向提供两个端口：

| 计算节点上的端口 | 转到 | 用途 |
| --- | --- | --- |
| 127.0.0.1:7890 | 入口机 tinyproxy 127.0.0.1:8888 | 计算节点出网：apt、pip、数据下载、AI 助手。默认从入口机直连；`UPSTREAM_DOMAINS` 里的站点转给入口机上的另一个代理 `UPSTREAM_PROXY`（见 `entry-proxy-upstream.sh`） |
| 127.0.0.1:2465 | `$SMTP_HOST`:465 | 注册验证码邮件 |

为什么这样做：

- 计算节点只有集群内网地址，校园网连不到，域名只能指向入口机。
- 入口机从校外连不进来，“只在校内可访问”由学校防火墙保证；也因此证书只能用 DNS 验证（acme.sh + 阿里云 DNS API）。
- HTTPS 在入口机终止：只新增一个站点文件，不碰机器上的其他站点；证书续期在能上网的机器上做。
- 跳板机只转发 SSH，不需要 sudo。
- 有些站点（例如 NOAA ERDDAP 的地形数据、OpenAI）不接受入口机的直连地址，所以 tinyproxy 对这几个域名转给 `UPSTREAM_PROXY`。其余仍直连，这样那个代理停了也只影响这几个站点。

账号：

| 机器 | 账号 | 能做什么 |
| --- | --- | --- |
| 入口机 | `shoal`（新建，无密码，只能密钥登录，不在 sudo/docker 组） | 跑隧道、acme.sh 续期；免密 sudo 只有 `nginx -t`、`systemctl reload nginx`、`systemctl restart shoal-tunnel` |
| 跳板机 | `$JUMP_USER`（已有） | 只授权隧道密钥转发到 `$APP_HOST:22` |
| 计算节点 | `shoal`（新建，唯一账号，无密码，只能密钥登录） | 跑 Shoal；免密 sudo 只有 `systemctl start/stop/restart shoal`；看状态和日志不需要 sudo |

计算节点上 `/srv/shoal` 是 `/home/shoal-srv` 的 bind mount（数据放在大盘上），其余路径与通用文档一致。

## 2. 操作顺序

共 7 步。“管理员”指有入口机和计算节点 sudo 密码的人；“部署者”在开发机上通过 SSH 操作，不需要 sudo 密码。

| 步骤 | 谁 | 在哪 | 做什么 | 新建账号 |
| --- | --- | --- | --- | --- |
| 1 | 管理员 | 阿里云控制台 | 实名认证、加解析、建只管 DNS 的 AccessKey | — |
| 2 | 部署者 | 开发机 | 填好 `site.env`，连同脚本和公钥拷到入口机和计算节点的 `/tmp/shoal-campus/` | — |
| 3 | 管理员 | 入口机（sudo） | 运行 `entry-setup.sh` | **入口机上的 `shoal`** |
| 4 | 部署者 | 跳板机、计算节点 | 把入口机生成的隧道公钥放到跳板机，并拷到计算节点 | — |
| 5 | 管理员 | 计算节点（sudo） | 运行 `app-setup.sh` | **计算节点上的 `shoal`** |
| 6 | 管理员 | 入口机（以 shoal 身份） | 运行 `entry-cert.sh`，申请证书 | — |
| 7 | 部署者 | 计算节点（shoal） | 部署代码、启动服务、创建网站管理员 | — |

### 第 1 步　阿里云控制台

1. 确认 `$SHOAL_DOMAIN` 的状态是“正常”（实名认证通过；没通过的新域名不会解析）。
2. 云解析 DNS 添加两条 A 记录：`@` → `$ENTRY_IP`，`www` → `$ENTRY_IP`。
3. RAM 访问控制 → 创建用户（只开“OpenAPI 调用访问”）→ 只授予 `AliyunDNSFullAccess` → 记下 AccessKey（第 6 步输入）。

### 第 2 步　准备文件（开发机）

```bash
cp deploy/campus/site.env.example deploy/campus/site.env   # 然后填入真实值
cp ~/.ssh/id_ed25519.pub deploy/campus/admin.pub
```

把整个 `deploy/campus/`（含 `site.env`、`admin.pub`）拷到入口机和计算节点的 `/tmp/shoal-campus/`。`/tmp` 重启后会清空，重跑脚本前要重新拷。

### 第 3 步　入口机

登录入口机的 sudo 账号后执行：

```bash
sudo bash /tmp/shoal-campus/entry-setup.sh
```

它会：新建账号 `shoal`；生成隧道密钥（公钥写到 `/tmp/shoal-campus/tunnel.pub`）；写 `/home/shoal/.ssh/config`（别名 `shoal-jump`、`shoal-app`）；装 tinyproxy 并写 upstream；写 sudo 白名单；启动 `shoal-tunnel` 服务（此时还连不上，会每 10 秒重试，属正常）；用模板 `nginx-shoal.conf.in` 生成站点 `/etc/nginx/sites-available/$NGINX_SITE`，`nginx -t` 通过才 reload，不通过就撤下。

### 第 4 步　放隧道公钥

- 在跳板机 `$JUMP_USER` 的 `~/.ssh/authorized_keys` 末尾加一行（先备份）：
  ```
  restrict,port-forwarding,permitopen="<APP_HOST>:22" <tunnel.pub 的内容>
  ```
  这把钥匙在跳板机上只能借道去计算节点的 22 端口，不能开 shell。
- 把 `tunnel.pub` 拷到计算节点的 `/tmp/shoal-campus/`。

### 第 5 步　计算节点

登录计算节点的 sudo 账号后执行：

```bash
sudo bash /tmp/shoal-campus/app-setup.sh
```

它会：新建账号 `shoal`（数据放 `/home` 大盘，挂到 `/srv/shoal`）；写 authorized_keys（隧道公钥只允许三路端口转发）；写 sudo 白名单；打开 sshd 心跳（隧道断了约 90 秒内释放端口）；在 `/etc/hosts` 把 `$SMTP_HOST` 指到 127.0.0.1；等隧道连上（一般 10 秒内，最多 10 分钟）；经隧道代理、用清华镜像的临时源清单安装 gfortran、NetCDF、Python 3.11（入口机连不上 `security.ubuntu.com`）；登记 `shoal.service`（不启动）。

### 第 6 步　申请证书（入口机）

第 1 步的实名认证通过后，在入口机上执行（输 sudo 密码，然后按提示输入 AccessKey ID 和 Secret，Secret 不回显）：

```bash
sudo -u shoal -H bash /tmp/shoal-campus/entry-cert.sh
```

证书装到 `/etc/nginx/ssl/$SHOAL_DOMAIN/`，以后由 shoal 账号的 crontab 自动续期。

### 第 7 步　部署代码（计算节点的 shoal 账号，不需要 sudo 密码）

1. 在开发机上 `pnpm build`，用 `git archive HEAD | ssh … tar -x` 把代码放到 `/srv/shoal/Shoal`（计算节点不需要访问 GitHub），再 rsync `frontend/dist`。
2. `python3.11 -m venv .venv`，经 `http://127.0.0.1:7890` 安装 `backend/requirements.txt`。
3. 在计算节点上编译内核（CPU 可能不支持 AVX，绝不能拷贝别处编译的二进制），跑 `scripts/smoke_test.py`。
4. 按 `deploy/campus/shoal.env.campus` 写 `/srv/shoal/shoal.env`（域名、SMTP 换成真实值）。邮箱没定之前用 `SHOAL_MAIL_MODE=log`。
5. `sudo systemctl start shoal`，创建网站管理员账号，浏览器打开 `https://$SHOAL_DOMAIN` 检查。
6. 跑一次吞吐量测试（`scripts/bench_parallel.py --out /srv/shoal/workspace/benchmark.json`），三维陆架的耗时估算会用它修正并行时的互相拖慢。

## 3. 日常

| 要做的事 | 在哪 | 命令 |
| --- | --- | --- |
| 看服务状态 / 日志 | 计算节点 shoal | `systemctl status shoal`、`journalctl -u shoal -f` |
| 重启 Shoal | 计算节点 shoal | `sudo systemctl restart shoal` |
| 看隧道 | 入口机 | `systemctl status shoal-tunnel`、`journalctl -u shoal-tunnel` |
| 重启隧道 | 入口机 shoal | `sudo systemctl restart shoal-tunnel` |
| 证书 | 入口机 shoal | 自动续期；手动：`~/.acme.sh/acme.sh --renew -d <SHOAL_DOMAIN> --ecc --force` |
| 换 SMTP 服务器 | 入口机和计算节点 | 改入口机 `/etc/default/shoal-tunnel`、计算节点 `/etc/hosts` 和 `shoal.env`，再重启两边 |
| 改 upstream 域名 | 入口机 | 改 `site.env` 的 `UPSTREAM_DOMAINS`，`sudo bash entry-proxy-upstream.sh` |

网页打不开时按这个顺序查：DNS → 入口机 nginx（`/var/log/nginx/<NGINX_SITE>.error.log`，502 一般是隧道断了）→ shoal-tunnel → 计算节点上的 shoal 服务。地图空白或网格评估不出结果，先查计算节点经 7890 能否访问 ERDDAP（多半是 `UPSTREAM_PROXY` 没在运行）。
