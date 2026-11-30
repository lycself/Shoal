# Shoal 多用户服务器模式设计

> 状态：已实施（P1–P7，分支 multi-user-server），待在目标服务器上部署验证
> 日期：2026-11-28
> 范围：在保持桌面单人模式不变的前提下，让 Shoal 可以部署在课题组的一台服务器上，由多个独立用户各自使用。

---

## 1. 目标与非目标

### 1.1 目标

- **两种运行模式，同一份代码**
  - 桌面单人模式：保持现状，双击启动，不注册、不登录。
  - 服务器模式：部署在课题组服务器上，多个独立用户通过浏览器使用。
- **账号**
  - 用邮箱验证码注册，只允许 `@xmu.edu.cn` 和 `@stu.xmu.edu.cn` 的邮箱。
  - 支持登录、退出、找回密码、修改邮箱和密码。
  - 有管理员账号，只能在服务器命令行上创建。
- **隔离**
  - 每个用户只能看到、操作自己的项目、运行、上传文件、回收站、AI 对话和 AI 密钥。
  - WOA、ERA5、ETOPO 等公共数据的下载缓存全员共享。
- **资源分配**：管理员可以分配算力（手动和动态两种模式）和存储（每人配额）。
- **管理员只看用量**：能看到磁盘占用、并行运行数、运行次数、CPU 时长，**看不到任何项目内容**。
- **命令行与 AI 工具**：用户可以在自己的电脑上用 `shoal` 命令行操作平台，也可以让本地 AI 工具通过 MCP 访问自己的计算账号（见 §12）。

### 1.2 非目标（这一版不做）

- 团队、邀请、项目共享、fork、实时协同编辑。
- 公开的 Python 库（以后再考虑）；本地 stdio 形式的 MCP。
- 给普通用户开服务器 SSH；在服务器上执行用户的代码（例如 Jupyter）。
- 管理员查看或进入他人项目。
- 多台机器分布式计算、Docker 或每个用户一个容器。
- 桌面版连接服务器（以后可以考虑）。
- 考虑服务器上非 Shoal 程序的负载（这台机器专门运行 Shoal）。

---

## 2. 已确定的决策

| 项 | 决定 |
| --- | --- |
| 单人模式 | 不注册、不登录，行为与现在完全一致 |
| 使用场景 | 课题组协作，只有一个个独立用户，没有团队概念 |
| 注册方式 | 邮箱验证码，参考 Socriva（`~/Documents/Agent_Project/XMU_AI_Course`） |
| 邮箱域名 | 只允许 `xmu.edu.cn`、`stu.xmu.edu.cn`（完全匹配，大小写不敏感）；管理员不受限制 |
| 管理员 | 只能在服务器命令行上创建，只看用量 |
| 算力单位 | **并行运行数**：1 个 GOTM 运行 = 1 个槽位 = 1 个逻辑 CPU |
| 全局并行上限 | 可设 1～22；默认 11，最终数值在服务器上做吞吐量测试后再定 |
| 算力模式 | 手动（每人固定上限）和动态（在活跃用户之间按权重公平分配，可以给个别用户固定份额） |
| 抢占 | 不抢占正在运行的 GOTM |
| 外部负载 | 不考虑 |
| 共享缓存 | 公共数据全员共享，不计入个人配额 |
| 命令行 | 先做 `shoal` 命令行，暂不提供公开的 Python 库；以独立可执行程序发布，用服务器提供的一行脚本安装 |
| MCP | 照搬 Socriva：远程 HTTP MCP（`/api/v1/mcp`）加 OAuth 2.1 |
| 程序化访问的授权 | 命令行和 MCP 共用一套 OAuth；权限分 `read` / `run` / `write` 三级；保留手动令牌作为补充 |

---

## 3. 目标服务器

| 项 | 值 | 对设计的影响 |
| --- | --- | --- |
| CPU | 2 × Intel Xeon X5660（Westmere，2010 年） | 单核性能约为 Apple M 系列的 1/3～1/2，同样的运行要慢好几倍，所以要在界面上显示排队位置和预计等待时间 |
| 核 / 线程 | 12 物理核，开了超线程，共 24 线程 | 超过 12 个运行同时跑时会共用物理核：每个运行变慢，总吞吐量只略有提高 |
| NUMA | 2 个节点（偶数编号 CPU 在 node0，奇数在 node1） | 先交给 Linux 调度器处理，等吞吐量测试有结论后再决定要不要绑核 |
| 指令集 | 只支持 x86-64-v2，**不支持 AVX** | 内核必须在这台机器上编译，不能把别处编译的二进制拷过来；部署后必须跑一遍 smoke test |
| 内存 | 128 GB | GOTM 运行本身用不了多少；需要限制大文件分析同时进行的数量 |
| 硬盘 | 500 GB | **这是最紧张的资源**：单个 `result.nc` 最大 844 MB，现有 8 个项目已占 28 GB |
| 系统 | Ubuntu 22.04 | 自带的是 Python 3.10，需要通过 deadsnakes 安装 3.11 |
| 安全 | lscpu 显示 MDS / L1TF 漏洞在超线程下没有缓解 | 用户只能提交模型配置，不能执行任意代码，所以可以接受；**不给普通用户开 SSH** |

---

## 4. 总体架构

### 4.1 运行模式开关

用环境变量 `SHOAL_MODE` 切换：`desktop`（默认）或 `server`。

| 能力 | desktop | server |
| --- | --- | --- |
| 登录 / 注册 | 无，隐含一个本机用户 `local` | 必须登录 |
| 数据根目录 | `workspace/`（与现在相同） | `workspace/users/<uid>/` |
| 并行设置 | `settings.json` 里的 `max_parallel_runs` | 由管理员设置（见 §7） |
| 托盘、自动更新、退出接口 | 有 | 关闭（相关接口返回 404） |
| 导入 GOTM 目录 | 填本机路径 | 上传 zip（见 §6.5） |
| AI 密钥来自环境变量 | 允许 | **禁止**（防止所有用户共用一个密钥） |
| GOTM 进程优先级 | 正常 | 降低（`nice 10`） |

### 4.2 单进程

- 服务器模式下仍然只运行**一个 uvicorn 进程**（`--workers 1`）。
- 原因：调度器、事件总线和 AI 对话都保存在进程内存里，开多个进程会导致状态不一致。GOTM 本身作为子进程运行，不受这个限制。
- 账号、会话、任务记录存放在 SQLite 中，开启 WAL 模式；单进程加十几个用户，SQLite 完全够用。
- 不引入 PostgreSQL、Redis、Celery。这是和 Socriva 的主要区别，见 §5.8。

### 4.3 "当前用户"上下文：保证只有一套代码

现在所有项目路径都从 `config.projects_dir()` 取得（[config.py:52](../backend/shoal/config.py)、[projects.py:48](../backend/shoal/projects.py)）。改造方式如下：

1. **新增 `shoal/context.py`**，用一个 `ContextVar[User]` 保存当前用户。`User` 包含 `id`、`role` 和 `root`（数据根目录）。
2. **把路径函数改成依赖当前用户：**
   - `user_root()`：桌面模式返回 `workspace()`；服务器模式返回 `workspace()/users/<uid>`。
   - `projects_dir()` 改为 `user_root()/projects`；回收站、`settings.json`、`imports` 也都放到 `user_root()` 下。
   - `cache_dir()` 保持 `workspace()/cache` 不变，全员共享。
3. **在 ASGI 中间件里设置当前用户**：根据 cookie 查出会话，把用户写进 ContextVar。大部分接口函数不用改，因为它们本来就是通过 `projects.*` 读写路径的。
4. **后台线程要显式传递用户。** `ThreadPoolExecutor` 不会自动继承 ContextVar，所以：
   - `Job` 增加 `owner` 字段；
   - 任务执行的函数一开始先进入 `with as_user(job.owner):`；
   - AI 助手的 `_loop` 线程和 3D 任务的线程同样处理。
