"""Put a release's CLI packages where the server serves them (multi-user design §11.7).

    .venv/bin/python scripts/sync_cli_downloads.py --version 1.1.0              # from GitHub Releases
    .venv/bin/python scripts/sync_cli_downloads.py --version 1.1.0 --local DIR  # files already downloaded

Layout under <downloads>/cli (SHOAL_DOWNLOADS, default <workspace>/../downloads):
    <version>/shoal-cli-<version>-<platform>.tar.gz|.zip (+ .sha256)   for shoal self-update
    latest/shoal-cli-<platform>.tar.gz|.zip (+ .sha256)                 for install.sh / install.ps1
    latest.json   {"version", "files": {platform: {"name", "sha256"}}}
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import sys
import urllib.request
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
GITHUB = "https://github.com/lycself/Shoal/releases/download"
PLATFORMS = ("macos-arm64", "macos-x64", "linux-x64", "windows-x64")


def downloads_dir() -> Path:
    if os.environ.get("SHOAL_DOWNLOADS"):
        return Path(os.environ["SHOAL_DOWNLOADS"]).expanduser()
    ws = Path(os.environ.get("SHOAL_WORKSPACE", REPO / "workspace")).expanduser()
    return ws.parent / "downloads"


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--version", required=True)
    ap.add_argument("--tag", default="", help="release tag (default v<version>)")
    ap.add_argument("--local", default="", help="folder with the shoal-cli-* files instead of downloading them")
    a = ap.parse_args()
    ver = a.version
    tag = a.tag or f"v{ver}"
    root = downloads_dir() / "cli"
    vdir, ldir = root / ver, root / "latest"
    vdir.mkdir(parents=True, exist_ok=True)
    files = {}
    for plat in PLATFORMS:
        name = f"shoal-cli-{ver}-{plat}.{'zip' if plat.startswith('windows') else 'tar.gz'}"
        dst = vdir / name
        if a.local:
            src = Path(a.local) / name
            if not src.exists():
                print(f"跳过 {name}（{a.local} 里没有）")
                continue
            shutil.copy2(src, dst)
        else:
            url = f"{GITHUB}/{tag}/{name}"
            try:
                print(f"下载 {url}")
                urllib.request.urlretrieve(url, dst)
            except Exception as e:  # noqa: BLE001
                print(f"跳过 {name}（{e}）")
                continue
        digest = hashlib.sha256(dst.read_bytes()).hexdigest()
        (vdir / (name + ".sha256")).write_text(f"{digest}  {name}\n")
        files[plat] = {"name": name, "sha256": digest}
    if not files:
        sys.exit("一个程序包也没有拿到")
    shutil.rmtree(ldir, ignore_errors=True)
    ldir.mkdir(parents=True)
    for plat, f in files.items():
        short = re.sub(rf"-{re.escape(ver)}-", "-", f["name"])
        shutil.copy2(vdir / f["name"], ldir / short)
        (ldir / (short + ".sha256")).write_text(f"{f['sha256']}  {short}\n")
    (root / "latest.json").write_text(json.dumps({"version": ver, "files": files}, indent=2))
    print(f"✓ {len(files)} 个平台的命令行 {ver} 已放到 {root}")


if __name__ == "__main__":
    main()
