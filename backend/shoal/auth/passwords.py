"""Password hashing and account field rules (multi-user design §5.1).

PBKDF2-SHA256 from the standard library, stored as ``pbkdf2_sha256$<iterations>$<salt>$<digest>`` (the same
format as Socriva). The iteration count is kept in each hash, so raising it later only affects new hashes.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import os
import re
import secrets
import string

DEFAULT_ITERATIONS = 600_000  # ≈0.06 s on Apple M-series, ≈0.4 s on the Xeon X5660 server


def iterations() -> int:
    try:
        return max(100_000, int(os.environ.get("SHOAL_PBKDF2_ITERATIONS", DEFAULT_ITERATIONS)))
    except ValueError:
        return DEFAULT_ITERATIONS


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    n = iterations()
    digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, n)
    return f"pbkdf2_sha256${n}${base64.b64encode(salt).decode()}${base64.b64encode(digest).decode()}"


def verify_password(password: str, stored: str) -> bool:
    try:
        algo, n, salt, digest = stored.split("$")
        if algo != "pbkdf2_sha256":
            return False
        got = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), base64.b64decode(salt), int(n))
        return hmac.compare_digest(got, base64.b64decode(digest))
    except (ValueError, TypeError):
        return False


# a fixed hash to verify against when the account does not exist, so a wrong username costs the same time
_DUMMY = None


def dummy_verify(password: str) -> None:
    global _DUMMY
    if _DUMMY is None:
        _DUMMY = hash_password("not-a-real-password")
    verify_password(password, _DUMMY)


def generate_password(n: int = 12) -> str:
    """Temporary password for an administrator reset: letters and digits, never ambiguous characters."""
    alphabet = "".join(c for c in string.ascii_letters + string.digits if c not in "0OoIl1")
    while True:
        p = "".join(secrets.choice(alphabet) for _ in range(n))
        if any(c.isdigit() for c in p) and any(c.isalpha() for c in p):
            return p


# ------------------------------------------------------------------ field rules
USERNAME = re.compile(r"^[a-z0-9_.-]{3,32}$")
EMAIL = re.compile(r"^[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}$")
DEFAULT_DOMAINS = ("xmu.edu.cn", "stu.xmu.edu.cn")


def email_domains() -> tuple[str, ...]:
    raw = os.environ.get("SHOAL_EMAIL_DOMAINS")
    if raw is None:
        return DEFAULT_DOMAINS
    return tuple(d.strip().lower() for d in raw.split(",") if d.strip())


def normalize_email(email: str) -> str:
    e = (email or "").strip().lower()
    if not EMAIL.match(e):
        raise ValueError("邮箱格式不正确。")
    return e


def check_email_domain(email: str) -> str:
    """New e-mail addresses must belong to an allowed domain (exact match); an empty list allows any."""
    domains = email_domains()
    if domains and email.rpartition("@")[2] not in domains:
        raise ValueError("请使用厦门大学邮箱（@" + " 或 @".join(domains) + "）。")
    return email


def validate_username(username: str) -> str:
    u = (username or "").strip().lower()
    if not USERNAME.match(u):
        raise ValueError("用户名为 3–32 个字符，只能包含小写字母、数字以及 _ . -")
    return u


def validate_display_name(name: str) -> str:
    n = (name or "").strip()
    if not 1 <= len(n) <= 40:
        raise ValueError("显示名为 1–40 个字符。")
    return n


def validate_password(password: str, username: str = "") -> str:
    if not isinstance(password, str) or len(password) < 8:
        raise ValueError("密码至少 8 位。")
    if len(password) > 128:
        raise ValueError("密码不能超过 128 位。")
    if password.isdigit():
        raise ValueError("密码不能全是数字。")
    if username and password.lower() == username.lower():
        raise ValueError("密码不能与用户名相同。")
    return password