5. **默认拒绝（fail closed）**：服务器模式下如果 ContextVar 没有设置，`user_root()` 直接抛出异常，**绝不退回到 `workspace/` 根目录**。为此要写一个测试专门覆盖这种情况。

### 4.4 目录结构（服务器模式）

```
/srv/shoal/workspace/
  shoal.db                 SQLite：用户、会话、验证码、任务、审计、服务器设置
  cache/                   共享缓存（era5/ woa/ woabox/ etopo/），只有后端能写
  users/<uid>/
    projects/<pid>/        与现在的项目结构相同
    imports/               上传后解压的 GOTM 目录
    trash/
    settings.json          个人设置：语言、AI 助手（base_url / model / api_key / auto_apply）
  tmp/<uid>/               下载时裁剪生成的临时文件，1 小时后清理
  benchmark.json           并行吞吐量测试结果（在管理员页面展示）

/srv/shoal/downloads/      命令行程序包和 install.sh / install.ps1（见 §12.6），由 Caddy 直接提供静态下载
```

`<uid>` 是随机生成的 ID（例如 `u_3f9a1c2b`），不用用户名，这样改用户名时不用移动目录。

### 4.5 运行目录改用相对路径

现在运行目录里的 `gotm.yaml` 写的是 `meteo.dat` 的**绝对路径**（在 L40S 上远程运行时曾经需要用 sed 改写）。迁移到 `users/<uid>/` 之后，这些路径都会失效。所以第一阶段要把 `prepare_run` 改成写相对路径，这对桌面版也有好处。

### 4.6 SQLite 表

| 表 | 主要字段 |
| --- | --- |
| `users` | `id`, `username`（唯一，不分大小写）, `email`（唯一，不分大小写）, `display_name`, `password_hash`, `role`（`user` \| `admin`）, `status`（`active` \| `disabled`）, `created_at`, `last_login_at`, `quota_gb`, `run_cap`, `weight`, `pinned_slots`（后四项为 NULL 时使用默认值） |
| `sessions` | `id`, `token_hash`, `user_id`, `created_at`, `expires_at`, `last_seen_at`, `ip`, `user_agent` |
| `verifications` | `id`, `email`, `purpose`（`register` \| `reset` \| `email_change`）, `code_hash`, `expires_at`, `attempts`, `created_at` |
| `login_audit` | `at`, `identifier`, `user_id`, `outcome`, `ip`, `user_agent` |
| `admin_actions` | `at`, `admin_id`, `action`, `target_user_id`, `detail`（不记录密码） |
| `jobs` | `id`, `user_id`, `kind`, `project`, `label`, `status`, `progress`, `message`, `error`, `created`, `started`, `finished`, `spec`（JSON，用来在重启后恢复排队任务） |
| `usage` | `user_id`, `bytes`, `scanned_at` |
| `server_settings` | `key`, `value`（JSON）：算力模式、全局槽位、默认配额等，管理员在界面上修改后立即生效 |
| `oauth_clients` | `client_id`, `name`, `redirect_uris`, `created_at`（包括预先登记的 `shoal-cli`） |
| `oauth_requests` | 待确认的授权请求：`id`, `client_id`, `redirect_uri`, `resource`, `scopes`, `state`, `code_challenge`, `expires_at` |
| `oauth_grants` | `id`, `user_id`, `client_id`, `scopes`, `resource`, `created_at`, `revoked_at` |
| `oauth_tokens` | `id`, `grant_id`, `kind`（`access` \| `refresh` \| `code` \| `manual`）, `token_hash`, `expires_at`, `used_at`, `last_used_at` |
| `api_calls` | `at`, `grant_id`, `tool_or_endpoint`, `args_summary`, `status`（保留 90 天） |
| `proposals` | `id`, `user_id`, `project`, `config_id`, `spec_patch`, `reason`, `source`（`assistant` \| `mcp`）, `status`, `created_at` |

数据库结构的迁移用一个简单的 `schema_version` 加上顺序执行的 SQL 脚本，不引入 Alembic。

---

## 5. 账号与认证

### 5.1 用户名与密码规则

- **用户名**：3～32 个字符，只能用 `a-z 0-9 _ . -`，不分大小写，不能包含 `@`。
- **登录**：可以用用户名或邮箱。含 `@` 的就按邮箱处理，这个判据是确定的（做法与 Socriva 相同）。
- **密码**：至少 8 位，不能是纯数字，不能与用户名相同。
- **密码哈希**：PBKDF2-SHA256，随机盐 16 字节，存储格式为 `pbkdf2_sha256$迭代次数$盐$摘要`，与 Socriva 一致，只用标准库。迭代次数在 X5660 上实测确定，目标是单次哈希约 0.3 秒。哈希值里记录了迭代次数，以后可以平滑升级。

### 5.2 注册流程

```
1. POST /api/auth/register/code   {email}
   - 邮箱转为小写，域名必须完全等于 xmu.edu.cn 或 stu.xmu.edu.cn
   - 如果邮箱已被注册 → 提示"该邮箱已被使用"
   - 同一邮箱 60 秒内只能发一次（冷却）；按 IP 限流：每分钟 12 次
   - 生成 6 位数字验证码，数据库只存它的 sha256，有效期 10 分钟；
     新验证码会让同一邮箱、同一用途的旧验证码作废
   - 发送邮件

2. POST /api/auth/register   {username, display_name, email, code, password, confirm_password}
   - 校验验证码：同一条验证码输错 5 次即作废，需要重新获取
   - 在同一个事务里再次检查用户名和邮箱是否唯一（数据库唯一索引兜底）
   - 创建用户，status = active
   - 创建会话、设置 cookie，直接进入系统；在 login_audit 记一行 register
```

### 5.3 登录、退出、会话

- **登录** `POST /api/auth/login {identifier, password}`：
  - 账号被停用时提示"该账号已被停用，请联系管理员"；
  - 用户名或密码错误时统一提示"账号或密码错误"，不区分是哪一项错了；
  - 按 IP 限流：每分钟 20 次；
  - 成功和失败都写入 `login_audit`。
- **会话放在服务器端**（这一点与 Socriva 的 JWT 不同）：
  - cookie `shoal_session` 里放 32 字节的随机令牌，数据库只存它的 sha256；
  - cookie 设置 `HttpOnly; Secure; SameSite=Lax`，有效期 30 天，每次访问都会顺延；
  - 改密码、重置密码、停用账号时，直接删除该用户的全部会话，立即生效；不需要 Socriva 那种 `pwd_ver` 机制。
- **为什么用 cookie 而不是 Bearer 令牌**：WebSocket、`<img>` 图片、`<a download>` 下载 nc 文件，浏览器都会自动带上 cookie；用 Bearer 的话得把令牌拼进 URL。
- **防 CSRF**：除了 `SameSite=Lax`，所有会修改数据的请求（POST/PUT/PATCH/DELETE）和 WebSocket 握手都要检查 `Origin` 是否等于 `SHOAL_PUBLIC_URL`。
- **命令行和 MCP 不用 cookie**：它们用 `Authorization: Bearer` 携带 OAuth 令牌（见 §12.2），只能访问 `/api/v1/**`。这类请求不靠 cookie，所以不做 Origin 检查。中间件根据 cookie 或 Bearer 令牌设置当前用户，之后的处理完全一样。
- **退出** `POST /api/auth/logout`：删除当前会话。
- **退出所有设备** `POST /api/auth/logout-all`：删除该用户的全部会话。

### 5.4 找回密码与修改账号信息

| 操作 | 流程 |
| --- | --- |
| 找回密码 | `POST /api/auth/reset/code {email}`，返回统一提示"如果该邮箱已注册，验证码已发送"；然后 `POST /api/auth/reset {email, code, password}`，成功后清空该用户的全部会话。**管理员不能自助找回**，只能用命令行重置 |
| 修改密码 | 登录状态下提交旧密码和新密码；成功后清空其他会话，保留当前会话 |
| 修改邮箱 | 先验证当前密码，再向**新邮箱**发验证码，新邮箱同样必须是 xmu 域名；确认后向旧邮箱发一封通知 |
| 修改显示名 | 直接修改 |
| 修改用户名 | 第一版不支持 |

