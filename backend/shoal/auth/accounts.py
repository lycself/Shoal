"""Accounts, verification codes and browser sessions (multi-user design §5).

Modelled on Socriva's auth service (XMU_AI_Course/apps/api/app/modules/auth/service.py), with two additions:
a code is void after 5 wrong attempts, and one address can request a code at most once per 60 s. Sessions live
on the server: the cookie carries a random token whose sha256 is stored, so signing out, a password change or
disabling an account takes effect on the very next request.
"""
from __future__ import annotations

import hashlib
import secrets
import uuid
from typing import Callable

from .. import db
from ..context import User
from . import mail
from .passwords import (check_email_domain, dummy_verify, generate_password, hash_password, normalize_email,
                        validate_display_name, validate_password, validate_username, verify_password)

CODE_TTL_MIN = 10
CODE_MAX_ATTEMPTS = 5
CODE_COOLDOWN_S = 60
SESSION_DAYS = 30

DISABLED_MESSAGE = "该账号已被停用，请联系管理员。"
LOGIN_ERROR = "账号或密码错误。"
CODE_ERROR = "验证码不正确或已过期，请重新获取。"

# hooks the rest of the app registers (keeps this module free of runner / project imports)
on_user_created: list[Callable[[dict], None]] = []
on_user_disabled: list[Callable[[str], None]] = []


def _sha(s: str) -> str:
    return hashlib.sha256(s.encode("utf-8")).hexdigest()


# ------------------------------------------------------------------ users
def get_user(user_id: str) -> dict | None:
    return db.row("SELECT * FROM users WHERE id = ?", (user_id,))


def find_user(identifier: str) -> dict | None:
    """Login accepts the username or the e-mail address ('@' is never part of a username)."""
    ident = (identifier or "").strip().lower()
    if not ident:
        return None
    col = "email" if "@" in ident else "username"
    return db.row(f"SELECT * FROM users WHERE lower({col}) = ?", (ident,))


def public(u: dict) -> dict:
    return {"id": u["id"], "username": u["username"], "email": u["email"], "display_name": u["display_name"],
            "role": u["role"], "status": u["status"], "must_change_password": bool(u["must_change_password"]),
            "created_at": u["created_at"], "last_login_at": u["last_login_at"]}


def context_user(u: dict, scopes: frozenset[str] | None = None, grant_id: str | None = None) -> User:
    return User(u["id"], role=u["role"], username=u["username"], display_name=u["display_name"], email=u["email"],
                scopes=scopes, grant_id=grant_id)


def _new_user_id() -> str:
    return "u_" + uuid.uuid4().hex[:10]


def create_user(username: str, email: str, display_name: str, password: str, role: str = "user",
                check_domain: bool = True) -> dict:
    username = validate_username(username)
    email = normalize_email(email)
    if check_domain and role != "admin":
        check_email_domain(email)
    display_name = validate_display_name(display_name or username)
    validate_password(password, username)
    if role not in ("user", "admin"):
        raise ValueError("角色只能是 user 或 admin")
    with db.tx() as c:
        if c.execute("SELECT 1 FROM users WHERE lower(username) = ?", (username,)).fetchone():
            raise ValueError("该用户名已存在。")
        if c.execute("SELECT 1 FROM users WHERE lower(email) = ?", (email,)).fetchone():
            raise ValueError("该邮箱已被使用。")
        uid = _new_user_id()
        c.execute("INSERT INTO users(id, username, email, display_name, password_hash, role, status, created_at) "
                  "VALUES (?, ?, ?, ?, ?, ?, 'active', ?)",
                  (uid, username, email, display_name, hash_password(password), role, db.now()))
    u = get_user(uid)
    for hook in on_user_created:
        try:
            hook(u)
        except Exception as e:  # noqa: BLE001
            print("user-created hook failed:", e)
    return u


