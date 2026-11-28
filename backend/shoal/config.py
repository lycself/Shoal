"""Paths and runtime settings for Shoal.

Everything location-dependent goes through this module so the backend can be
moved (another workspace, another kernel build) with environment variables:

    SHOAL_WORKSPACE   folder holding projects, data cache and settings (default <repo>/workspace)
    SHOAL_KERNEL      kernel install prefix containing bin/gotm and kernel.json (default <repo>/kernel/install)
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

# Packaged app (PyInstaller): the bundle mirrors the repository layout for the files the backend reads
# (frontend/dist, frontend/src/primer/content, kernel/install, kernel/src/gotm-cases/nns_annual), so REPO
# simply points at the bundle. User data cannot live inside it (read-only, replaced by updates).
FROZEN = bool(getattr(sys, "frozen", False))
REPO = Path(getattr(sys, "_MEIPASS", "")) if FROZEN else Path(__file__).resolve().parents[2]
KERNEL_DIR = REPO / "kernel"
KERNEL_SRC = KERNEL_DIR / "src"


def user_data_dir() -> Path:
    """Per-user folder of the packaged app: workspace, logs, downloaded updates."""
    if os.environ.get("SHOAL_USER_DATA"):
        return Path(os.environ["SHOAL_USER_DATA"]).expanduser()
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support" / "Shoal"
    if os.name == "nt":
        return Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local") / "Shoal"
    return Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local" / "share") / "shoal"


def workspace() -> Path:
    default = user_data_dir() / "workspace" if FROZEN else REPO / "workspace"
    p = Path(os.environ.get("SHOAL_WORKSPACE", default)).expanduser()
    p.mkdir(parents=True, exist_ok=True)
    return p


def python_module_command(module: str) -> list[str]:
    """Command that runs `python -m <module>`; a packaged app has no interpreter, so its launcher does it."""
    if FROZEN:
        return [sys.executable, "--shoal-module", module]
    return [sys.executable, "-m", module]


def _user_subdir(name: str) -> Path:
    from .context import user_root

    p = user_root() / name
    p.mkdir(parents=True, exist_ok=True)
    return p


def projects_dir() -> Path:
    """The current user's projects (desktop: <workspace>/projects; server: <workspace>/users/<uid>/projects)."""
    return _user_subdir("projects")


def trash_dir() -> Path:
    return _user_subdir("trash")


def imports_dir() -> Path:
    return _user_subdir("imports")


def user_tmp_dir() -> Path:
    """Scratch space of the current user (subset downloads); outside the user root so it never counts as usage."""
    from .context import current_user

    p = workspace() / "tmp" / current_user().id
    p.mkdir(parents=True, exist_ok=True)
    return p


def cache_dir() -> Path:
    """Downloaded public data (ERA5, WOA, ETOPO): shared by all users."""
    p = workspace() / "cache"
    p.mkdir(parents=True, exist_ok=True)
    return p


def db_path() -> Path:
    return workspace() / "shoal.db"


def kernel_prefix() -> Path:
    return Path(os.environ.get("SHOAL_KERNEL", KERNEL_DIR / "install")).expanduser()


def gotm_executable() -> Path | None:
    exe = kernel_prefix() / "bin" / ("gotm.exe" if os.name == "nt" else "gotm")
    if exe.exists():
        return exe
    found = shutil.which("gotm")
    return Path(found) if found else None