### 5.5 管理员账号

- 只能通过命令行创建：`python -m shoal.admin create-admin --username ops --email ...`，密码在终端里交互输入。
- 注册接口永远不会创建 admin。
- 管理员也是一个完整的用户：有自己的 `users/<uid>/` 目录，可以正常建项目、跑模型。课题组里管理员本人通常也在做研究。

### 5.6 邮件

| 环境变量 | 说明 |
| --- | --- |
| `SHOAL_MAIL_MODE` | `smtp` 或 `log`（开发时用：邮件内容写进日志和 `workspace/mail-log/`） |
| `SHOAL_SMTP_HOST` / `PORT` / `USERNAME` / `PASSWORD` / `FROM` / `FROM_NAME` | SMTP 配置 |
| `SHOAL_SMTP_TLS` / `SHOAL_SMTP_SSL` | 587 端口用 STARTTLS，465 端口用 SSL |

- 规则与 Socriva 相同：**先检查、后操作**。SMTP 配置不完整时，注册和找回密码接口直接返回缺少哪一项，不会先生成验证码再发送失败。
- 通知类邮件（注册成功、邮箱已修改、管理员重置了密码）在事务完成后尽力发送，发送失败不会回滚账号操作。
- 部署前要确认两件事：服务器能连出 465 或 587 端口；有一个可用的发信邮箱和它的 SMTP 授权码。

### 5.7 认证相关接口一览

| 接口 | 是否需要登录 |
| --- | --- |
| `GET /api/me` → `{mode, user \| null}` | 否；桌面模式始终返回本机用户 |
| `POST /api/auth/register/code`、`/register`、`/login`、`/reset/code`、`/reset` | 否 |
| `POST /api/auth/logout`、`/logout-all`、`/password`、`/email/code`、`/email`、`PATCH /api/me` | 是 |
| `GET /api/me/grants`、`DELETE /api/me/grants/{id}`、`POST /api/me/tokens`（手动令牌）、`GET /api/me/calls` | 是（授权管理） |
| `/.well-known/*`、`/oauth/register`、`/oauth/authorize`、`/oauth/token` | 否（OAuth 流程本身，见 §12.2） |

### 5.8 和 Socriva 的对照

| 做法 | Socriva | Shoal |
| --- | --- | --- |
| 6 位验证码、只存 sha256、10 分钟有效、按用途区分 | 有 | 照搬 |
| 限制邮箱域名 | 写死在代码里 | 配置项 `SHOAL_EMAIL_DOMAINS`，服务器模式默认这两个域名 |
| 同一验证码的输错次数 | 不限制（只按 IP 限流） | **输错 5 次作废** |
| 同一邮箱重发间隔 | 没有 | **60 秒** |
| 令牌 | JWT Bearer，加 `pwd_ver` 让旧令牌失效 | 服务器端会话加 HttpOnly cookie |
| 停用代替删除 | 有 | 照搬 |
| 登录审计 | 有 | 照搬 |
| 管理员只能用命令行建、不能自助找回密码 | 有 | 照搬 |
| 教师注册需审核 | 有 | 不需要（只有一种普通用户） |
| MCP | 远程 Streamable HTTP，加 OAuth 2.1（动态注册、PKCE、刷新令牌轮换） | **照搬**；命令行也走这套授权；不做选择课程和逐项批准 |
| 存储与基础设施 | PostgreSQL、Redis、Celery | SQLite，进程内实现 |

---

## 6. 用户隔离

### 6.1 路径校验

- `pid`、`rid`、`cid`、`eid`、`sid`、`jid`、文件名 `name`：一律只允许 `^[A-Za-z0-9._-]{1,128}$`，并且不能是 `.` 或 `..`。
- 拼好路径后要先 `resolve()`，再检查结果仍在 `user_root()` 之内。
- 这一点**对 `/runs/{rid}/file/{name}` 尤其重要**：它直接把磁盘上的文件返回给浏览器。

### 6.2 接口分类

现有的 63 个 HTTP 接口加 1 个 WebSocket，按下表处理：

| 类别 | 接口 | 服务器模式下的规则 |
| --- | --- | --- |
| 公开 | `/api/health`、`/api/auth/*`（不需要登录的那几个） | 不需要登录 |
| 需要登录，所有人返回相同内容 | `/api/kernel`、`/api/hosts`、`/api/templates`、`/api/fabm_yaml`、`/api/foodweb`、`/api/shelf_regions`、`/api/point`、`/api/landmask` | 需要登录；只读或只使用共享缓存 |
| 需要登录，按用户隔离 | `/api/projects/**`（41 个）、`/api/settings`、`/api/jobs`、`/api/jobs/{jid}/cancel`、`/api/assistant/*`、`/api/events` | 路径从 `user_root()` 解析；访问不属于自己的项目、运行、任务或对话时一律返回 **404**（不返回 403，不暴露对方是否存在） |
| 视角随角色变化 | `/api/system` | 普通用户只看到自己的并行上限、正在运行和排队的数量、配额用量，以及全局是否繁忙；机器详情只对管理员显示 |
| 仅桌面版 | `/api/app/update/*`、`/api/app/quit` | 返回 404；`/api/app` 只返回版本号和当前模式 |
| 新增 | `/api/auth/*`、`/api/me`、`/api/admin/*` | `/api/admin/*` 要求 `role = admin` |
| 新增，供命令行和 MCP 使用 | `/api/v1/**`、`/api/v1/mcp`、`/api/v1/dl/<签名>` | 只接受 Bearer 令牌（签名下载链接除外），并检查令牌的资源绑定和权限级别；隔离规则与上面相同（见 §12） |
| 新增，公开 | `/.well-known/*`、`/oauth/*`、`/install.sh`、`/install.ps1`、`/downloads/*` | 不需要登录 |

**测试要求**：建两个用户 A 和 B。A 用 B 的 `pid`、`rid`、`jid`、`conv`、文件名去访问上表的每一个隔离接口，结果必须全部是 404。

### 6.3 事件推送

现在的 `events.emit()` 会把事件推给所有 WebSocket 连接（[events.py](../backend/shoal/events.py)）。改造如下：

- `emit(name, payload, owner=...)`：每个事件都带上所属用户。每个 WebSocket 订阅也记下连接者的 `user_id`，只投递属于他的事件。
- 要改的发送点：`runner.py` 5 处、`assistant/agent.py` 7 处、`threed/shelf.py` 1 处。
- 默认拒绝：服务器模式下，没有 `owner` 的事件直接丢弃。全局广播（比如"系统即将重启"）要用单独的 `broadcast()`。
- WebSocket 连接时发送的 `hello` 里的任务列表，也只包含该用户自己的任务。

### 6.4 AI 助手

- `CONVERSATIONS` 的键从 `conv` 改为 `(user_id, conv)`。拿着别人的 `conv` 发消息，会得到一个全新的空对话。
- 工具函数（`list_projects`、`run_configs`、`compare_runs` 等）都在 `as_user(...)` 里执行，自然只能看到自己的项目。
- API 密钥只从个人的 `settings.json` 读取。服务器模式下 `load_settings()` **不再读取** `SHOAL_ASSISTANT_API_KEY` 和 `OPENAI_API_KEY`（[config.py:169](../backend/shoal/config.py)）。
- `GET /api/settings` 永远不返回完整的密钥，只返回 `sk-…末尾4位`。
- **工具注册表**：把 [agent.py](../backend/shoal/assistant/agent.py) 里的 `TOOLS` 和 `_tool()` 迁到 `shoal/ops.py`，每个工具声明它需要的权限级别。内置助手和 MCP 共用这一份（见 §12.1）。
- **提案**：`PROPOSALS` 现在是内存里的全局字典，要改成写进 `proposals` 表，按用户隔离、重启后不丢失。内置助手的提案和 MCP 在没有 write 权限时生成的提案，都在网页上的同一个地方批准。

