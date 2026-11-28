---
id: 00-cli
title: 命令行与 AI 工具
order: 1.5
summary: 在自己电脑上用 shoal 命令行批量提交、等待和下载运行；让 Claude Code、Codex 等 AI 工具通过 MCP 操作你的计算账号。
---

# 命令行与 AI 工具

网页适合看图和调配置；要一次提交几十组参数、写脚本等结果、把结果拉回自己电脑分析时，命令行更顺手。另外，你也可以让本地的 AI 工具（Claude Code、Codex、Claude Desktop 等）直接操作你的 Shoal 账号：查项目、提交运行、比较结果。

两种方式都只是网页之外的另一种入口：计算仍然在服务器上排队，配额和并行份额与网页完全一样。

## 安装 shoal 命令行

不需要事先装 Python。在终端里粘贴一行（把地址换成你们课题组的 Shoal 服务器）：

```bash
# macOS / Linux
curl -fsSL https://你的服务器/install.sh | sh
```

```powershell
# Windows（PowerShell）
irm https://你的服务器/install.ps1 | iex
```

安装脚本从服务器本身下载程序，所以在校园网里也能装；装好后重新打开终端，运行 `shoal --version` 检查。

已经有 Python 3.9 以上的话，也可以用 pipx：`pipx install "git+https://github.com/lycself/Shoal#subdirectory=cli"`。

## 登录

```bash
shoal login
```

浏览器会打开 Shoal 的授权页：确认是你自己发起的，勾选权限，点“授权”。回到终端就登录好了。权限分三级：

- **读取**：看项目、配置、运行状态和结果，下载结果文件；
- **提交运行**：提交和取消运行、另存新配置、参数扫描；
- **修改删除**：直接改已有配置、删除运行和项目（删除都进回收站）。默认不申请，需要时用 `shoal login --scopes read,run,write`。

没有浏览器的环境（比如在另一台服务器上跑脚本）：在网页“账号 → 命令行与 AI 工具”里生成一个手动令牌，然后运行 `shoal login --token` 粘贴进去。

## 常用命令

```bash
shoal usage                                  # 并行份额、排队情况、磁盘配额
shoal projects list
shoal configs list 胶州湾                    # 项目可以写 ID 开头或名称
shoal runs submit 胶州湾 --config ersem_ltl --config ersem_e2e
shoal runs status 胶州湾                      # 进度、排队位置、预计等待
shoal runs wait 胶州湾                        # 一直等到全部结束；有失败时退出码为 3
shoal runs logs 胶州湾 <运行ID>               # 出错时看 gotm.log 末尾
shoal runs download 胶州湾 <运行ID> -o ./results --vars P1_c,Z4_c --time 2015:2017
```

最后一条只下载两个变量和三年，服务器先裁剪再传，比完整的结果文件小得多；网络断了再执行一次会接着下载。

参数扫描（每个取值自动生成一个配置）：

```bash
shoal scan 胶州湾 --config ersem_e2e --param htl.e2e.params.F1.m --values 0.001,0.002,0.004 --start
```

每条命令加 `--json` 输出机器可读的结果，方便写脚本：

```bash
ids=$(shoal scan 胶州湾 --config ersem_e2e --param ltl.zoo_mortality_factor \
        --values 0.8,1.0,1.2 --start --json | jq -r '.runs[].run_id')
shoal runs wait 胶州湾 $ids && for id in $ids; do shoal runs download 胶州湾 "$id" --vars P1_c -o results/; done
```

## 让 AI 工具操作你的账号（MCP）

MCP 是 AI 工具连接外部服务的通用方式。Shoal 服务器提供一个 MCP 地址：`https://你的服务器/api/v1/mcp`。

- **Claude Code**：运行 `claude mcp add --transport http shoal https://你的服务器/api/v1/mcp`，然后在 Claude Code 里输入 `/mcp`，选 shoal → Authenticate，在浏览器里授权。
- **Codex**：运行 `codex mcp add shoal --url https://你的服务器/api/v1/mcp`，再运行 `codex mcp login shoal --scopes shoal:read,shoal:run`。
- **Claude Desktop / claude.ai**：设置 → 连接器 → 添加自定义连接器，填上面的地址，按提示授权。

运行 `shoal mcp` 会打印带上你们服务器地址的这几条命令。连上之后可以直接说“列出我的项目”“用胶州湾项目把鱼 1 的死亡率扫 0.001、0.002、0.004 三个值并等结果”“比较这几次运行的浮游动物”。

几点要知道的：

- AI 拿不到“修改删除”权限时，想改配置会生成一个**提案**，你在网页 AI 助手面板里批准后才生效；
- AI 删除的东西都进回收站，可以恢复；
- 服务器给每个授权设了每小时最多提交多少个运行，防止 AI 或脚本失控；
- 需要原始数据时，AI 会生成一个 10 分钟内有效的下载链接，用 curl 下载到你的电脑。

## 管理授权

网页“账号 → 命令行与 AI 工具”列出所有授权过的命令行和 AI 工具，能看到权限、最后使用时间和最近的调用记录，可以随时吊销。命令行里 `shoal logout` 会吊销本机的令牌。

## 本机桌面版

桌面版同样可以用：`shoal login http://localhost:8765 --profile local`（不需要授权），之后命令里加 `--profile local`。AI 工具连本机：`claude mcp add --transport http shoal http://localhost:8765/api/v1/mcp`。

## 常见问题

- **连不上服务器**：确认地址正确；在校外时多半需要先连学校 VPN。
- **提示“登录已失效”**：重新运行 `shoal login`；管理员重置密码或停用账号后，所有授权都会失效。
- **提示配额已用完**：网页“设置 → 回收站”清空不需要的东西，或减少输出变量、加大输出间隔后再提交。
- **升级**：`shoal self-update`；检查更新失败不会影响正常使用。
