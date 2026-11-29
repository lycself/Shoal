# Shoal 校内部署：shoal.example.org → entry → jump → app

本文是 [服务器部署](server-deployment.md) 在课题组机房的具体做法。通用步骤（管理员、吞吐量测试、备份、升级）仍以那篇为准，这里只写不同的地方。

## 1. 结构

```
校园网 / 校园 VPN 里的浏览器
  → https://shoal.example.org（A 记录 203.0.113.10）
  → entry nginx :443  按域名选站点；othersite.cn 仍是 default_server，配置不动
  → 127.0.0.1:18765
  ══ shoal-tunnel：一条 SSH 连接 entry → jump → app，断线 10 秒后自动重连 ══
  → app 127.0.0.1:8765（uvicorn，Shoal）
```

同一条连接还给 app 反向提供两个端口：

| app 上的端口 | 转到 | 用途 |
| --- | --- | --- |
| 127.0.0.1:7890 | entry tinyproxy 127.0.0.1:8888 | app 出网：apt、pip、数据下载、助手。默认从 entry 直连；`*.noaa.gov`（ERDDAP 地形对 entry 的 IP 返回 403）、`*.openai.com`、`*.anthropic.com` 转给 entry 上的 clash（127.0.0.1:10808，见 `entry-proxy-upstream.sh`）。clash 是 relayuser 桌面会话里的 Clash Verge，entry 重启后要有人登录桌面它才会起来 |
| 127.0.0.1:2465 | smtp.xmu.edu.cn:465 | 注册验证码邮件 |

为什么这样做：

- app 只有集群内网地址 10.0.0.3，校园网连不到，域名只能指向 entry。
- 203.0.113.10 从校外连不进来（阿里云、腾讯云实测 22/80/443 都不通），所以“只在校内可访问”由学校防火墙保证；证书也只能用 DNS 验证（acme.sh + 阿里云 DNS API）。
- HTTPS 在 entry 终止：只新增一个站点文件，不碰 othersite；证书续期在能上网的机器上做。
- jump 只做 SSH 跳板，不装任何东西，不需要 sudo。

账号：

| 机器 | 账号 | 能做什么 |
| --- | --- | --- |
| entry | `shoal`（新建，无密码，只能密钥登录，不在 sudo/docker 组） | 跑隧道、acme.sh 续期；免密 sudo 只有 `nginx -t`、`systemctl reload nginx`、`systemctl restart shoal-tunnel` |
| jump | `relayuser`（已有） | 只授权隧道密钥转发到 10.0.0.3:22 |
| app | `shoal`（新建，唯一账号，无密码，只能密钥登录） | 跑 Shoal；免密 sudo 只有 `systemctl start/stop/restart shoal`；看状态和日志不需要 sudo |

app 上 `/srv/shoal` 是 `/home/shoal-srv` 的 bind mount（`/` 只剩 95 GB，`/home` 有 680 GB），其余路径与通用文档一致。

## 2. 操作顺序

共 7 步，按顺序做。“你”= 需要你输入密码或在网页上操作；“Claude”= Claude 在 Mac 上通过 SSH 完成。

| 步骤 | 谁 | 在哪台机器 | 用哪个账号 | 做什么 | 新建账号 |
| --- | --- | --- | --- | --- | --- |
| 1 | 你 | 浏览器：阿里云控制台 | 你的阿里云账号 | 实名认证、加解析、建只管 DNS 的 AccessKey | — |
| 2 | Claude | Mac → entry、app | entry：relayuser；app：app | 把脚本和公钥拷到两台机器的 `/tmp/shoal-campus/` | — |
| 3 | 你 | entry | relayuser（输 relayuser 的 sudo 密码） | 运行 `entry-setup.sh` | **entry 上的 `shoal`** |
| 4 | Claude | jump、app | jump：relayuser；app：app | 把 entry 生成的隧道公钥放到 jump，并拷到 app | — |
| 5 | 你 | app | app（输 app 的 sudo 密码） | 运行 `app-setup.sh` | **app 上的 `shoal`** |
| 6 | 你 | entry | relayuser（输 relayuser 的 sudo 密码），脚本以 shoal 身份运行 | 运行 `entry-cert.sh`，申请证书 | — |
| 7 | Claude | app | shoal | 部署代码、启动服务、创建网站管理员 | — |

整个过程只新建两个 Linux 账号：entry 上的 `shoal`（第 3 步）和 app 上的 `shoal`（第 5 步），都由脚本自动建，没有密码，只能用密钥登录。jump 上不建账号。

### 第 1 步　阿里云控制台（你，浏览器）