### 6.5 导入 GOTM 目录

- **现状的问题**：`import_site(site_dir, Path(spec["path"]))`（[runner.py:149](../backend/shoal/runner.py)、[sites/builder.py:123](../backend/shoal/sites/builder.py)）会读取服务器上的任意路径。在服务器模式下，这意味着可以用它复制别人目录里的文件。
- **服务器模式的做法：改为上传 zip。**
  - 大小上限 200 MB；
  - 解压时拒绝符号链接、绝对路径和 `..`（防止 zip slip）；
  - 解压到 `user_root()/imports/<随机id>/`，再从这里导入。
- 桌面模式保留现在的填路径方式。

### 6.6 参数覆盖项（overrides）

配置里的 `overrides` 会通过 `yamlio.set_path` 写进 FABM yaml（[ecosystem/builder.py:158](../backend/shoal/ecosystem/builder.py)）。服务器模式下要限制：

- `path` 必须在宿主模型的参数目录里存在；
- `value` 只能是数字、布尔值或短的枚举字符串。

这样就杜绝了通过覆盖项写入文件路径的可能。上线前要逐一审查 FABM、GOTM 的 yaml 里有哪些字段是文件路径。

---

## 7. 算力调度

### 7.1 基本单位

- **槽位**：1 个 GOTM 运行占 1 个槽位，对应 1 个逻辑 CPU。
- 3D 陆架任务要拆成**一个个水柱**，每个水柱作为一个单位进入同一个调度器。现在 `shelf.py` 自己新建线程池（[shelf.py:293](../backend/shoal/threed/shelf.py)），这一点必须改掉。
- 站点构建（下载 ERA5、WOA 等）主要是网络 IO，不占 GOTM 槽位。它走单独的 IO 池：全局 2 个，每人同时最多 1 个。

### 7.2 全局设置（管理员界面里修改，立即生效）

| 设置 | 默认值 | 范围 / 说明 |
| --- | --- | --- |
| 算力模式 | 动态 | 手动 / 动态 |
| 全局并行运行数 S | 11 | 1～22（逻辑 CPU 数 − 2）；最终默认值由吞吐量测试决定 |
| 新用户默认上限 | 4 | 手动模式下使用 |
| 新用户默认权重 | 1 | 动态模式下使用 |
| 同时进行的大文件分析数 | 2 | 结果分析类接口共用的信号量 |

管理员界面上，并行运行数旁边固定显示这样一段提示：「本机 12 个物理核 / 24 线程。超过 12 个运行时会共用物理核，单个运行变慢，总吞吐量只略有提高。」同时展示 `benchmark.json` 里的曲线，横轴是并行数，纵轴是每小时完成的运行数和单个运行的耗时。

### 7.3 每个用户的设置

| 字段 | 手动模式 | 动态模式 |
| --- | --- | --- |
| 上限 `run_cap` | 这个用户最多同时跑几个（留空使用默认值） | 可选的封顶值（留空表示不封顶） |
| 权重 `weight` | 不使用 | 分配份额时的权重 |
| 固定份额 `pinned_slots` | 不使用 | 先保证给这个用户的槽位数（在需求范围内） |

### 7.4 分配算法

分配算法写成一个**纯函数**，方便单独做单元测试。输入是：S、每个用户的需求 `d`（正在运行数加排队数）、`w`、`cap`、`pin`。输出是每个用户的目标份额 `alloc`。

```python
def allocate(S, users, mode):
    alloc = {u: 0 for u in users}
    limit = {u: min(u.d, u.cap if u.cap is not None else INF) for u in users}
    if mode == "manual":
        for u in users:
            alloc[u] = limit[u]          # 总和可能超过 S，由派发时的全局槽位限制兜底
        return alloc
    # 动态：先满足固定份额
    for u in users:
        a = min(u.pin or 0, limit[u], S)
        alloc[u] = a; S -= a
    # 再逐个分配剩余槽位：每次给 w / (已分配 + 1) 最大的用户（加权公平分配的整数版本）
    while S > 0:
        cand = [u for u in users if alloc[u] < limit[u]]
        if not cand: break
        u = max(cand, key=lambda u: (u.w / (alloc[u] + 1), -u.oldest_queued_at))
        alloc[u] += 1; S -= 1
    return alloc
```

S 最多 22，逐个分配的计算量可以忽略。

### 7.5 派发

- **触发时机**：有运行结束、有新提交、有任务取消，或者管理员改了设置。每次触发都重新计算 `alloc`。
- **派发规则**：只要还有空闲槽位，就从"`alloc − 正在运行数` 最大且大于 0"的用户那里，取他排队最早的一个单位启动。
- **手动模式**：先选"正在运行数 / 上限"最小的用户，再选排队最早的单位。总数受 S 限制。
- **不抢占**：GOTM 只在结束时写 restart，中途杀掉就白算了。如果某个用户的正在运行数暂时超过他的 `alloc`，就只停止给他派发新的，等现有运行自然结束。管理员调低 S 时也一样，已经在跑的继续跑完。
- **单人模式**：只有一个用户，S 就是 `max_parallel_runs`，行为与现在相同。
- **进程优先级**：服务器模式下 GOTM 用 `nice -n 10` 启动（通过 `gotm_popen_kwargs` 里的 `preexec_fn` 设置），这样即使 22 个运行同时在跑，网页仍然能及时响应。

### 7.6 排队可见性

- 任务列表里显示「前面还有 N 个运行，预计等待约 X 分钟」。
- **耗时估算**：用这台机器上的历史运行速度（每模拟一天、每一层要多少秒，按宿主模型分别统计），乘以待运行任务的天数和层数。新部署时还没有历史数据，就用吞吐量测试的结果作为初值。
- 新建运行时，也显示预计耗时和结果文件大小（见 §8.3）。

### 7.7 任务持久化

- 所有任务都写进 `jobs` 表，其中 `spec` 字段保存重新执行所需的全部参数。
- **服务启动时**：
  - 状态为 `running` 的任务改成 `interrupted`，对应的运行记录也同步更新；systemd 用 `KillMode=control-group`，保证 GOTM 子进程跟着服务一起退出；
  - 状态为 `queued` 的任务重新放回队列；
  - 3D 任务以水柱为单位续跑，已经完成的水柱直接跳过。
- 任务历史保留 90 天，同时也用于统计每个用户的 CPU 时长（见 §9）。

---

## 8. 存储

### 8.1 配额

- 每个用户有 `quota_gb`；为 NULL 时使用默认值，默认 60 GB（可调）。
- **用量统计**：扫描 `user_root()` 的总大小，缓存在 `usage` 表里。以下时机更新：每个运行结束、删除运行或项目、清空回收站之后，以及每天凌晨一次。**不在每次请求时实时扫描。**
- **用到 90%**：首页和新建运行的界面上显示黄色提示。
- **用到 100%**：禁止新建运行、启动 3D 任务、构建或导入站点，接口返回具体原因，并提示可以清理旧运行或减少输出。已经在运行和排队的任务不受影响，即使它们完成后会超出配额。

### 8.2 全局保护

- **磁盘剩余下限**：默认 50 GB。剩余空间低于这个值时，全站暂停派发新运行（已在跑的不受影响），管理员页面显示红色警告。
- **超额分配提醒**：如果 Σ 所有人的配额 > 磁盘总量 − 缓存上限 − 剩余下限，管理员页面显示黄色提醒。这只是提醒，不阻止设置。

### 8.3 运行前预估结果大小

```
字节数 ≈ 输出变量数 × (层数 × 3D 变量占比 + 2D 变量占比) × 输出步数 × 4
```