def _read_kernel_json() -> dict:
    info_file = kernel_prefix() / "kernel.json"
    if info_file.exists():
        try:
            return json.loads(info_file.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            pass
    return {}


def runtime_dll_dirs() -> list[str]:
    """Windows: folders holding the MinGW runtime DLLs (libgfortran, NetCDF) that gotm.exe and pyfabm load.

    kernel/build.py records the gfortran folder it compiled with; SHOAL_DLL_DIRS (os.pathsep-separated) adds more.
    """
    if os.name != "nt":
        return []
    dirs = [str(REPO)] if FROZEN else []  # the packaged app keeps the MinGW DLLs next to its own
    dirs += list(_read_kernel_json().get("runtime_dll_dirs") or [])
    dirs += [d for d in os.environ.get("SHOAL_DLL_DIRS", "").split(os.pathsep) if d]
    return [d for d in dict.fromkeys(dirs) if Path(d).is_dir()]


def kernel_env() -> dict:
    """Environment for running gotm: on Windows its runtime DLL folders go in front of PATH."""
    env = dict(os.environ)
    dirs = runtime_dll_dirs()
    if dirs:
        env["PATH"] = os.pathsep.join(dirs + [env.get("PATH", "")])
    if FROZEN and sys.platform.startswith("linux"):
        # gotm also carries an RPATH to the bundled libraries (packaging/build_app.py); this is the fallback
        env["LD_LIBRARY_PATH"] = os.pathsep.join([str(REPO), env.get("LD_LIBRARY_PATH", "")]).rstrip(os.pathsep)
    return env


def gotm_popen_kwargs() -> dict:
    """Start gotm in its own process group, so cancelling it never signals the backend itself.

    On a shared server GOTM also runs at lower priority (nice 10), so the web interface stays responsive
    while every slot is busy.
    """
    if os.name == "nt":
        return {"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP, "env": kernel_env()}
    return {"start_new_session": True, "env": kernel_env()}


def lower_priority(pid: int) -> None:
    """Server mode: renice a freshly started GOTM to 10 (preexec_fn is unsafe in a threaded server)."""
    from .context import server_mode

    if os.name == "nt" or not server_mode():
        return
    try:
        os.setpriority(os.PRIO_PROCESS, pid, 10)
    except (OSError, AttributeError):
        pass


def kernel_info() -> dict:
    """What the kernel build reported (kernel/build.py writes kernel.json)."""
    info = _read_kernel_json()
    exe = gotm_executable()
    info["gotm_path"] = str(exe) if exe else None
    info["gotm_available"] = exe is not None
    try:
        import pyfabm  # noqa: F401

        info["pyfabm_available"] = True
    except Exception:  # pragma: no cover - depends on environment
        info["pyfabm_available"] = False
    try:
        import pygetm  # noqa: F401

        info["pygetm_available"] = True
    except Exception:
        info["pygetm_available"] = False
    # sources of the official ECOSMO E2E code: vendored copy, or a full archive in kernel/src (kernel/build.py)
    info["e2e_official_present"] = any((d / "src" / "CMakeLists.txt").exists()
                                       for d in (KERNEL_SRC / "ecosmo-e2e", KERNEL_DIR / "vendor" / "ecosmo-e2e"))
    return info


# ---------------------------------------------------------------- settings
SETTINGS_FILE = "settings.json"
DEFAULT_SETTINGS = {
    "language": "zh",
    "max_parallel_runs": max(1, (os.cpu_count() or 2) - 2),
    "assistant": {
        "base_url": "https://api.openai.com/v1",
        "model": "gpt-4o-mini",
        "api_key": "",
        "auto_apply": False,
    },
}


def _settings_file() -> Path:
    from .context import user_root

    return user_root() / SETTINGS_FILE


def load_settings() -> dict:
    """The current user's settings (language, AI assistant; desktop also max_parallel_runs)."""
    from .context import server_mode

    f = _settings_file()
    data = json.loads(json.dumps(DEFAULT_SETTINGS))
    if f.exists():
        try:
            stored = json.loads(f.read_text())
            for k, v in stored.items():
                if isinstance(v, dict) and isinstance(data.get(k), dict):
                    data[k].update(v)
                else:
                    data[k] = v
        except json.JSONDecodeError:
            pass
    # a key from the environment would be shared by every user of a server: desktop only
    env_key = None if server_mode() else (os.environ.get("SHOAL_ASSISTANT_API_KEY") or os.environ.get("OPENAI_API_KEY"))
    if env_key and not data["assistant"].get("api_key"):
        data["assistant"]["api_key"] = env_key
        data["assistant"]["api_key_from_env"] = True
    return data


def save_settings(data: dict) -> dict:
    current = load_settings()
    for k, v in data.items():
        if isinstance(v, dict) and isinstance(current.get(k), dict):
            current[k].update(v)
        else:
            current[k] = v
    current.get("assistant", {}).pop("api_key_from_env", None)
    f = _settings_file()
    tmp = f.with_suffix(".tmp")
    tmp.write_text(json.dumps(current, indent=2, ensure_ascii=False))
    tmp.replace(f)
    return current