1. 域名列表里确认 shoal.example.org 的状态是“正常”（实名认证通过；没通过的新域名不会解析）。
2. 云解析 DNS → shoal.example.org → 添加记录：
   - 主机记录 `@`，类型 A，值 `203.0.113.10`
   - 主机记录 `www`，类型 A，值 `203.0.113.10`
3. RAM 访问控制 → 创建用户（勾选“OpenAPI 调用访问”）→ 只授予权限 `AliyunDNSFullAccess` → 记下 AccessKey ID 和 Secret（第 6 步要输入）。

### 第 2 步　拷贝文件（Claude，Mac 上执行）

把 `deploy/campus/` 和你 Mac 的公钥（`~/.ssh/id_ed25519.pub`，存为 `admin.pub`）拷到 entry（relayuser）和 app（app）的 `/tmp/shoal-campus/`。

### 第 3 步　entry（你）

在 Mac 终端登录 entry：

```bash
ssh entry-host
```

登录后（此时在 entry 上，账号 relayuser）执行，按提示输入 relayuser 的 sudo 密码：

```bash
sudo bash /tmp/shoal-campus/entry-setup.sh
```

它会：新建账号 `shoal`；生成隧道密钥（公钥写到 `/tmp/shoal-campus/tunnel.pub`）；装 tinyproxy；写 sudo 白名单；启动 `shoal-tunnel` 服务（此时还连不上 app，会每 10 秒重试，属正常）；加 nginx 站点并 reload。othersite 不受影响。

### 第 4 步　放隧道公钥（Claude）

Claude 读取 entry 上的 `tunnel.pub`：

- 加进 jump 上 relayuser 的 `~/.ssh/authorized_keys`，限制为 `restrict,port-forwarding,permitopen="10.0.0.3:22"`（只能借道去 app 的 22 端口）；
- 拷到 app 的 `/tmp/shoal-campus/tunnel.pub`。

### 第 5 步　app（你）

在 Mac 终端登录 app（会自动经 jump 跳转）：

```bash
ssh app
```

登录后（此时在 app 上，账号 app）执行，按提示输入 app 账号的 sudo 密码：

```bash
sudo bash /tmp/shoal-campus/app-setup.sh
```

它会：新建账号 `shoal`（数据放 `/home` 大盘，挂到 `/srv/shoal`）；写 sudo 白名单；打开 sshd 心跳；等 entry 的隧道连上（一般 10 秒内，最多等 10 分钟）；经隧道代理安装 gfortran、NetCDF、Python 3.11；登记 `shoal.service`（不启动）。

### 第 6 步　申请证书（你，entry）

第 1 步的实名认证通过后，在 Mac 终端登录 entry：

```bash
ssh entry-host
```

登录后执行（输 relayuser 的 sudo 密码，然后按提示输入 AccessKey ID 和 Secret，Secret 不回显）：

```bash
sudo -u shoal -H bash /tmp/shoal-campus/entry-cert.sh
```

证书装到 `/etc/nginx/ssl/shoal.example.org/`，以后由 shoal 账号的 crontab 自动续期。

### 第 7 步　部署代码（Claude，app 的 shoal 账号，不需要 sudo 密码）

1. 从 Mac rsync 仓库到 `/srv/shoal/Shoal`（app 不需要访问 GitHub），并拷入 `frontend/dist`。
2. `python3.11 -m venv .venv`，经 `http://127.0.0.1:7890` 安装 `backend/requirements.txt`。
3. 在 app 上编译内核（CPU 没有 AVX），跑 `scripts/smoke_test.py`。
4. 按 `deploy/campus/shoal.env.campus` 写 `/srv/shoal/shoal.env`。邮箱没定之前用 `SHOAL_MAIL_MODE=log`。
5. `sudo systemctl start shoal`，创建网站管理员账号，浏览器打开 https://shoal.example.org 检查。

## 3. 日常

| 要做的事 | 在哪 | 命令 |
| --- | --- | --- |
| 看服务状态 / 日志 | app shoal | `systemctl status shoal`、`journalctl -u shoal -f` |
| 重启 Shoal | app shoal | `sudo systemctl restart shoal` |
| 看隧道 | entry | `systemctl status shoal-tunnel`、`journalctl -u shoal-tunnel` |
| 重启隧道 | entry shoal | `sudo systemctl restart shoal-tunnel` |
| 证书 | entry shoal | 自动续期；手动：`~/.acme.sh/acme.sh --renew -d shoal.example.org --ecc --force` |
| 换 SMTP 服务器 | entry 和 app | 改 entry `/etc/default/shoal-tunnel`、app `/etc/hosts` 和 `shoal.env`，再重启两边 |

网页打不开时按这个顺序查：DNS → entry nginx（`/var/log/nginx/shoal.error.log`，502 一般是隧道断了）→ shoal-tunnel → app 上的 shoal 服务。