- 如果"当前用量 + 已排队任务的预估之和 + 这次的预估"超出配额，就不允许提交。
- 同时给出建议：减少输出变量（现在已经支持 `out_vars`），或者加大输出间隔。
- 公式里的系数要用现有的 161 个运行校准，误差目标在 ±20% 以内。

### 8.4 回收站

- 删除的项目进入 `user_root()/trash/`。默认 30 天后自动清空（天数可调），用户也可以随时手动清空。
- 管理员只能看到每个人回收站的总大小，看不到里面的内容。

### 8.5 共享缓存

现在缓存文件是直接用 `write_text` 写入的（[data/sources.py:94](../backend/shoal/data/sources.py)、`:132`、`:221`、`:306`、`:341`），没有任何加锁。改造如下：

- **原子写入**：统一使用 `atomic_write_text(path, text)`：先在同一目录下写临时文件，再用 `os.replace` 替换。
- **同一份数据只下载一次**：按缓存文件路径加进程内锁。同一时间有多个请求要同一个 key 时，只有第一个去下载，其余的等它完成后直接读取。
- **缓存上限**：默认 20 GB（现在实际只用了 192 MB）。超过上限时，按最近访问时间淘汰最久没用的文件。管理员可以手动清空缓存。
- 缓存不计入任何人的配额，用户也没有删除缓存的接口。

---

## 9. 管理员后台

只有三页，遵循现有的 UI 规范：不用卡片布局，每页只有一个主按钮。

### 9.1 用户

| 列 | 说明 |
| --- | --- |
| 用户名、显示名、邮箱、角色、状态 | |
| 注册时间、最后登录时间 | |
| 磁盘用量 / 配额 | 包含回收站 |
| 项目数、运行次数 | **只有数字，不显示名称** |
| 正在运行 / 排队 | |
| 近 30 天 CPU 时长 | 从 `jobs` 表统计 |
| 上限 / 权重 / 固定份额 | 当前模式下实际生效的那几项可以直接编辑 |
| 命令行 / MCP 授权数、近 30 天调用次数 | 只有数字，看不到调用内容 |

可以执行的操作：

- 停用或启用账号：停用时立即删除该用户的全部会话、吊销他的全部 OAuth 授权，并取消他排队中的任务；正在运行的任务继续跑完。
- 修改配额和算力参数。
- 修改邮箱：用于学生毕业后学校邮箱失效的情况。
- **重置密码**：系统生成一个临时密码，**直接发到用户的邮箱，管理员看不到这个密码**。用户下次登录时必须修改。整个过程写进 `admin_actions`，并邮件通知本人。这样即使管理员有能力重置密码，也无法在用户不知情的情况下登录进去。

**管理员看不到**：项目名称、配置、运行结果、AI 对话、AI 密钥、回收站里的内容。

### 9.2 资源

- 切换算力模式；设置全局并行运行数（附带硬件提示和吞吐量曲线）；设置默认上限和权重；设置大文件分析的并发数。
- 设置默认配额、磁盘剩余下限、回收站保留天数、缓存上限。
- **实时状态**：
  - 槽位使用情况，例如 9/11；
  - 每个用户正在运行和排队的数量，以及他的目标份额；
  - CPU 负载、内存、磁盘总量和剩余空间。

### 9.3 系统

- 版本号、内核状态（可执行文件是否存在、smoke test 结果）。
- SMTP 状态：配置是否完整；可以发一封测试邮件给自己。
- 缓存大小，以及"清空缓存"按钮。
- 命令行程序包：`/srv/shoal/downloads/cli/` 里有哪些版本、当前推荐的版本。
- 登录审计：最近 500 条。
- 管理员操作记录。

### 9.4 命令行 `python -m shoal.admin`

| 命令 | 用途 |
| --- | --- |
| `create-admin` | 创建管理员（交互输入密码） |
| `reset-password <username>` | 重置任意账号的密码，包括管理员 |
| `disable` / `enable <username>` | 停用或启用账号 |
| `list-users` | 列出所有用户和他们的用量 |
| `set-quota <username> <GB>` | 修改配额 |
| `import-workspace --from <dir> --user <username>` | 把一个桌面版的 workspace 导入给某个用户（见 §13） |

---

## 10. 前端改动

1. **启动时**先请求 `GET /api/me`。
   - 桌面模式：直接进入应用，界面与现在一样。
   - 服务器模式且未登录：显示**登录页**，包括登录、注册、找回密码三个状态。注册时先获取验证码，有 60 秒倒计时。
2. **`api.ts`**：收到 401 时回到登录页；登录成功后重新建立 WebSocket 连接。请求是同源的，cookie 会自动带上，不需要额外处理。
3. **侧栏底部**加一个用户菜单：显示名、账号设置（改密码、改邮箱、退出、退出所有设备）。管理员额外显示"管理"入口。
4. **设置页**：服务器模式下不显示 `max_parallel_runs`，改为显示「你的并行上限：N（由管理员分配）」；AI 助手的设置是个人的。
5. **首页和新建运行的界面**：显示磁盘用量条；新建运行时显示预计大小、预计耗时和排队位置。
6. **站点页**：服务器模式下，"导入 GOTM 目录"改成上传 zip。
7. **自动更新提示**（`AppUpdate.tsx`）：服务器模式下隐藏。
8. 新增**管理员页面**，就是 §9 的三页。
9. 新增 **OAuth 授权确认页**：命令行或 AI 工具申请访问时，在这里显示客户端名称、回调地址的主机名、申请的权限（默认全部勾选，用户可以去掉），由用户批准或拒绝（见 §12.2）。
10. **账号设置里新增"授权管理"**：列出已授权的客户端（例如「MCP · Claude Code」「shoal-cli · MacBook」），显示权限、最后使用时间和调用记录，可以吊销；也可以在这里生成手动令牌。
11. **提案**：内置助手和 MCP 生成的配置修改提案，在同一个地方列出和批准。
12. 新增**"命令行与 AI 工具"使用说明页**（见 §12.7）。

---

## 11. 部署（Ubuntu 22.04，X5660）

### 11.1 安装

```bash
sudo apt install build-essential gfortran cmake git libnetcdff-dev netcdf-bin
sudo add-apt-repository ppa:deadsnakes/ppa
sudo apt install python3.11 python3.11-venv python3.11-dev
sudo useradd --system --create-home --home-dir /srv/shoal shoal
```

1. 以 `shoal` 用户的身份 clone 仓库，然后在项目根目录运行 `python3.11 -m venv .venv`，再安装依赖。
2. **在这台机器上编译内核**：运行 `kernel/build.py`。机器不支持 AVX，所以绝不能拷贝别处编译的二进制。
3. 前端：在开发机上运行 `pnpm build`，把生成的 `frontend/dist` 拷到服务器即可。前端文件与平台无关，服务器上不需要装 Node。
4. 运行 `scripts/smoke_test.py`。如果某个依赖用到了 AVX 指令，会在这一步以 "Illegal instruction" 报错。

### 11.2 systemd

```ini
[Service]
User=shoal
WorkingDirectory=/srv/shoal/Shoal/backend
EnvironmentFile=/srv/shoal/shoal.env      # SHOAL_MODE=server、SMTP、SHOAL_PUBLIC_URL 等
ExecStart=/srv/shoal/Shoal/.venv/bin/uvicorn shoal.server:app --host 127.0.0.1 --port 8765 --workers 1
KillMode=control-group
Restart=on-failure
```

### 11.3 HTTPS

- 用 Caddy 做反向代理，它默认支持 WebSocket 转发。
- 有校内域名时，直接申请证书；只有 IP 地址时，用 `tls internal`，然后在课题组成员的电脑上信任 Caddy 的根证书。
- 防火墙只开放 443 端口，以及管理员用的 22 端口。

### 11.4 吞吐量测试

`scripts/bench_parallel.py`：用同一个案例（20 年、标准层数），分别同时跑 1、6、11、16、22 个运行，记录"每小时完成的运行数"和"单个运行的耗时"，结果写入 `workspace/benchmark.json`。部署后先跑这一次，再根据结果定默认的 S。

