"""Server operator's command line (multi-user design §9.4).

    python -m shoal.admin create-admin --username ops --email ops@xmu.edu.cn [--name 管理员]
    python -m shoal.admin reset-password <username>
    python -m shoal.admin disable <username> | enable <username>
    python -m shoal.admin list-users
    python -m shoal.admin set-quota <username> <GB>
    python -m shoal.admin import-workspace --from <desktop workspace> --user <username>

Run it on the server with the same environment as the service (SHOAL_WORKSPACE, SHOAL_MODE=server), e.g.
``sudo -u shoal env $(cat /srv/shoal/shoal.env | xargs) .venv/bin/python -m shoal.admin list-users``.
"""
from __future__ import annotations

import argparse
import getpass
import os
import shutil
import sys
from pathlib import Path


def _user(username: str) -> dict:
    from ..auth import accounts

    u = accounts.find_user(username)
    if not u:
        sys.exit(f"找不到用户：{username}")
    return u


def _password(prompt: str = "新密码") -> str:
    p1 = getpass.getpass(f"{prompt}：")
    p2 = getpass.getpass(f"再输入一次{prompt}：")
    if p1 != p2:
        sys.exit("两次输入的密码不一致")
    return p1


def cmd_create_admin(a) -> None:
    from ..auth import accounts

    u = accounts.create_user(a.username, a.email, a.name or a.username, a.password or _password("管理员密码"),
                             role="admin", check_domain=False)
    accounts.admin_action(None, "create_admin_cli", u["id"])
    print(f"已创建管理员 {u['username']}（{u['email']}）")


def cmd_create_user(a) -> None:
    from ..auth import accounts

    u = accounts.create_user(a.username, a.email, a.name or a.username, a.password or _password(),
                             check_domain=not a.any_domain)
    accounts.admin_action(None, "create_user_cli", u["id"])
    print(f"已创建用户 {u['username']}（{u['email']}）")


def cmd_reset_password(a) -> None:
    from ..auth import accounts

    u = _user(a.username)
    accounts.set_password_cli(u["id"], a.password or _password())
    print(f"已重置 {u['username']} 的密码；该用户的所有登录和命令行 / AI 工具授权都已失效")


def cmd_status(a, status: str) -> None:
    from ..auth import accounts

    u = _user(a.username)
    accounts.set_status(u["id"], status, None)
    print(f"{u['username']} 已{'停用' if status == 'disabled' else '启用'}")


def cmd_list(a) -> None:
    from .. import db

    rows = db.rows("SELECT u.*, g.bytes FROM users u LEFT JOIN usage g ON g.user_id = u.id ORDER BY u.created_at")
    print(f"{'用户名':<16}{'邮箱':<30}{'角色':<7}{'状态':<10}{'磁盘':>9}  {'配额':>6}  最后登录")
    for r in rows:
        gb = (r["bytes"] or 0) / 2**30
        quota = f"{r['quota_gb']:g}" if r["quota_gb"] is not None else "默认"
        print(f"{r['username']:<16}{r['email']:<30}{r['role']:<7}{r['status']:<10}{gb:>7.1f}GB  {quota:>6}  {r['last_login_at'] or '—'}")


def cmd_set_quota(a) -> None:
    from ..auth import accounts

    u = _user(a.username)
    accounts.set_allocation(u["id"], {"quota_gb": a.gb}, None)
    print(f"{u['username']} 的配额已设为 {a.gb:g} GB")


def cmd_import(a) -> None:
    """Move a desktop workspace's projects, trash and settings into a server user's root; merge its cache."""
    from ..config import cache_dir
    from ..context import as_user, user_root
    from ..auth import accounts

    src = Path(a.src).expanduser().resolve()
    if not (src / "projects").is_dir():
        sys.exit(f"{src} 下没有 projects/ 目录，不像一个 Shoal 工作区")
    u = _user(a.user)
    with as_user(accounts.context_user(u)):
        root = user_root()
    moved = 0
    for name in ("projects", "trash"):
        s = src / name
        if not s.is_dir():
            continue
        (root / name).mkdir(parents=True, exist_ok=True)
        for item in sorted(s.iterdir()):
            dst = root / name / item.name
            if dst.exists():
                print(f"跳过（已存在）：{name}/{item.name}")
                continue
            (shutil.copytree if a.copy else shutil.move)(str(item), str(dst))
            moved += 1
    if (src / "settings.json").exists() and not (root / "settings.json").exists():
        shutil.copy2(src / "settings.json", root / "settings.json")
    if (src / "cache").is_dir():
        shared = cache_dir()
        for f in (src / "cache").rglob("*"):
            if f.is_file():
                dst = shared / f.relative_to(src / "cache")
                if not dst.exists():
                    dst.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(f, dst)
    accounts.admin_action(None, "import_workspace", u["id"], {"from": str(src), "items": moved})
    print(f"已{'复制' if a.copy else '移动'} {moved} 项到 {root}")
    print("提示：旧版本建立的运行目录里 gotm.yaml 可能写着绝对路径；结果仍可查看，重新运行会自动生成新的相对路径。")


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(prog="python -m shoal.admin", description="Shoal 服务器管理命令")
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("create-admin", help="创建管理员")
    p.add_argument("--username", required=True)
    p.add_argument("--email", required=True)
    p.add_argument("--name", default="")
    p.add_argument("--password", default="", help=argparse.SUPPRESS)  # tests; operators type it interactively
    p = sub.add_parser("create-user", help="直接创建普通用户（不经邮箱验证）")
    p.add_argument("--username", required=True)
    p.add_argument("--email", required=True)
    p.add_argument("--name", default="")
    p.add_argument("--any-domain", action="store_true", help="不检查邮箱域名")
    p.add_argument("--password", default="", help=argparse.SUPPRESS)
    p = sub.add_parser("reset-password", help="重置任意账号的密码（含管理员）")
    p.add_argument("username")
    p.add_argument("--password", default="", help=argparse.SUPPRESS)
    sub.add_parser("disable", help="停用账号").add_argument("username")
    sub.add_parser("enable", help="启用账号").add_argument("username")
    sub.add_parser("list-users", help="列出所有用户和用量")
    p = sub.add_parser("set-quota", help="修改配额（GB）")
    p.add_argument("username")
    p.add_argument("gb", type=float)
    p = sub.add_parser("import-workspace", help="把桌面版工作区导入给某个用户")
    p.add_argument("--from", dest="src", required=True)
    p.add_argument("--user", required=True)
    p.add_argument("--copy", action="store_true", help="复制而不是移动")
    a = ap.parse_args(argv)
    if os.environ.get("SHOAL_MODE", "").lower() != "server":
        os.environ["SHOAL_MODE"] = "server"
        print("（未设置 SHOAL_MODE，按服务器模式执行）")
    try:
        {"create-admin": cmd_create_admin, "create-user": cmd_create_user, "reset-password": cmd_reset_password,
         "disable": lambda a: cmd_status(a, "disabled"), "enable": lambda a: cmd_status(a, "active"),
         "list-users": cmd_list, "set-quota": cmd_set_quota, "import-workspace": cmd_import}[a.cmd](a)
    except (ValueError, KeyError) as e:
        sys.exit(f"错误：{str(e).strip(chr(39))}")


if __name__ == "__main__":
    main()
