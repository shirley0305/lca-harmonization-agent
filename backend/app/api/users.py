"""用户管理接口（只有管理员）：列出、添加、改角色 / 停用、重置密码。

没有“注册”：账号由管理员添加，系统生成临时密码（只在这次返回里显示一次），用户第一次登录必须改掉。
没有“删除”：停用就不能登录，审计记录里的名字也还在。
"""

from typing import Annotated

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field
from sqlalchemy import func, select

from app.api.auth import UserOut, user_out
from app.audit import record
from app.auth import AuthError, hash_password, require_admin, temporary_password
from app.db import SessionDep
from app.models import AppUser, UserRole

router = APIRouter(
    prefix="/api/v1/users", tags=["users"], dependencies=[Depends(require_admin)]
)

Admin = Annotated[AppUser, Depends(require_admin)]


class NewUserIn(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    email: str = Field(
        min_length=3, max_length=255, pattern=r"^[^@\s]+@[^@\s]+\.[^@\s]+$"
    )
    role: UserRole = UserRole.RESEARCHER


class UserPatch(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=100)
    role: UserRole | None = None
    is_active: bool | None = None


class NewPasswordOut(BaseModel):
    user: UserOut
    temporary_password: str  # 只显示这一次；数据库里只有哈希


def _get(session, user_id: int) -> AppUser:
    user = session.get(AppUser, user_id)
    if user is None:
        raise AuthError(404, "user_not_found", f"User {user_id} not found.")
    return user


def _snapshot(u: AppUser) -> dict:
    return {
        "name": u.name,
        "email": u.email,
        "role": u.role.value,
        "is_active": u.is_active,
    }


@router.get("", response_model=list[UserOut])
def list_users(session: SessionDep):
    users = session.scalars(select(AppUser).order_by(func.lower(AppUser.name)))
    return [user_out(u) for u in users]


@router.post("", response_model=NewPasswordOut, status_code=201)
def add_user(body: NewUserIn, session: SessionDep):
    email = body.email.strip().lower()
    if session.scalar(select(AppUser.id).where(func.lower(AppUser.email) == email)):
        raise AuthError(409, "email_taken", f"There is already a user with {email}.")
    password = temporary_password()
    user = AppUser(
        name=body.name.strip(),
        email=email,
        role=body.role,
        password_hash=hash_password(password),
        must_change_password=True,
    )
    session.add(user)
    session.flush()  # 拿到 id 写审计日志
    record(session, "app_user", user.id, "add_user", None, _snapshot(user))
    session.commit()
    return NewPasswordOut(user=user_out(user), temporary_password=password)


@router.patch("/{user_id}", response_model=UserOut)
def update_user(user_id: int, body: UserPatch, session: SessionDep, admin: Admin):
    user = _get(session, user_id)
    if user.id == admin.id and (
        body.is_active is False or (body.role and body.role != UserRole.ADMIN)
    ):
        # 不能把自己锁在门外：自己停用自己、自己取消管理员
        raise AuthError(
            400,
            "cannot_change_self",
            "You cannot disable yourself or remove your own admin role.",
        )
    before = _snapshot(user)
    if body.name is not None:
        user.name = body.name.strip()
    if body.role is not None:
        user.role = body.role
    if body.is_active is not None and body.is_active != user.is_active:
        user.is_active = body.is_active
        user.session_version += 1  # 停用 → 已登录的浏览器马上失效
    record(session, "app_user", user.id, "update_user", before, _snapshot(user))
    session.commit()
    return user_out(user)


@router.post("/{user_id}/reset-password", response_model=NewPasswordOut)
def reset_password(user_id: int, session: SessionDep):
    """忘记密码时：管理员重置成新的临时密码（系统没有邮件服务，所以不发重置邮件）。"""
    user = _get(session, user_id)
    password = temporary_password()
    user.password_hash = hash_password(password)
    user.must_change_password = True
    user.failed_logins, user.locked_until = 0, None  # 顺便解锁
    user.session_version += 1
    record(session, "app_user", user.id, "reset_password", None, None)
    session.commit()
    return NewPasswordOut(user=user_out(user), temporary_password=password)