### 11.5 备份

- `shoal.db`：每晚用 `sqlite3 .backup` 备份一次。
- `users/*/projects` 下的配置和元数据：每晚 rsync 到另一块盘，**不包括 `result.nc`**（结果文件太大，可以重新计算）。
- 共享缓存不备份。

### 11.6 升级

```bash
git pull
```

拉取代码后，按需重新编译内核和前端，然后执行 `systemctl restart shoal`。重启时正在运行的任务会被标记为 interrupted，排队中的任务会自动恢复。服务器模式下不使用桌面版的自动更新。

### 11.7 命令行程序包

- 运行 `scripts/sync_cli_downloads.py --version x.y.z`：从 GitHub Release 下载四个平台的程序包、sha256 和 `cli-latest.json`，放进 `/srv/shoal/downloads/cli/<版本>/`，再更新 `latest.json`。
- 如果服务器访问不了 GitHub，就在开发机上下载好，再用 rsync 传上去。
- `install.sh` 和 `install.ps1` 由后端根据 `SHOAL_PUBLIC_URL` 生成，所以脚本里的服务器地址始终是对的。
- 在 Caddy 里配置 `/downloads/*` 为静态文件，其余请求转发给 uvicorn。

---

## 12. 命令行与 MCP

### 12.1 总览

- 用户**在自己的电脑上**操作平台。服务器的 SSH 只给管理员。
- 有两个入口：
  - `shoal` 命令行；
  - 本地 AI 工具（Claude Code、Codex、Claude Desktop 等）通过**远程 MCP** 连接到自己的计算账号。
- **暂不提供公开的 Python 库。** 命令行内部访问接口的模块只供它自己使用，不对外承诺稳定。
- 两个入口都只是网页之外的**另一种客户端**：用户隔离、调度、配额全部在服务器上检查，没有任何绕过的余地。

```
服务器
  shoal/ops.py      工具注册表（每个工具 = 名称 + JSON Schema + 实现 + 所需权限）
    ├─ 内置 AI 助手（现有的 11 个工具迁到这里）
    ├─ /api/v1/mcp  远程 MCP（Streamable HTTP）  ← 用户本地的 AI 工具
    └─ /api/v1/...  稳定接口                    ← shoal 命令行
  /oauth/*          OAuth 2.1 授权服务器，命令行和 MCP 共用
```

工具只在服务器端注册一次。新增一个工具后，内置助手和 MCP 立刻就能用，不需要用户升级客户端。

### 12.2 授权：OAuth 2.1，移植自 Socriva

Socriva 的实现在 `XMU_AI_Course/apps/api/app/modules/mcp/`（`oauth.py`、`router.py`），已经过真实环境验证，2026-10-29 正式上线。Shoal 移植其中的 OAuth 部分，去掉"选择课程"和"逐项批准"的流程。

| 环节 | 做法 |
| --- | --- |
| 元数据 | `/.well-known/oauth-protected-resource/api/v1/mcp` 和 `/.well-known/oauth-authorization-server`。MCP 客户端在收到 401 后，根据 `WWW-Authenticate: Bearer resource_metadata=…` 自动发现授权服务器 |
| 客户端注册 | `POST /oauth/register`：动态注册公共客户端，回调地址必须精确匹配，`token_endpoint_auth_method = none`。命令行是一个预先登记的公共客户端 `shoal-cli`，回调地址为 `http://127.0.0.1:<任意端口>/callback`（按 RFC 8252，回环地址允许端口变化） |
| 授权 | `GET /oauth/authorize`：只支持授权码模式加 PKCE S256。跳转到 Shoal 网页上的**授权确认页**，需要已经登录 |
| 确认页 | 显示客户端名称、回调地址的主机名、申请的权限；用户可以取消勾选某些权限，然后批准或拒绝 |
| 令牌 | `POST /oauth/token`：用授权码换令牌，或者刷新令牌。令牌是不透明的随机串，数据库只存哈希。访问令牌有效 1 小时；刷新令牌有效 30 天，每次刷新都会换新。**如果旧的刷新令牌被再次使用，就判定为泄露，吊销整个授权** |
| 资源绑定 | 令牌绑定到申请时声明的资源：`/api/v1/mcp`（MCP）或 `/api/v1`（命令行）。MCP 拿到的令牌不能直接调用 REST 接口，反过来也一样 |
| 授权记录 | 每个"用户 + 客户端"对应一条授权记录，在网页的"授权管理"里列出；吊销后，这条授权下的所有令牌立即失效 |

**权限分三级**：

| 权限 | 能做什么 |
| --- | --- |
| `shoal:read` | 只读：项目、配置、运行、结果图表数据、陆架研究、回收站、用量；下载结果 |
| `shoal:run` | 新建：项目、站点构建、上传 GOTM 设置、配置、实验、参数扫描、陆架研究；提交和取消运行 |
| `shoal:write` | 修改或删除已有的项目、站点、配置、实验、运行标签、偏好设置；批准提案；回收站恢复和清空 |

- **MCP 等同于用户登录网页后的全部操作**（2026-12-01 决定），只有管理账号本身的事不给：密码、邮箱、登录会话、访问令牌和授权、AI 助手的密钥和服务地址，以及管理员控制台。客户端不指定权限时默认申请全部三级；确认页上客户端申请的权限默认全部勾选，用户可以去掉。命令行仍默认申请 `read` + `run`，需要时 `shoal login --scopes read,run,write`。
- **什么时候作废授权**：
  - 账号被停用、或管理员重置了密码：吊销该用户的全部授权；
  - 用户自己改密码：保留授权，在授权管理里可以看到。
- **限流**：每个令牌每分钟 120 次请求；每个授权每小时最多提交 200 个运行（可调）。
- **手动令牌**（给没有浏览器的环境用）：在授权管理里生成，设置名称、权限、有效期（默认 90 天）。令牌只在生成时显示一次，在数据库里和 OAuth 令牌存在同一张表，客户端记为 `manual`。使用方式：`shoal login --token`，从标准输入读取令牌。
- **桌面模式**：不需要 OAuth。`/api/v1` 和 `/api/v1/mcp` 只接受来自本机回环地址的请求，免认证。

### 12.3 远程 MCP

- **接口**：`POST /api/v1/mcp`，JSON-RPC 2.0，无状态。支持 `initialize`、`tools/list`、`tools/call`、`resources/list`、`resources/read`、`ping`。`GET /api/v1/mcp` 返回 405，不提供服务器主动推送（SSE），做法与 Socriva 相同。
- **用户怎么添加**：

| 客户端 | 做法 |
| --- | --- |
| Claude Code | `claude mcp add --transport http shoal https://<服务器>/api/v1/mcp`，然后在 Claude Code 里执行 `/mcp` → 选择 shoal → Authenticate |
| Codex | `codex mcp add shoal --url https://<服务器>/api/v1/mcp`，然后执行 `codex mcp login shoal --scopes shoal:read,shoal:run,shoal:write` |
| Claude Desktop / claude.ai | 设置 → 连接器 → 添加自定义连接器 → 填写地址 → 授权 |
| 桌面版本机 | `claude mcp add --transport http shoal http://localhost:8765/api/v1/mcp`，免认证 |

- **工具**：