# ------------------------------------------------------------------ verification codes
def _store_code(c, email: str, purpose: str) -> str:
    last = c.execute("SELECT created_at FROM verifications WHERE lower(email) = ? AND purpose = ? "
                     "ORDER BY created_at DESC LIMIT 1", (email, purpose)).fetchone()
    if last:
        age = (db.parse_time(db.now()) - db.parse_time(last[0])).total_seconds()
        if age < CODE_COOLDOWN_S:
            raise ValueError(f"验证码发送太频繁，请 {int(CODE_COOLDOWN_S - age) + 1} 秒后再试。")
    c.execute("DELETE FROM verifications WHERE lower(email) = ? AND purpose = ?", (email, purpose))
    code = f"{secrets.randbelow(1_000_000):06d}"
    c.execute("INSERT INTO verifications(id, email, purpose, code_hash, expires_at, attempts, created_at) "
              "VALUES (?, ?, ?, ?, ?, 0, ?)",
              (uuid.uuid4().hex, email, purpose, _sha(code), db.after(minutes=CODE_TTL_MIN), db.now()))
    return code


def _consume_code(email: str, purpose: str, code: str) -> None:
    """Match-and-delete one live code; a wrong guess counts, and the 5th wrong guess voids the code."""
    code = (code or "").strip()
    error: ValueError | None = None
    # the attempt counter must be committed before the error is raised, so the raise happens after the tx
    with db.tx() as c:
        r = c.execute("SELECT * FROM verifications WHERE lower(email) = ? AND purpose = ? "
                      "ORDER BY created_at DESC LIMIT 1", (email, purpose)).fetchone()
        if not r or db.expired(r["expires_at"]):
            error = ValueError(CODE_ERROR)
        elif not secrets.compare_digest(r["code_hash"], _sha(code)):
            attempts = r["attempts"] + 1
            if attempts >= CODE_MAX_ATTEMPTS:
                c.execute("DELETE FROM verifications WHERE id = ?", (r["id"],))
                error = _CodeVoid()
            else:
                c.execute("UPDATE verifications SET attempts = ? WHERE id = ?", (attempts, r["id"]))
                error = _CodeWrong(CODE_MAX_ATTEMPTS - attempts)
        else:
            c.execute("DELETE FROM verifications WHERE id = ?", (r["id"],))
    if error is not None:
        raise error


class _CodeWrong(ValueError):
    def __init__(self, left: int) -> None:
        super().__init__(f"验证码不正确，还可以再试 {left} 次。")


class _CodeVoid(ValueError):
    def __init__(self) -> None:
        super().__init__("验证码已连续输错 5 次，已作废，请重新获取。")


def _send_code(email: str, purpose: str) -> None:
    mail.require_delivery()
    with db.tx() as c:
        code = _store_code(c, email, purpose)
    # the mail goes out after the commit: an SMTP server that takes 30 s must not hold the database write lock
    try:
        mail.send_code(email, code, purpose)
    except Exception:
        db.run("DELETE FROM verifications WHERE lower(email) = ? AND purpose = ? AND code_hash = ?", (email, purpose, _sha(code)))
        raise RuntimeError("验证码邮件发送失败，请稍后重试；如果一直失败，请联系管理员检查邮件设置。") from None


# ------------------------------------------------------------------ registration
def request_register_code(email: str) -> dict:
    email = check_email_domain(normalize_email(email))
    if db.row("SELECT 1 FROM users WHERE lower(email) = ?", (email,)):
        raise ValueError("该邮箱已被使用。")
    _send_code(email, "register")
    return {"message": f"验证码已发送至 {email}，10 分钟内有效。"}


def register(data: dict, ip: str = "", ua: str = "") -> tuple[dict, str]:
    """Create the account from a verified e-mail and sign it in; returns (user, session token)."""
    username = validate_username(data.get("username", ""))
    email = check_email_domain(normalize_email(data.get("email", "")))
    display_name = validate_display_name(data.get("display_name") or username)
    password = validate_password(data.get("password", ""), username)
    if data.get("confirm_password") is not None and data["confirm_password"] != password:
        raise ValueError("两次输入的密码不一致。")
    if db.row("SELECT 1 FROM users WHERE lower(username) = ?", (username,)):
        raise ValueError("该用户名已存在。")
    if db.row("SELECT 1 FROM users WHERE lower(email) = ?", (email,)):
        raise ValueError("该邮箱已被使用。")
    _consume_code(email, "register", data.get("code", ""))
    u = create_user(username, email, display_name, password)
    token = create_session(u["id"], ip, ua)
    audit_login("register", username, u["id"], ip, ua)
    mail.notice_registered(email, username)
    return u, token


