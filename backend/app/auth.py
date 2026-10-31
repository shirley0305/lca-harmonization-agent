"""登录（NFR-09）：密码哈希、登录 token、“当前用户”和角色检查。

核心思想（类比公司门禁卡）：
- 密码只存 Argon2 哈希（“指纹”）：数据库泄露也拿不到原文；登录时把输入的密码再算一次指纹来比。
- 登录成功后，服务器发一张“通行证” = 签过名的 token，放在 httpOnly cookie 里：
  浏览器每次请求自动带上；页面里的 JS 读不到它（防 XSS 偷走）；改了内容签名就对不上（防伪造）。
- token 里带 session_version：改密码 / 重置 / 停用时版本号加 1，旧通行证马上作废。
- 接口用 FastAPI 依赖拿当前用户：`user: CurrentUser`；只允许某些角色时用 `Depends(require_editor)`。
"""

import os
import secrets
import string
import time
from datetime import UTC, datetime, timedelta
from typing import Annotated

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError
from fastapi import Depends, Request
from itsdangerous import BadSignature, URLSafeSerializer, URLSafeTimedSerializer

from app.db import ROOT_DIR, SessionDep
from app.models import AppUser, UserRole

COOKIE_NAME = "cradle_session"
SHORT_SESSION = timedelta(hours=8)  # 不勾 “Remember me”：大约一个工作日
LONG_SESSION = timedelta(days=7)  # 勾了 “Remember me”
MAX_FAILED_LOGINS = 5  # 连续输错 5 次……
LOCK_TIME = timedelta(minutes=15)  # ……锁 15 分钟
RESET_LINK_TIME = timedelta(minutes=30)  # 忘记密码的重置链接 30 分钟内有效

_hasher = PasswordHasher()


class AuthError(Exception):
    """登录 / 权限错误：由 main.py 里的处理函数统一转成 {code, message}。"""

    def __init__(self, status: int, code: str, message: str):
        super().__init__(message)
        self.status, self.code, self.message = status, code, message


# ---------- 密码 ----------


def hash_password(password: str) -> str:
    return _hasher.hash(password)


def verify_password(password_hash: str | None, password: str) -> bool:
    if not password_hash:
        return False
    try:
        return _hasher.verify(password_hash, password)
    except (VerificationError, InvalidHashError):
        return False


def password_problem(password: str) -> str | None:
    """密码规则：至少 8 位，同时有字母和数字。符合返回 None，否则返回说明。"""
    if len(password) < 8:
        return "Use at least 8 characters."
    if not any(c.isalpha() for c in password) or not any(c.isdigit() for c in password):
        return "Use both letters and numbers."
    return None


def temporary_password() -> str:
    """管理员新建用户 / 重置密码时生成的临时密码：12 位，字母数字都有（去掉容易看错的 0 O 1 l I）。"""
    alphabet = "".join(
        c for c in string.ascii_letters + string.digits if c not in "0O1lI"
    )
    while True:
        pw = "".join(secrets.choice(alphabet) for _ in range(12))
        if password_problem(pw) is None:
            return pw


# ---------- 登录 token ----------


def _secret() -> str:
    """签名密钥：部署时用环境变量 SESSION_SECRET；本机第一次运行自动生成，存在 data/session_secret（不进 Git）。"""
    if env := os.getenv("SESSION_SECRET"):
        return env
    path = ROOT_DIR / "data" / "session_secret"
    if not path.exists():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(secrets.token_urlsafe(48))
    return path.read_text().strip()


def _serializer() -> URLSafeSerializer:
    return URLSafeSerializer(_secret(), salt="cradle-session")


def make_token(user: AppUser, lifetime: timedelta) -> str:
    expires = int(time.time() + lifetime.total_seconds())
    return _serializer().dumps(
        {"uid": user.id, "v": user.session_version, "exp": expires}
    )