| 权限 | 工具 |
| --- | --- |
| `read` | `whoami`、`list_projects`、`get_project`、`get_config`、`host_info`、`list_templates`、`system_info`、`point_depth`、`preview_fabm_yaml`、`foodweb_graph`、`site_forcing`、`list_runs`、`get_run`、`run_status`、`run_log`、`run_file`、`list_output_variables`、`variable_stats`、`compare_runs`、`result_summary`、`result_timeseries`、`result_annual_cycle`、`result_profiles`、`result_hovmoller`、`result_difference`、`result_size_spectrum`、`result_foodweb`、`run_validation`、`run_spinup`、`list_jobs`、`shelf_region_boxes`、`list_shelf_studies`、`get_shelf_study`、`shelf_results`、`shelf_region_stats`、`list_trash`、`list_proposals`、`get_settings`、`primer_search`、`wait_runs`、`download_run` |
| `run` | `create_project`、`build_site`、`create_upload_link`、`create_config`、`save_experiment`（新建）、`add_designs`、`create_scan`、`create_scan2d`、`run_configs`、`run_experiment`、`cancel_runs`、`cancel_job`、`shelf_plan`、`create_shelf_study`、`start_shelf_study`、`propose_config_change` |
| `write` | `update_project`、`update_config`、`replace_config`、`delete_config`、`save_experiment`（修改）、`delete_experiment`、`update_run`、`delete_runs`、`delete_project`、`delete_shelf_study`、`restore_trash`、`empty_trash`（需 `confirm=true`）、`decide_proposal`、`update_settings`（不含密钥和服务地址）、`update_profile` |

- 新工具在 `backend/shoal/ops_web.py`，每个都调用它对应的网页接口函数（`shoal.server`），配额检查、重计算限流、回收站的行为与网页完全一致。内置 AI 助手的工具不变。
- **工具的规则**：
  - 返回给 AI 的是摘要或抽稀后的数据：序列等间隔抽稀到 `max_points`（默认 120；Hovmöller 和差值图默认 30×30），并注明已抽稀；`run_file` 和 `shelf_results` 分页。每次返回控制在大约 4k token 以内，完整数据用 `download_run`。
  - `create_upload_link` 返回一个**有效期 10 分钟、只能用一次的签名上传链接**（`POST /api/v1/ul/<签名>`，请求体是 zip），AI 用 curl 把本地 GOTM 设置上传到用户的 imports/，再把返回的 path 设为项目站点。
  - `download_run` 返回一个**有效期 10 分钟的签名下载链接**（见 §12.4），可以只取部分变量和时段。AI 用自己的工具（比如 curl）下载到用户本地。
  - `wait_runs` 有一个 `max_seconds` 参数，默认 60 秒、最长 300 秒；同时等待的请求最多 8 个，避免占满网页服务的工作线程。到时间就返回当前进度和预计剩余时间，AI 可以再次调用接着等。在这台旧 CPU 上，一次运行可能要十几分钟。
  - **没有 `write` 权限时修改配置**，会生成一个**提案**，用户在网页上批准后才生效。提案按用户持久化保存（见 §6.4）。
- **资源**：入门教程的各章暴露为 `shoal://primer/<章节>`，AI 解释物理过程时可以引用原文。
- **调用记录**：每个令牌的每次调用都写进 `api_calls` 表（时间、工具或接口、参数摘要、结果状态）。参数摘要会截断，不记录任何密钥。用户可以在授权管理里查看自己的调用记录；管理员只能看到调用次数。
- **以后再说**：`plot_variable` 工具由服务器画一张 PNG 返回，支持看图的 AI 能直接看到结果图。

### 12.4 `/api/v1` 稳定接口

- **稳定子集**包括：
  - `info`、`me`（含用量）；
  - 项目：列表、详情；
  - 配置：列表、详情、新建（基于已有配置加补丁）、修改（需要 write）、删除（需要 write）；
  - 运行：提交、列表、详情、取消、删除（需要 write）、日志末尾；
  - 参数扫描；
  - 任务；
  - 下载。
  前端用的 `/api/*` 仍然是内部接口，可以随时修改。
- **版本**：`GET /api/v1/info` 返回 `{api: 1, server_version, min_cli_version, latest_cli_version}`。命令行据此判断要不要提示升级。
- **下载**：`GET /api/v1/projects/{pid}/runs/{rid}/download?vars=…&time=…`
  - 不带参数时返回完整文件，支持 HTTP Range，可以断点续传（当前的 Starlette 1.10 已经支持 Range）。
  - 带参数时，服务器先用 xarray 把文件裁剪到 `workspace/tmp/<uid>/`，再流式返回。裁剪结果缓存 1 小时，到期删除。裁剪操作也算大文件分析，同样受 §7.2 的信号量限制。
  - **给 MCP 用的签名链接**：`/api/v1/dl/<签名>`，用 HMAC 签名，绑定用户、文件和裁剪参数，有效期 10 分钟。
- **错误格式**统一为 `{"error": "<代码>", "message": "<中文说明>"}`。

### 12.5 命令行 `shoal`

- **代码位置**：仓库里新建 `cli/` 目录，是一个独立的包 `shoal-cli`，入口为 `shoal = shoal_cli.main:main`。只依赖 `httpx`（`keyring` 可选），**不引入后端的重依赖**。
- **命令**：

| 命令 | 用途 |
| --- | --- |
| `shoal login [地址] [--scopes …] [--token] [--profile …]` | 打开浏览器完成 OAuth 授权；用 `--token` 时改为粘贴手动令牌。通过安装脚本装的 CLI 已经预设了服务器地址，可以省略 |
| `shoal logout` / `shoal whoami` / `shoal usage` | 退出（同时吊销本机的令牌）、当前身份、配额 / 并行上限 / 排队情况 |
| `shoal projects list` / `show` | |
| `shoal configs list` / `show` / `create --from-file x.json` | 新建的配置只能另存为新的；JSON 格式为 `{base, name, patch}` |
| `shoal scan <项目> --config … --param … --values … [--start]` | 参数扫描 |
| `shoal runs submit` / `status` / `wait` / `cancel` / `logs` / `download` | `download` 支持 `--vars`、`--time`、`-o`，可以断点续传 |
| `shoal self-update` / `shoal self-uninstall` | 升级和卸载 |

- **通用约定**：
  - 每条命令都支持 `--json` 输出和 `--profile`（在桌面版和服务器之间切换）；`--help` 是中文的。
  - 项目、配置、运行可以用完整 ID、唯一的 ID 前缀或准确的名称来指定。
  - 退出码：0 成功；1 出错；2 用法错误；3 有运行失败（`wait` 返回）；4 需要重新登录。
- **配置文件**：`~/.config/shoal/config.json`（Windows 上是 `%APPDATA%\shoal\config.json`），权限 600，令牌也保存在这里。（实现时改用 JSON，Python 3.9 也能读写；钥匙串第一版没有用，因为 PyInstaller 打包后 Linux 上的钥匙串后端不稳定。）环境变量 `SHOAL_URL` / `SHOAL_TOKEN` 可以临时覆盖，方便脚本和 CI。
- **一个完整的例子**：

```
$ shoal login
正在打开浏览器……
✓ 已登录：张三（zhangsan@stu.xmu.edu.cn），权限：读取、提交运行
$ shoal scan jiaozhou --config ersem_e2e --param htl.e2e.params.F1.m --values 0.001,0.002,0.004 --start
✓ 已创建实验「参数扫描：F1.m（ERSEM + 鱼类 + 底栖）」，提交 3 个运行
$ shoal runs wait jiaozhou --active
✓ 3 个运行全部完成（用时 27 分钟）
$ shoal runs download jiaozhou 20261128-101502-c3d4 --vars P1_c,Z4_c --time 2015:2017 -o ./results/
下载中（裁剪后 38 MB，原始 844 MB）…… ✓ ./results/20261128-101502-c3d4.nc
```

### 12.6 安装、升级、卸载

用户主要是学生，不能假设他们装了合适版本的 Python，所以主推"独立可执行程序 + 一行安装命令"。