# ------------------------------------------------------------------ login and sessions
def login(identifier: str, password: str, ip: str = "", ua: str = "") -> tuple[dict, str]:
    u = find_user(identifier)
    if u is None:
        dummy_verify(password or "")
        audit_login("failed", identifier, None, ip, ua)
        raise ValueError(LOGIN_ERROR)
    if not verify_password(password or "", u["password_hash"]):
        audit_login("failed", identifier, u["id"], ip, ua)
        raise ValueError(LOGIN_ERROR)
    if u["status"] != "active":
        audit_login("disabled", identifier, u["id"], ip, ua)
        raise ValueError(DISABLED_MESSAGE)
    db.run("UPDATE users SET last_login_at = ? WHERE id = ?", (db.now(), u["id"]))
    token = create_session(u["id"], ip, ua)
    audit_login("success", identifier, u["id"], ip, ua)
    return get_user(u["id"]), token


def create_session(user_id: str, ip: str = "", ua: str = "") -> str:
    token = secrets.token_urlsafe(32)
    db.run("INSERT INTO sessions(id, token_hash, user_id, created_at, expires_at, last_seen_at, ip, user_agent) "
           "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
           (uuid.uuid4().hex, _sha(token), user_id, db.now(), db.after(days=SESSION_DAYS), db.now(), ip[:64], ua[:300]))
    return token


def session_user(token: str) -> tuple[dict, str] | None:
    """(user, session id) for a cookie token, or None when it is unknown, expired or the account is disabled."""
    if not token:
        return None
    s = db.row("SELECT * FROM sessions WHERE token_hash = ?", (_sha(token),))
    if not s:
        return None
    if db.expired(s["expires_at"]):
        db.run("DELETE FROM sessions WHERE id = ?", (s["id"],))
        return None
    u = get_user(s["user_id"])
    if not u or u["status"] != "active":
        return None
    # sliding expiry, written at most every 10 minutes
    last = db.parse_time(s["last_seen_at"])
    if last is None or (db.parse_time(db.now()) - last).total_seconds() > 600:
        db.run("UPDATE sessions SET last_seen_at = ?, expires_at = ? WHERE id = ?",
               (db.now(), db.after(days=SESSION_DAYS), s["id"]))
    return u, s["id"]


def delete_session(token: str) -> None:
    db.run("DELETE FROM sessions WHERE token_hash = ?", (_sha(token),))


def delete_user_sessions(user_id: str, keep_session_id: str | None = None) -> None:
    if keep_session_id:
        db.run("DELETE FROM sessions WHERE user_id = ? AND id != ?", (user_id, keep_session_id))
    else:
        db.run("DELETE FROM sessions WHERE user_id = ?", (user_id,))


def revoke_user_grants(user_id: str) -> None:
    """CLI / MCP authorizations of a user (all of them): revoke and drop their tokens."""
    with db.tx() as c:
        ids = [r[0] for r in c.execute("SELECT id FROM oauth_grants WHERE user_id = ? AND revoked_at IS NULL", (user_id,))]
        for gid in ids:
            c.execute("UPDATE oauth_grants SET revoked_at = ? WHERE id = ?", (db.now(), gid))
            c.execute("DELETE FROM oauth_tokens WHERE grant_id = ?", (gid,))


# ------------------------------------------------------------------ password reset and account changes
RESET_SENT = "如果该邮箱已注册，验证码已发送，10 分钟内有效。"


def request_reset_code(email: str) -> dict:
    email = normalize_email(email)
    mail.require_delivery()
    u = db.row("SELECT * FROM users WHERE lower(email) = ?", (email,))
    # administrators have no self-service reset; unknown addresses get the same answer
    if u and u["status"] == "active" and u["role"] != "admin":
        try:
            _send_code(email, "reset")
        except ValueError:
            pass  # the resend cooldown: answering differently would tell that the address is registered
    return {"message": RESET_SENT}


