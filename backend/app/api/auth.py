"""登录接口（NFR-09）：登录、注册、忘记密码、退出、我是谁、改密码。

登录、注册、忘记密码这几个不需要登录；“我是谁”和改密码要带登录 cookie（见 app/auth.py）。
"""

from typing import Annotated

from fastapi import APIRouter, Depends, Response
from pydantic import BaseModel, Field
from sqlalchemy import func, select

from app.api.types import UtcDatetime
from app.audit import record
from app.auth import (
    COOKIE_NAME,
    LOCK_TIME,
    LONG_SESSION,
    MAX_FAILED_LOGINS,
    SHORT_SESSION,
    AuthError,
    as_utc,
    cookie_settings,
    hash_password,
    make_reset_token,
    make_token,
    now,
    password_problem,
    read_reset_token,
    sign_up_allowed,
    signed_in_user,
    verify_password,
)
from app.db import SessionDep
from app.mail import app_url, send_reset_link
from app.models import AppUser, UserRole

router = APIRouter(prefix="/api/v1/auth", tags=["auth"])

WRONG = "Email or password is incorrect."  # 不说是邮箱错还是密码错：不给猜账号的人提示


class LoginIn(BaseModel):
    email: str = Field(min_length=1, max_length=255)
    password: str = Field(min_length=1, max_length=200)
    remember: bool = False


EMAIL = r"^[^@\s]+@[^@\s]+\.[^@\s]+$"


