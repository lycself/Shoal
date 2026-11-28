"""Outgoing mail: verification codes and account notices (multi-user design §5.6).

SHOAL_MAIL_MODE=smtp (default) sends through SMTP_*; ``log`` writes each message to <workspace>/mail-log/ and the
console (development and tests). Callers check :func:`delivery_issue` before creating anything that only the
mail can deliver — a verification code nobody receives, or a temporary password that exists only as a hash.
"""
from __future__ import annotations

import datetime as dt
import os
import re
import smtplib
import ssl
from email.message import EmailMessage
from email.utils import formataddr

from ..config import workspace


def _env(name: str, default: str = "") -> str:
    return os.environ.get(name, default).strip()


def mode() -> str:
    return _env("SHOAL_MAIL_MODE", "smtp").lower()


def delivery_issue() -> str:
    """Empty when mail can be sent now; otherwise what is missing, for the administrator."""
    m = mode()
    if m == "log":
        return ""
    if m != "smtp":
        return "SHOAL_MAIL_MODE 只能是 smtp 或 log。"
    if not _env("SHOAL_SMTP_HOST"):
        return "邮件服务未配置：缺少 SHOAL_SMTP_HOST，请联系管理员。"
    if not _env("SHOAL_SMTP_USERNAME") or not _env("SHOAL_SMTP_PASSWORD"):
        return "邮件服务未配置：缺少 SHOAL_SMTP_USERNAME 或 SHOAL_SMTP_PASSWORD，请联系管理员。"
    return ""


def require_delivery() -> None:
    issue = delivery_issue()
    if issue:
        raise RuntimeError(issue)


def status() -> dict:
    return {"mode": mode(), "issue": delivery_issue(), "host": _env("SHOAL_SMTP_HOST"),
            "from": _env("SHOAL_SMTP_FROM") or _env("SHOAL_SMTP_USERNAME")}


def _send(to: str, subject: str, body: str) -> None:
    if mode() == "log":
        d = workspace() / "mail-log"
        d.mkdir(parents=True, exist_ok=True)
        stamp = dt.datetime.now().strftime("%Y%m%d-%H%M%S-%f")
        safe = re.sub(r"[^A-Za-z0-9@._-]", "_", to)
        (d / f"{stamp}-{safe}.txt").write_text(f"To: {to}\nSubject: {subject}\n\n{body}\n", encoding="utf-8")
        print(f"[mail:log] to={to} subject={subject}\n{body}")
        return
    require_delivery()
    sender = _env("SHOAL_SMTP_FROM") or _env("SHOAL_SMTP_USERNAME")
    msg = EmailMessage()
    msg["Subject"] = subject
    msg["From"] = formataddr((_env("SHOAL_SMTP_FROM_NAME", "Shoal"), sender))
    msg["To"] = to
    msg.set_content(body)
    host = _env("SHOAL_SMTP_HOST")
    use_ssl = _env("SHOAL_SMTP_SSL", "0") in ("1", "true", "yes")
    port = int(_env("SHOAL_SMTP_PORT", "465" if use_ssl else "587"))
    timeout = 30
    ctx = ssl.create_default_context()
    if use_ssl:
        with smtplib.SMTP_SSL(host, port, timeout=timeout, context=ctx) as s:
            s.login(_env("SHOAL_SMTP_USERNAME"), _env("SHOAL_SMTP_PASSWORD"))
            s.send_message(msg)
    else:
        with smtplib.SMTP(host, port, timeout=timeout) as s:
            if _env("SHOAL_SMTP_TLS", "1") in ("1", "true", "yes"):
                s.starttls(context=ctx)
            s.login(_env("SHOAL_SMTP_USERNAME"), _env("SHOAL_SMTP_PASSWORD"))
            s.send_message(msg)


def send_best_effort(to: str, subject: str, body: str) -> None:
    """Notices sent after the account change is saved: a failed notice never undoes the change."""
    try:
        _send(to, subject, body)
    except Exception as e:  # noqa: BLE001
        print(f"[mail] notice to {to} failed: {e}")


def _site() -> str:
    return os.environ.get("SHOAL_PUBLIC_URL", "").rstrip("/") or "Shoal"


PURPOSE_TEXT = {"register": "注册 Shoal 账号", "reset": "重置 Shoal 密码", "email_change": "修改 Shoal 账号邮箱"}


def send_code(to: str, code: str, purpose: str) -> None:
    what = PURPOSE_TEXT.get(purpose, "验证身份")
    _send(to, f"Shoal 验证码：{code}",
          f"你正在{what}。\n\n验证码：{code}\n\n10 分钟内有效。如果不是你本人操作，请忽略这封邮件。\n\n— {_site()}")


def notice_registered(to: str, username: str) -> None:
    send_best_effort(to, "欢迎使用 Shoal", f"账号 {username} 已注册成功。\n\n— {_site()}")


def notice_email_changed(old: str, new: str, username: str) -> None:
    send_best_effort(old, "Shoal 账号邮箱已修改",
                     f"账号 {username} 的邮箱已改为 {new}。如果不是你本人操作，请立即联系管理员。\n\n— {_site()}")


def notice_email_changed_by_admin(old: str, new: str, username: str) -> None:
    text = (f"管理员把账号 {username} 的邮箱从 {old} 改成了 {new}。以后验证码和通知都会发到新邮箱。"
            f"如果不是你本人请求的，请立即联系课题组的服务器管理员。\n\n— {_site()}")
    send_best_effort(old, "Shoal 账号邮箱已被管理员修改", text)
    send_best_effort(new, "Shoal 账号邮箱已被管理员修改", text)


def notice_password_changed(to: str, username: str) -> None:
    send_best_effort(to, "Shoal 密码已修改",
                     f"账号 {username} 的密码刚刚被修改，所有设备已退出登录。如果不是你本人操作，请立即找回密码或联系管理员。\n\n— {_site()}")


def send_temporary_password(to: str, username: str, password: str) -> None:
    """Administrator reset: the temporary password goes only to the user (the administrator never sees it)."""
    _send(to, "Shoal 管理员重置了你的密码",
          f"管理员重置了账号 {username} 的密码。\n\n临时密码：{password}\n\n"
          f"请用它登录，登录后系统会要求你设置新密码。所有设备上原来的登录、命令行和 AI 工具授权都已失效。\n\n— {_site()}")