def reset_password(email: str, code: str, password: str, ip: str = "", ua: str = "") -> dict:
    email = normalize_email(email)
    u = db.row("SELECT * FROM users WHERE lower(email) = ?", (email,))
    if not u or u["role"] == "admin" or u["status"] != "active":
        raise ValueError(CODE_ERROR)
    validate_password(password, u["username"])
    _consume_code(email, "reset", code)
    db.run("UPDATE users SET password_hash = ?, must_change_password = 0 WHERE id = ?", (hash_password(password), u["id"]))
    # recovering a password is what someone does after losing control of the account: end every session and
    # every CLI / MCP authorization, not only the browser logins
    delete_user_sessions(u["id"])
    revoke_user_grants(u["id"])
    audit_login("reset", email, u["id"], ip, ua)
    mail.notice_password_changed(u["email"], u["username"])
    return {"message": "密码已重置，请用新密码登录。"}


def change_password(user_id: str, current: str, new: str, keep_session_id: str | None) -> dict:
    u = get_user(user_id)
    if not u or not verify_password(current or "", u["password_hash"]):
        raise ValueError("当前密码不正确。")
    validate_password(new, u["username"])
    if verify_password(new, u["password_hash"]):
        raise ValueError("新密码不能与当前密码相同。")
    db.run("UPDATE users SET password_hash = ?, must_change_password = 0 WHERE id = ?", (hash_password(new), user_id))
    delete_user_sessions(user_id, keep_session_id)
    mail.notice_password_changed(u["email"], u["username"])
    return public(get_user(user_id))


def request_email_change_code(user_id: str, password: str, new_email: str) -> dict:
    u = get_user(user_id)
    if not u or not verify_password(password or "", u["password_hash"]):
        raise ValueError("当前密码不正确。")
    email = check_email_domain(normalize_email(new_email))
    if email == u["email"].lower():
        raise ValueError("新邮箱与当前邮箱相同。")
    if db.row("SELECT 1 FROM users WHERE lower(email) = ?", (email,)):
        raise ValueError("该邮箱已被使用。")
    _send_code(email, "email_change")
    return {"message": f"验证码已发送至 {email}。"}


def confirm_email_change(user_id: str, new_email: str, code: str) -> dict:
    u = get_user(user_id)
    email = check_email_domain(normalize_email(new_email))
    _consume_code(email, "email_change", code)
    with db.tx() as c:
        if c.execute("SELECT 1 FROM users WHERE lower(email) = ? AND id != ?", (email, user_id)).fetchone():
            raise ValueError("该邮箱已被使用。")
        c.execute("UPDATE users SET email = ? WHERE id = ?", (email, user_id))
    mail.notice_email_changed(u["email"], email, u["username"])
    return public(get_user(user_id))


def update_profile(user_id: str, data: dict) -> dict:
    if "display_name" in data:
        db.run("UPDATE users SET display_name = ? WHERE id = ?", (validate_display_name(data["display_name"]), user_id))
    return public(get_user(user_id))


# ------------------------------------------------------------------ administration
def admin_action(admin_id: str | None, action: str, target: str | None, detail: dict | str = "") -> None:
    db.run("INSERT INTO admin_actions(at, admin_id, action, target_user_id, detail) VALUES (?, ?, ?, ?, ?)",
           (db.now(), admin_id, action, target, detail if isinstance(detail, str) else db.dumps(detail)))


def set_status(user_id: str, status: str, admin_id: str | None) -> dict:
    if status not in ("active", "disabled"):
        raise ValueError("状态只能是 active 或 disabled")
    u = get_user(user_id)
    if not u:
        raise KeyError("用户不存在")
    if admin_id and user_id == admin_id and status == "disabled":
        raise ValueError("不能停用自己的账号。")
    db.run("UPDATE users SET status = ? WHERE id = ?", (status, user_id))
    if status == "disabled":
        delete_user_sessions(user_id)
        revoke_user_grants(user_id)
        for hook in on_user_disabled:
            try:
                hook(user_id)
            except Exception as e:  # noqa: BLE001
                print("user-disabled hook failed:", e)
    admin_action(admin_id, "disable" if status == "disabled" else "enable", user_id)
    return public(get_user(user_id))


