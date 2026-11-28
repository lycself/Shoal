"""Uploaded GOTM set-ups (server mode): a zip goes to the user's imports/ folder, never a server path.

On a shared server "import the GOTM directory at <path>" would let anyone copy files out of another user's
root, so server mode accepts only an uploaded zip, extracted safely (no absolute paths, no '..', no symlinks,
limited size and file count) into ``<user root>/imports/<id>/``.
"""
from __future__ import annotations

import shutil
import stat
import uuid
import zipfile
from pathlib import Path, PurePosixPath

from .config import imports_dir
from .context import inside

MAX_UPLOAD = 200 * 2**20        # compressed
MAX_EXTRACTED = 1024 * 2**20    # uncompressed (zip bombs)
MAX_FILES = 2000


async def receive_zip(request, filename: str = "") -> dict:
    from starlette.concurrency import run_in_threadpool

    from . import storage

    d = imports_dir()
    iid = uuid.uuid4().hex[:10]
    zpath = d / f"{iid}.zip"
    total = 0
    try:
        with open(zpath, "wb") as f:
            async for chunk in request.stream():
                total += len(chunk)
                if total > MAX_UPLOAD:
                    raise ValueError(f"文件超过 {MAX_UPLOAD // 2**20} MB")
                f.write(chunk)
        if total == 0:
            raise ValueError("没有收到文件")
        # unpacking up to 1 GB must not block the event loop (every other request would wait)
        result = await run_in_threadpool(extract, zpath, d / iid, filename)
        size = await run_in_threadpool(storage.dir_size, d / iid)
        try:
            storage.check_room(size, "这个压缩包解压后")
        except RuntimeError:
            shutil.rmtree(d / iid, ignore_errors=True)
            raise
        return result
    finally:
        zpath.unlink(missing_ok=True)


def extract(zpath: Path, dest: Path, filename: str = "") -> dict:
    try:
        zf = zipfile.ZipFile(zpath)
    except zipfile.BadZipFile:
        raise ValueError("不是有效的 zip 文件") from None
    with zf:
        infos = zf.infolist()
        if len(infos) > MAX_FILES:
            raise ValueError(f"压缩包里的文件超过 {MAX_FILES} 个")
        if sum(i.file_size for i in infos) > MAX_EXTRACTED:
            raise ValueError("解压后超过 1 GB")
        dest.mkdir(parents=True, exist_ok=True)
        try:
            for info in infos:
                name = info.filename.replace("\\", "/")
                parts = PurePosixPath(name).parts
                if not name or name.startswith("/") or ".." in parts or (parts and ":" in parts[0]):
                    raise ValueError(f"压缩包里有不安全的路径：{info.filename}")
                if stat.S_ISLNK(info.external_attr >> 16):
                    raise ValueError(f"压缩包里不能有符号链接：{info.filename}")
                if name.startswith("__MACOSX/") or PurePosixPath(name).name.startswith("._"):
                    continue
                target = inside(dest / name, dest)
                if info.is_dir():
                    target.mkdir(parents=True, exist_ok=True)
                    continue
                target.parent.mkdir(parents=True, exist_ok=True)
                with zf.open(info) as src, open(target, "wb") as out:
                    shutil.copyfileobj(src, out)
        except Exception:
            shutil.rmtree(dest, ignore_errors=True)
            raise
    found = sorted(dest.rglob("gotm.yaml"), key=lambda p: len(p.parts))
    if not found:
        shutil.rmtree(dest, ignore_errors=True)
        raise ValueError("压缩包里没有 gotm.yaml")
    setup = found[0].parent
    rel = setup.relative_to(imports_dir()).as_posix()
    name = setup.name if setup != dest else (Path(filename).stem or dest.name)
    return {"id": dest.name, "path": rel, "name": name}


def resolve(path: str) -> Path:
    """An imported set-up's folder from the path stored in the site spec (relative to the user's imports/)."""
    root = imports_dir()
    p = inside(root / path, root)
    if not (p / "gotm.yaml").exists():
        raise ValueError("导入的 GOTM 设置不存在或缺少 gotm.yaml，请重新上传")
    return p
