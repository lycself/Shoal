# shoal-cli

Shoal 的命令行：在自己的电脑上提交、查看、等待和下载 Shoal 服务器（或本机桌面版）上的模型运行。

推荐用服务器提供的一行命令安装（不需要 Python），见 Shoal 网页里的“入门教程 → 命令行与 AI 工具”。有 Python 3.9+ 的话也可以：

```bash
pipx install "git+https://github.com/lycself/Shoal#subdirectory=cli"
shoal login https://你的服务器
shoal projects list
```

设计说明见仓库的 `docs/multi-user-design.md` §12。