class SignUpIn(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    email: str = Field(min_length=3, max_length=255, pattern=EMAIL)
    password: str = Field(min_length=1, max_length=200)


class ForgotIn(BaseModel):
    email: str = Field(min_length=1, max_length=255)


class ResetCheckIn(BaseModel):
    token: str = Field(min_length=1, max_length=500)


class ResetIn(ResetCheckIn):
    new_password: str = Field(min_length=1, max_length=200)


class OptionsOut(BaseModel):
    allow_sign_up: bool


class ResetLinkOut(BaseModel):
    email: str


class UserOut(BaseModel):
    id: int
    name: str
    email: str
    role: UserRole
    must_change_password: bool
    is_active: bool
    last_login_at: UtcDatetime | None


class PasswordIn(BaseModel):
    current_password: str = Field(min_length=1, max_length=200)
    new_password: str = Field(min_length=1, max_length=200)


def user_out(user: AppUser) -> UserOut:
    return UserOut.model_validate(user, from_attributes=True)


def _sign_in(response: Response, user: AppUser, remember: bool) -> None:
    lifetime = LONG_SESSION if remember else SHORT_SESSION
    response.set_cookie(value=make_token(user, lifetime), **cookie_settings(remember))


@router.post("/login", response_model=UserOut)
def login(body: LoginIn, response: Response, session: SessionDep):
    email = body.email.strip().lower()
    user = session.scalar(select(AppUser).where(func.lower(AppUser.email) == email))
    if user is None:
        raise AuthError(401, "wrong_credentials", WRONG)
    locked_until = as_utc(user.locked_until)
    if locked_until and locked_until > now():
        minutes = max(1, round((locked_until - now()).total_seconds() / 60))
        raise AuthError(
            423,
            "account_locked",
            f"Too many wrong passwords. Try again in {minutes} minute{'s' if minutes > 1 else ''}, "
            "or ask your administrator to reset it.",
        )
    if not verify_password(user.password_hash, body.password):
        user.failed_logins += 1
        if user.failed_logins >= MAX_FAILED_LOGINS:
            user.failed_logins, user.locked_until = 0, now() + LOCK_TIME
            record(session, "app_user", user.id, "locked", None, None, actor=user.name)
        session.commit()
        raise AuthError(401, "wrong_credentials", WRONG)
    if not user.is_active:  # 密码对了才说“停用”，不给猜账号的人提示
        raise AuthError(
            403, "account_disabled", "This account is disabled. Ask your administrator."
        )
    user.failed_logins, user.locked_until, user.last_login_at = 0, None, now()
    record(session, "app_user", user.id, "sign_in", None, None, actor=user.name)
    session.commit()
    _sign_in(response, user, body.remember)
    return user_out(user)


@router.post("/logout", status_code=204)
def logout(response: Response):
    # 只让这个浏览器的通行证失效（删 cookie）；不需要已登录，过期了点退出也不报错
    response.delete_cookie(COOKIE_NAME, path="/")


@router.get("/me", response_model=UserOut)
def me(user: Annotated[AppUser, Depends(signed_in_user)]):
    """页面打开时调用：知道是谁、什么角色、要不要先改密码。没登录 → 401，页面显示登录页。"""
    return user_out(user)


@router.post("/password", response_model=UserOut)
def change_password(
    body: PasswordIn,
    response: Response,
    session: SessionDep,
    user: Annotated[AppUser, Depends(signed_in_user)],
):
    if not verify_password(user.password_hash, body.current_password):
        raise AuthError(400, "wrong_password", "The current password is incorrect.")
    if problem := password_problem(body.new_password):
        raise AuthError(400, "weak_password", problem)
    if body.new_password == body.current_password:
        raise AuthError(
            400, "same_password", "Choose a password different from the current one."
        )
    user.password_hash = hash_password(body.new_password)
    user.must_change_password = False
    user.session_version += 1  # 别的浏览器里的旧登录全部失效
    record(session, "app_user", user.id, "change_password", None, None)
    session.commit()
    _sign_in(response, user, remember=False)  # 这个浏览器换一张新通行证，接着用
    return user_out(user)


# ---------- 注册 ----------


@router.get("/options", response_model=OptionsOut)
def options():
    """登录页要不要显示 “Create an account”（ALLOW_SIGN_UP=0 时不显示）。"""
    return OptionsOut(allow_sign_up=sign_up_allowed())


@router.post("/signup", response_model=UserOut, status_code=201)
def sign_up(body: SignUpIn, response: Response, session: SessionDep):
    """自己注册：新账号是 Researcher，注册完直接登录。要别的角色由管理员在 Users 页改。"""
    if not sign_up_allowed():
        raise AuthError(
            403, "sign_up_closed", "New accounts are added by your administrator."
        )
    email = body.email.strip().lower()
    if session.scalar(select(AppUser.id).where(func.lower(AppUser.email) == email)):
        raise AuthError(
            409,
            "email_taken",
            "An account with this email already exists. Sign in instead.",
        )
    if problem := password_problem(body.password):
        raise AuthError(400, "weak_password", problem)
    user = AppUser(
        name=body.name.strip(),
        email=email,
        role=UserRole.RESEARCHER,
        password_hash=hash_password(body.password),
        last_login_at=now(),
    )
    session.add(user)
    session.flush()
    record(session, "app_user", user.id, "sign_up", None, None, actor=user.name)
    session.commit()
    _sign_in(response, user, remember=False)
    return user_out(user)


# ---------- 忘记密码 ----------


def _user_for_reset(session, token: str) -> AppUser:
    """核对重置链接：签名、30 分钟、用户还在且启用、密码没改过（改过 = 链接已用过）。"""
    data = read_reset_token(token)
    user = session.get(AppUser, data.get("uid")) if data else None
    if (
        user is None
        or not user.is_active
        or (user.password_hash or "")[-16:] != data.get("p")
    ):
        raise AuthError(
            400, "reset_link_invalid", "This link has expired or was already used."
        )
    return user


@router.post("/forgot", status_code=202)
def forgot_password(body: ForgotIn, session: SessionDep):
    """发重置链接。不管邮箱有没有账号都回一样的结果：不让人借此试出谁有账号。"""
    email = body.email.strip().lower()
    user = session.scalar(select(AppUser).where(func.lower(AppUser.email) == email))
    if user is not None and user.is_active:
        link = f"{app_url()}/?reset={make_reset_token(user)}"
        send_reset_link(user.email, user.name, link)
        record(
            session, "app_user", user.id, "reset_link_sent", None, None, actor=user.name
        )
        session.commit()
    return {"sent": True}


@router.post("/reset/check", response_model=ResetLinkOut)
def check_reset_link(body: ResetCheckIn, session: SessionDep):
    """打开链接时先核对：有效就返回邮箱（页面显示 “For …”），失效 → 400，页面显示“链接已过期”。"""
    return ResetLinkOut(email=_user_for_reset(session, body.token).email)


@router.post("/reset", response_model=UserOut)
def reset_password(body: ResetIn, response: Response, session: SessionDep):
    """用重置链接设新密码，然后直接登录；别的浏览器里的旧登录全部失效。"""
    user = _user_for_reset(session, body.token)
    if problem := password_problem(body.new_password):
        raise AuthError(400, "weak_password", problem)
    user.password_hash = hash_password(body.new_password)
    user.must_change_password = False
    user.failed_logins, user.locked_until, user.last_login_at = 0, None, now()
    user.session_version += 1
    record(
        session,
        "app_user",
        user.id,
        "reset_password_by_link",
        None,
        None,
        actor=user.name,
    )
    session.commit()
    _sign_in(response, user, remember=False)
    return user_out(user)
