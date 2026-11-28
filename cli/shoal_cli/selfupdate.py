"""shoal self-update / self-uninstall for the standalone build (install.sh / install.ps1).

Never let a failed update break the command line: every failure becomes a message (the AVAS lesson).
"""
from __future__ import annotations

import hashlib
import io
import os
import platform
import shutil
import sys
import tarfile
import tempfile
from pathlib import Path

import httpx

from . import __version__, config


def platform_key() -> str:
    m = platform.machine().lower()
    arch = "arm64" if m in ("arm64", "aarch64") else "x64"
    if sys.platform == "darwin":
        return f"macos-{arch}"
    if sys.platform == "win32":
        return "windows-x64"
    return f"linux-{arch}"


def install_dir() -> Path | None:
    """Folder of a standalone (PyInstaller) install, None when running from pip / pipx / source."""
    if not getattr(sys, "frozen", False):
        return None
    return Path(sys.executable).resolve().parent


def _ver(s: str) -> tuple:
    return tuple(int(x) for x in str(s).split(".")[:3] if x.isdigit())


def self_update(a) -> int:
    d = install_dir()
    if d is None:
        print("当前不是独立安装版（可能是 pipx 或源码）。pipx 安装的请运行：pipx upgrade shoal-cli，"
              "或重新运行 pipx install \"git+https://github.com/lycself/Shoal#subdirectory=cli\" --force")
        return 0
    _, prof = config.profile(a.profile)
    server = (a.server or prof.get("server") or "").rstrip("/")
    if not server:
        print("不知道从哪台服务器升级：先运行 shoal login <服务器地址>")
        return 1
    try:
        latest = httpx.get(server + "/downloads/cli/latest.json", timeout=20).json()
        ver = latest["version"]
        if _ver(ver) <= _ver(__version__):
            print(f"已经是最新版本（{__version__}）")
            return 0
        if sys.platform == "win32":
            print(f"有新版本 {ver}。Windows 上请在 PowerShell 里重新运行安装命令：irm {server}/install.ps1 | iex")
            return 0
        f = latest["files"][platform_key()]
        print(f"下载 {ver} …")
        data = httpx.get(f"{server}/downloads/cli/{ver}/{f['name']}", timeout=300, follow_redirects=True).content
        if hashlib.sha256(data).hexdigest() != f["sha256"]:
            print("校验失败：下载的文件不完整，没有做任何修改，请稍后重试")
            return 1
        tmp = Path(tempfile.mkdtemp(prefix="shoal-update-"))
        with tarfile.open(fileobj=io.BytesIO(data), mode="r:gz") as t:
            t.extractall(tmp, filter="data") if hasattr(tarfile, "data_filter") else t.extractall(tmp)  # noqa: S202
        inner = next(p for p in tmp.iterdir() if p.is_dir())
        new = d.with_name(d.name + ".new")
        old = d.with_name(d.name + ".old")
        shutil.rmtree(new, ignore_errors=True)
        shutil.move(str(inner), str(new))
        shutil.rmtree(old, ignore_errors=True)
        os.replace(d, old)
        try:
            os.replace(new, d)
        except OSError:
            os.replace(old, d)  # put the working version back
            raise
        shutil.rmtree(old, ignore_errors=True)
        shutil.rmtree(tmp, ignore_errors=True)
        print(f"✓ 已升级到 {ver}")
        return 0
    except Exception as e:  # noqa: BLE001
        print(f"这次没能升级（{e}），当前版本 {__version__} 不受影响，可以继续使用")
        return 1


def self_uninstall(a) -> int:
    d = install_dir()
    if d is None:
        print("当前不是独立安装版。pipx 安装的请运行：pipx uninstall shoal-cli")
        return 0
    link = Path.home() / ".local" / "bin" / "shoal"
    try:
        if link.is_symlink():
            link.unlink()
    except OSError:
        pass
    ans = input(f"同时删除本机的登录信息和配置（{config.config_dir()}）吗？[y/N] ").strip().lower() if sys.stdin.isatty() else "n"
    if ans == "y":
        shutil.rmtree(config.config_dir(), ignore_errors=True)
    if sys.platform == "win32":
        print(f"请手动删除 {d}，并从用户 PATH 里去掉它")
        return 0
    shutil.rmtree(d, ignore_errors=True)
    print("✓ 已卸载 shoal 命令行")
    return 0

