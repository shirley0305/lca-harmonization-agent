"""发邮件（目前只有“忘记密码”的重置链接）。

配了 SMTP_HOST 就真的发邮件；没配（本机开发）就把链接打印在后端终端里，复制到浏览器打开，效果一样。
在 .env 里配置（见 .env.example）：SMTP_HOST、SMTP_PORT（默认 587）、SMTP_USER、SMTP_PASSWORD、MAIL_FROM、APP_URL。
"""

import logging
import os
import smtplib
from email.message import EmailMessage

from dotenv import load_dotenv

log = logging.getLogger(
    "uvicorn.error"
)  # 用 uvicorn 的日志：本机运行时直接显示在后端终端里


def app_url() -> str:
    """页面的地址，拼进邮件里的链接（本机开发默认是 Vite 的 5173 端口）。"""
    load_dotenv()
    return os.getenv("APP_URL", "http://localhost:5173").rstrip("/")


def send_reset_link(to: str, name: str, link: str) -> None:
    load_dotenv()
    host = os.getenv("SMTP_HOST")
    if not host:
        log.warning(
            "Password reset link for %s (no SMTP_HOST set, so no email was sent): %s",
            to,
            link,
        )
        return
    message = EmailMessage()
    message["Subject"] = "Reset your CRADLE password"
    message["From"] = os.getenv("MAIL_FROM") or os.getenv("SMTP_USER", "")
    message["To"] = to
    message.set_content(
        f"Hi {name},\n\n"
        f"Open this link to choose a new password for CRADLE:\n{link}\n\n"
        "The link works for 30 minutes and only once. "
        "If you did not ask for it, you can ignore this email; your password stays the same.\n"
    )
    try:
        with smtplib.SMTP(host, int(os.getenv("SMTP_PORT", "587")), timeout=15) as smtp:
            smtp.starttls()
            if user := os.getenv("SMTP_USER"):
                smtp.login(user, os.getenv("SMTP_PASSWORD", ""))
            smtp.send_message(message)
    except (OSError, smtplib.SMTPException):
        # 发不出去也不能告诉请求的人（否则能借此试出哪些邮箱有账号）；记在后端日志里
        log.exception("Could not email the password reset link to %s", to)
