"""Build the standalone shoal CLI with PyInstaller (multi-user design §12.6).

    node scripts/venv.mjs cli/build_cli.py [--platform macos-arm64|macos-x64|linux-x64|windows-x64]

Produces dist/release/shoal-cli-<version>-<platform>.tar.gz (zip on Windows) plus a .sha256 file. The archive
holds one folder, ``shoal-cli/``, with the ``shoal`` executable and its libraries (onedir: no unpacking on every
start, unlike onefile). install.sh / install.ps1 and ``shoal self-update`` unpack it.
"""
from __future__ import annotations

import argparse
import hashlib
import shutil
import subprocess
import sys
import tarfile
import zipfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parent
sys.path.insert(0, str(HERE))

from shoal_cli import __version__  # noqa: E402
from shoal_cli.selfupdate import platform_key  # noqa: E402


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--platform", default=platform_key())
    a = ap.parse_args()
    work = REPO / "build" / "cli"
    dist = REPO / "dist" / "cli"
    release = REPO / "dist" / "release"
    shutil.rmtree(work, ignore_errors=True)
    shutil.rmtree(dist, ignore_errors=True)
    release.mkdir(parents=True, exist_ok=True)
    subprocess.run([sys.executable, "-m", "PyInstaller", "--noconfirm", "--clean", "--onedir", "--console",
                    "--name", "shoal", "--distpath", str(dist), "--workpath", str(work), "--specpath", str(work),
                    "--paths", str(HERE), "--collect-submodules", "shoal_cli",
                    "--exclude-module", "tkinter", "--exclude-module", "numpy",
                    str(HERE / "shoal_cli" / "__main__.py")], check=True)
    folder = dist / "shoal-cli"
    (dist / "shoal").rename(folder)
    exe = folder / ("shoal.exe" if sys.platform == "win32" else "shoal")
    out = subprocess.run([str(exe), "--version"], capture_output=True, text=True, check=True)
    print("built:", out.stdout.strip())
    if a.platform.startswith("windows"):
        archive = release / f"shoal-cli-{__version__}-{a.platform}.zip"
        with zipfile.ZipFile(archive, "w", zipfile.ZIP_DEFLATED) as z:
            for f in folder.rglob("*"):
                z.write(f, f.relative_to(dist))
    else:
        archive = release / f"shoal-cli-{__version__}-{a.platform}.tar.gz"
        with tarfile.open(archive, "w:gz") as t:
            t.add(folder, arcname="shoal-cli")
    digest = hashlib.sha256(archive.read_bytes()).hexdigest()
    (archive.parent / (archive.name + ".sha256")).write_text(f"{digest}  {archive.name}\n")
    print(f"{archive}  {archive.stat().st_size / 2**20:.1f} MB  sha256 {digest[:16]}…")


if __name__ == "__main__":
    main()