def read_token(token: str) -> dict | None:
    try:
        data = _serializer().loads(token)
    except BadSignature:
        return None
    if not isinstance(data, dict) or data.get("exp", 0) < time.time():
        return None
    return data


def _reset_serializer() -> URLSafeTimedSerializer:
    return URLSafeTimedSerializer(_secret(), salt="cradle-password-reset")


def make_reset_token(user: AppUser) -> str:
    """忘记密码的重置链接里的 token：签了名、带时间。

    里面放密码哈希的最后一段：密码一改，哈希就变，旧链接自然失效（= 只能用一次），不用另建数据表。
    """
    return _reset_serializer().dumps(
        {"uid": user.id, "p": (user.password_hash or "")[-16:]}
    )


def read_reset_token(token: str) -> dict | None:
    """读重置 token：签名不对、超过 30 分钟 → None（是哪个用户、密码是否已改由调用方再核对）。"""
    try:
        data = _reset_serializer().loads(
            token, max_age=int(RESET_LINK_TIME.total_seconds())
        )
    except BadSignature:  # SignatureExpired 也是 BadSignature
        return None
    return data if isinstance(data, dict) else None


def sign_up_allowed() -> bool:
    """能不能自己注册：默认可以；部署后只想让管理员加人时设 ALLOW_SIGN_UP=0。"""
    return os.getenv("ALLOW_SIGN_UP", "1") != "0"


def cookie_settings(remember: bool) -> dict:
    """写 cookie 的参数。勾了 Remember me 才设 max_age（关浏览器也保留）；不勾 = 关浏览器就没了。"""
    settings = {
        "key": COOKIE_NAME,
        "httponly": True,  # JS 读不到
        "samesite": "lax",  # 别的网站发来的表单请求不带它（防 CSRF）
        "secure": os.getenv("COOKIE_SECURE")
        == "1",  # 部署到 https 时设 1：只在 https 下发送
        "path": "/",
    }
    if remember:
        settings["max_age"] = int(LONG_SESSION.total_seconds())
    return settings


# ---------- 当前用户 ----------


def now() -> datetime:
    return datetime.now(UTC)


def as_utc(value: datetime | None) -> datetime | None:
    # SQLite 读回来的时间没有时区，按 UTC 处理（见 app/api/types.py）
    if value is not None and value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value


def signed_in_user(request: Request, session: SessionDep) -> AppUser:
    """读 cookie 里的通行证，返回登录的用户；没登录或通行证失效 → 401。

    顺便把用户记到这次请求的数据库会话上（session.info），审计日志就能写出“是谁”（见 app/audit.py）。
    """
    data = read_token(request.cookies.get(COOKIE_NAME, ""))
    user = session.get(AppUser, data["uid"]) if data else None
    if user is None or not user.is_active or data.get("v") != user.session_version:
        raise AuthError(
            401, "not_signed_in", "Your session has ended. Please sign in again."
        )
    session.info["actor"] = user.name
    session.info["user_id"] = user.id
    return user


def current_user(user: Annotated[AppUser, Depends(signed_in_user)]) -> AppUser:
    """和 signed_in_user 一样，但临时密码还没改时不让用别的功能（只能改密码、退出）。"""
    if user.must_change_password:
        raise AuthError(
            403, "password_change_required", "Change your temporary password first."
        )
    return user


CurrentUser = Annotated[AppUser, Depends(current_user)]


def require_editor(user: CurrentUser) -> AppUser:
    """导入、运行 Agent、改 Goal & Scope、新建项目：研究员和管理员可以，审核人不行。"""
    if user.role == UserRole.REVIEWER:
        raise AuthError(
            403,
            "not_allowed",
            "Reviewers can review factors and export, but cannot change the study data.",
        )
    return user


def require_admin(user: CurrentUser) -> AppUser:
    if user.role != UserRole.ADMIN:
        raise AuthError(403, "not_allowed", "Only an administrator can manage users.")
    return user