- **一行安装**：安装脚本由服务器提供。

  ```bash
  curl -fsSL https://<服务器>/install.sh | sh          # macOS / Linux
  ```
  ```powershell
  irm https://<服务器>/install.ps1 | iex               # Windows
  ```

  脚本会：
  1. 识别操作系统和芯片，从**同一台服务器**的 `/downloads/cli/` 下载对应的程序包（不访问 GitHub），并校验 sha256；
  2. 解压到用户目录（`~/.local/share/shoal-cli/` 加链接 `~/.local/bin/shoal`；Windows 上是 `%LOCALAPPDATA%\Programs\shoal-cli\`），不需要管理员权限；
  3. 必要时把安装目录加进 PATH；
  4. 在配置文件里预设服务器地址，最后提示用户运行 `shoal login`。

  用 curl 或 PowerShell 下载的文件不会被打上"来自网络"的隔离标记，所以未签名的程序**不会**被 Gatekeeper 或 SmartScreen 拦截。

- **构建**：在 [build.yml](../.github/workflows/build.yml) 现有的四平台矩阵（macos-arm64、macos-x64、linux-x64、windows-x64）里加一个 CLI 构建任务，用 PyInstaller 打包成**目录形式（onedir）**。不用单文件形式（onefile），因为单文件程序每次启动都要先解压，要多花 0.5～1 秒。打包后大约 15～20 MB。Linux 版在 ubuntu-22.04 上构建，要求 glibc ≥ 2.35。
- **发布**：打 tag 时，[release.yml](../.github/workflows/release.yml) 把程序包、sha256 和 `cli-latest.json` 一起上传到 GitHub Release。部署或升级服务器时，再把这些文件同步到 `/srv/shoal/downloads/cli/<版本>/`（见 §11.7）。
- **其他安装方式**：
  - 有 Python 的用户可以用 `pipx install "git+https://github.com/lycself/Shoal#subdirectory=cli"`；
  - 桌面版安装包直接带上 `shoal` 程序，设置页里有「安装命令行工具」按钮，把它链接到 PATH 上。
- **升级**：`shoal self-update` 读取服务器上的 `/downloads/cli/latest.json`，下载后替换安装目录。CLI 太旧时提示升级，但不阻止只读操作。**检查更新失败时什么都不显示，绝不因此导致命令报错或崩溃**（吸取 AVAS 的教训）。
- **卸载**：`shoal self-uninstall` 删除安装目录和链接；删除 `~/.config/shoal/` 之前会先问一句。

### 12.7 应用内的使用说明

在应用里加一页"命令行与 AI 工具"，延续初学者友好的风格，内容包括：

- 根据用户的操作系统，只显示对应的那一行安装命令，带复制按钮；
- 登录方法和几个常用例子；
- 每种 AI 客户端添加 MCP 的写法；
- 指向"授权管理"的链接。

---

## 13. 数据迁移

- **桌面用户**：什么都不用做，目录结构不变。
- **现有数据迁到服务器**：使用 `python -m shoal.admin import-workspace --from <旧workspace> --user <username>`：
  - 把 `projects/`、`trash/`、`settings.json` 移到 `users/<uid>/` 下；
  - 把 `cache/` 合并进共享缓存；
  - 迁移后对运行目录做一次检查。依赖 §4.5 改成相对路径之后，旧运行要能重新运行。

---

## 14. 实施阶段与验收

每个阶段单独提交。每个阶段完成后，桌面模式都必须保持可用，`backend/tests` 全部通过。

| 阶段 | 内容 | 验收 |
| --- | --- | --- |
| **P1 基础重构** | `SHOAL_MODE`；`context.py`、`user_root()`、`as_user()`；服务器设置与个人设置分开；运行目录改用相对路径；ID 和文件名统一校验 | 桌面模式行为不变；服务器模式下没有用户时，相关调用全部报错（有测试覆盖）；路径穿越测试不通过 |
| **P2 账号** | SQLite 和表结构迁移；注册、登录、找回密码、修改邮箱和密码；服务器端会话；限流；审计；邮件（smtp 和 log 两种模式）；命令行建管理员；前端登录页 | 在 log 模式下跑通 注册→登录→退出→找回密码 的完整流程；非 xmu 邮箱被拒绝；验证码输错 5 次作废；60 秒冷却生效；停用后立即掉线 |
| **P3 隔离** | 按用户分目录；按接口分类加校验；事件按用户过滤；AI 助手按用户隔离；zip 导入；覆盖项校验；禁止从环境变量读 AI 密钥；工具注册表 `ops.py`；提案改为写数据库 | 用户 A 拿 B 的 ID 访问每一个隔离接口都得到 404；WebSocket 收不到别人的事件；AI 助手看不到别人的项目；内置助手改用注册表后行为不变 |
| **P4 调度器** | 纯函数分配算法；手动和动态两种模式；3D 水柱进入调度器；`nice`；任务持久化；排队位置和预计等待时间；大文件分析的信号量 | 分配算法单元测试（权重、固定份额、上限、需求不足等情况）；同时只有一个用户时能用满 S；第二个用户加入后，下一个空出的槽位给他；重启后排队任务恢复 |
| **P5 存储** | 配额、用量扫描、运行前预估、磁盘剩余下限、回收站自动清理；缓存原子写入、加锁和上限 | 超出配额时提交被拒绝；预估误差在 ±20% 以内；两个用户同时请求同一块 ERA5 数据时只下载一次 |
| **P6 管理后台与部署** | 管理员三页；`shoal.admin` 命令行；`bench_parallel.py`；部署文档、systemd 和 Caddy 配置示例 | 在目标服务器上部署成功；smoke test 和吞吐量测试都跑通；按测试结果确定默认的 S |
| **P7 命令行与 MCP** | 移植 Socriva 的 OAuth（元数据、动态注册、PKCE、刷新令牌轮换、确认页、授权管理、手动令牌）；`/api/v1` 稳定接口和裁剪下载、签名链接；远程 MCP `/api/v1/mcp`；`cli/` 命令行；把 PyInstaller 构建加进四平台矩阵；`install.sh` / `install.ps1`；`self-update`；`sync_cli_downloads.py`；使用说明页 | Claude Code 和 Codex 都能完成"添加 → 浏览器授权 → 调用 `whoami`"；只有 read 权限的令牌调用 run 类工具被拒绝；吊销授权后令牌立即失效；旧的刷新令牌被重复使用时整个授权被吊销；用户 A 的令牌访问 B 的资源得到 404；四个平台的程序包都能通过一行命令安装并完成 `shoal login`；`self-update` 在断网时不报错 |

---

## 15. 风险与未决问题

| 项 | 说明 / 应对 |
| --- | --- |
| SMTP | 校园网可能封锁 465/587 端口，需要事先测试；还要准备一个发信邮箱和它的授权码。如果实在不能发信，注册功能就无法使用 |
| HTTPS 证书 | 有没有校内域名，决定了是正式证书还是 `tls internal` |
| CPU 太老 | 运行慢、排队时间长。可以引导用户减少输出、缩短预热期；也可以以后考虑换机器 |
| 重启丢失进行中的运行 | GOTM 只能整次重跑，所以尽量在空闲时段升级；管理员页面上提示"当前有 N 个运行，重启会中断它们" |
| PBKDF2 在旧 CPU 上的耗时 | 迭代次数实测后再定，目标约 0.3 秒，配合登录限流 |
| 管理员有 root 权限 | 应用层面的隔离挡不住服务器 root 直接读盘。需要在使用说明里写明这一点 |
| 覆盖项是否能写入文件路径 | 上线前审查 FABM、GOTM 的 yaml 字段（§6.6） |
| 大文件分析占用内存 | 用信号量限制并发；如果仍然不够，改用 xarray 的分块惰性读取 |
| MCP 客户端兼容性 | 各个客户端对 OAuth 的实现细节可能不同。验收时要分别用 Claude Code、Codex、Claude Desktop 的当前版本实测，并记下验证过的版本号（Socriva 也是这么做的） |
| 校园网外访问 | 如果服务器只在校园网内能访问，那么不在校内时，命令行和 MCP 都连不上，需要先连上学校的 VPN |
| 未签名的命令行程序 | 用浏览器手动下载会被 Gatekeeper 或 SmartScreen 拦截，所以使用说明里只给一行安装命令；确实需要手动下载时，说明怎样解除拦截 |
| 旧版 Linux | 程序包要求 glibc ≥ 2.35，更老的系统改用 pipx 安装 |
