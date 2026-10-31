"""账号命令行（在项目根目录运行）。

第一次用系统时建第一个管理员（之后的账号都在页面上 Manage users 里加）：
    uv run python backend/app/users.py create-admin

管理员自己忘了密码、页面进不去时，重置成临时密码：
    uv run python backend/app/users.py reset-password 邮箱

Docker 里：docker compose exec backend python backend/app/users.py create-admin
"""

import argparse
import getpass
import sys
from pathlib import Path

sys.path.insert(
    0, str(Path(__file__).resolve().parents[1])
)  # 让直接运行这个文件也能 import app

from sqlalchemy import func, select

from app.auth import hash_password, password_problem, temporary_password
from app.db import SessionLocal
from app.models import AppUser, UserRole


def create_admin(
    name: str, email: str, password: str, session_factory=SessionLocal
) -> str:
    """建一个管理员；邮箱已存在或密码不合规时返回错误说明，成功返回空字符串。"""
    email = email.strip().lower()
    if problem := password_problem(password):
        return problem
    with session_factory() as session:
        if session.scalar(select(AppUser.id).where(func.lower(AppUser.email) == email)):
            return f"There is already a user with {email}."
        session.add(
            AppUser(
                name=name.strip(),
                email=email,
                role=UserRole.ADMIN,
                password_hash=hash_password(password),
            )
        )
        session.commit()
    return ""


def reset_password(email: str, session_factory=SessionLocal) -> str | None:
    """重置成临时密码（下次登录必须改）并解锁；返回临时密码，找不到这个邮箱返回 None。"""
    with session_factory() as session:
        user = session.scalar(
            select(AppUser).where(func.lower(AppUser.email) == email.strip().lower())
        )
        if user is None:
            return None
        password = temporary_password()
        user.password_hash = hash_password(password)
        user.must_change_password = True
        user.failed_logins, user.locked_until, user.is_active = 0, None, True
        user.session_version += 1
        session.commit()
        return password


def _ask_password(tries: int = 3) -> str | None:
    """问密码：不合规或两次不一样就说明原因、再问一次（最多 tries 次）。"""
    for _ in range(tries):
        password = getpass.getpass("Password (8+ characters, letters and numbers): ")
        if problem := password_problem(password):
            print(f"  Not accepted: {problem} Try again.")
            continue
        if password != getpass.getpass("Repeat password: "):
            print("  Not accepted: the passwords do not match. Try again.")
            continue
        return password
    return None


def _ask_and_create_admin() -> int:
    name = ""
    while not name:
        name = input("Name: ").strip()
    email = ""
    while "@" not in email:
        email = input("Email: ").strip().lower()
    password = _ask_password()
    if password is None:
        print("No admin was created. Run the command again.")
        return 1
    if error := create_admin(name, email, password):
        print(f"No admin was created: {error}")
        return 1
    print(f"Admin {email} created. Sign in on the web page with this email.")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Manage CRADLE accounts from the command line."
    )
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("create-admin", help="create the first administrator")
    reset = sub.add_parser("reset-password", help="give a user a temporary password")
    reset.add_argument("email")
    args = parser.parse_args(argv)

    if args.command == "create-admin":
        return _ask_and_create_admin()

    password = reset_password(args.email)
    if password is None:
        print(f"No user with {args.email}.")
        return 1
    print(f"Temporary password: {password}  (they must change it after signing in)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
