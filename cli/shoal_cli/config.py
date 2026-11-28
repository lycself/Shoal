"""Profiles: which server, and the tokens for it (~/.config/shoal/config.json, permissions 600).

A profile holds the server address, its mode (server / desktop) and, for a server, the OAuth tokens or a manual
token. ``SHOAL_CONFIG_DIR`` moves the file (tests); ``SHOAL_URL`` / ``SHOAL_TOKEN`` override the profile for one
command (scripts and CI).
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path


def config_dir() -> Path:
    if os.environ.get("SHOAL_CONFIG_DIR"):
        return Path(os.environ["SHOAL_CONFIG_DIR"]).expanduser()
    if sys.platform == "win32":
        return Path(os.environ.get("APPDATA") or Path.home() / "AppData" / "Roaming") / "shoal"
    return Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config") / "shoal"


def config_file() -> Path:
    return config_dir() / "config.json"


def load() -> dict:
    f = config_file()
    if f.exists():
        try:
            data = json.loads(f.read_text(encoding="utf-8"))
            data.setdefault("profiles", {})
            data.setdefault("default_profile", "default")
            return data
        except (json.JSONDecodeError, OSError):
            pass
    return {"default_profile": "default", "profiles": {}}


def save(data: dict) -> None:
    d = config_dir()
    d.mkdir(parents=True, exist_ok=True)
    f = config_file()
    tmp = f.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    try:
        os.chmod(tmp, 0o600)
    except OSError:
        pass
    os.replace(tmp, f)


def profile(name: str | None = None) -> tuple[str, dict]:
    data = load()
    name = name or data.get("default_profile") or "default"
    p = dict(data["profiles"].get(name) or {})
    if os.environ.get("SHOAL_URL"):
        p = {"server": os.environ["SHOAL_URL"], "mode": p.get("mode", "server")}
    if os.environ.get("SHOAL_TOKEN"):
        p["access_token"] = os.environ["SHOAL_TOKEN"]
        p["token_kind"] = "manual"
        p.pop("refresh_token", None)
    return name, p


def store_profile(name: str, p: dict) -> None:
    if os.environ.get("SHOAL_URL") or os.environ.get("SHOAL_TOKEN"):
        return  # one-off override: never written back
    data = load()
    data["profiles"][name] = p
    save(data)