def admin_reset_password(user_id: str, admin_id: str | None) -> dict:
    """A temporary password mailed to the user only; every session and CLI / MCP grant is revoked."""
    u = get_user(user_id)
    if not u:
        raise KeyError("用户不存在")
    mail.require_delivery()
    temp = generate_password()
    # send first (outside any transaction): if the mail fails, nothing has changed and the old password still works
    mail.send_temporary_password(u["email"], u["username"], temp)
    db.run("UPDATE users SET password_hash = ?, must_change_password = 1 WHERE id = ?", (hash_password(temp), user_id))
    delete_user_sessions(user_id)
    revoke_user_grants(user_id)
    admin_action(admin_id, "reset_password", user_id)
    return {"message": f"临时密码已发送到 {u['email']}，管理员看不到它。"}


def set_password_cli(user_id: str, password: str) -> None:
    """``python -m shoal.admin reset-password``: the server operator types the new password."""
    u = get_user(user_id)
    if not u:
        raise KeyError("用户不存在")
    validate_password(password, u["username"])
    db.run("UPDATE users SET password_hash = ?, must_change_password = 0 WHERE id = ?", (hash_password(password), user_id))
    delete_user_sessions(user_id)
    revoke_user_grants(user_id)
    admin_action(None, "reset_password_cli", user_id)


def admin_set_email(user_id: str, email: str, admin_id: str | None) -> dict:
    """For a student whose school address no longer works. Both addresses are told, so a change the user did not
    ask for (followed by a password reset) cannot go unnoticed; administrators' addresses only via the CLI."""
    email = normalize_email(email)
    u = get_user(user_id)
    if not u:
        raise KeyError("用户不存在")
    if admin_id and u["role"] == "admin":
        raise ValueError("管理员账号的邮箱只能在服务器上用命令行修改。")
    with db.tx() as c:
        if c.execute("SELECT 1 FROM users WHERE lower(email) = ? AND id != ?", (email, user_id)).fetchone():
            raise ValueError("该邮箱已被使用。")
        if not c.execute("UPDATE users SET email = ? WHERE id = ?", (email, user_id)).rowcount:
            raise KeyError("用户不存在")
    admin_action(admin_id, "set_email", user_id, {"old": u["email"], "email": email})
    mail.notice_email_changed_by_admin(u["email"], email, u["username"])
    return public(get_user(user_id))


def set_allocation(user_id: str, data: dict, admin_id: str | None) -> dict:
    """Per-user compute / storage allocation (NULL = the server default)."""
    fields = {"quota_gb": float, "run_cap": int, "weight": float, "pinned_slots": int}
    sets, vals = [], []
    for k, typ in fields.items():
        if k in data:
            v = data[k]
            if v is None or v == "":
                v = None
            else:
                try:
                    v = typ(v)
                except (TypeError, ValueError):
                    raise ValueError(f"{k} 的取值无效") from None
                if v < 0 or (v == 0 and k != "pinned_slots"):
                    raise ValueError({"quota_gb": "配额", "run_cap": "并行上限", "weight": "权重"}.get(k, k) + "必须大于 0（留空表示用默认值）")
            sets.append(f"{k} = ?")
            vals.append(v)
    if sets:
        if not db.run(f"UPDATE users SET {', '.join(sets)} WHERE id = ?", (*vals, user_id)):
            raise KeyError("用户不存在")
        admin_action(admin_id, "allocation", user_id, {k: data[k] for k in fields if k in data})
    return public(get_user(user_id))


def audit_login(outcome: str, identifier: str | None, user_id: str | None, ip: str = "", ua: str = "") -> None:
    db.run("INSERT INTO login_audit(at, identifier, user_id, outcome, ip, user_agent) VALUES (?, ?, ?, ?, ?, ?)",
           (db.now(), (identifier or "")[:200], user_id, outcome, (ip or "")[:64], (ua or "")[:300]))
