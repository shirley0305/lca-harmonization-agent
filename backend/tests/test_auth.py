"""登录、退出、改密码、用户管理和角色权限（NFR-09）：走真正的 cookie 检查。"""

from datetime import timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from app.auth import (
    COOKIE_NAME,
    hash_password,
    make_token,
    now,
    password_problem,
    temporary_password,
)
from app.db import Base, get_session, make_engine
from app.main import app
from app.models import AppUser, AuditLog, UserRole

pytestmark = pytest.mark.real_auth

PASSWORD = "secret123"


@pytest.fixture
def engine():
    engine = make_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    Base.metadata.create_all(engine)
    with Session(engine) as s:
        for name, email, role in [
            ("Ada Admin", "admin@example.com", UserRole.ADMIN),
            ("Rita Researcher", "rita@example.com", UserRole.RESEARCHER),
            ("Rex Reviewer", "rex@example.com", UserRole.REVIEWER),
        ]:
            s.add(
                AppUser(
                    name=name,
                    email=email,
                    role=role,
                    password_hash=hash_password(PASSWORD),
                )
            )
        s.commit()
    yield engine
    engine.dispose()


@pytest.fixture
def client(engine):
    def session_for_tests():
        with Session(engine) as s:
            yield s

    app.dependency_overrides[get_session] = session_for_tests
    yield TestClient(app)
    app.dependency_overrides.clear()


def sign_in(client, email, password=PASSWORD, **extra):
    return client.post(
        "/api/v1/auth/login", json={"email": email, "password": password, **extra}
    )


def user(engine, email) -> AppUser:
    with Session(engine) as s:
        return s.scalar(select(AppUser).where(AppUser.email == email))


# ---------- 登录 / 退出 ----------


def test_everything_except_health_and_login_needs_sign_in(client):
    assert client.get("/api/v1/health").status_code == 200
    r = client.get("/api/v1/projects")
    assert r.status_code == 401
    assert r.json()["code"] == "not_signed_in"
    assert client.get("/api/v1/auth/me").status_code == 401


def test_sign_in_sets_an_http_only_cookie_and_me_says_who(client, engine):
    r = sign_in(client, "  RITA@example.com ")  # 邮箱不分大小写、去空格
    assert r.status_code == 200
    assert r.json()["role"] == "researcher"
    cookie = r.headers["set-cookie"]
    assert (
        COOKIE_NAME in cookie
        and "HttpOnly" in cookie
        and "samesite=lax" in cookie.lower()
    )
    assert "Max-Age" not in cookie  # 没勾 Remember me：关浏览器就没了
    assert client.get("/api/v1/auth/me").json()["name"] == "Rita Researcher"
    assert client.get("/api/v1/projects").status_code == 200
    assert user(engine, "rita@example.com").last_login_at is not None


def test_remember_me_keeps_the_cookie_for_seven_days(client):
    cookie = sign_in(client, "rita@example.com", remember=True).headers["set-cookie"]
    assert "Max-Age=604800" in cookie


def test_wrong_password_and_unknown_email_get_the_same_answer(client):
    a = sign_in(client, "rita@example.com", "wrong")
    b = sign_in(client, "nobody@example.com", "wrong")
    assert a.status_code == b.status_code == 401
    assert (
        a.json()
        == b.json()
        == {"code": "wrong_credentials", "message": "Email or password is incorrect."}
    )


def test_five_wrong_passwords_lock_the_account_for_fifteen_minutes(client, engine):
    for _ in range(5):
        sign_in(client, "rita@example.com", "wrong")
    r = sign_in(client, "rita@example.com")  # 密码对了也不行
    assert r.status_code == 423
    assert r.json()["code"] == "account_locked"
    assert "15 minutes" in r.json()["message"]
    locked = user(engine, "rita@example.com").locked_until
    assert locked is not None


def test_a_lock_ends_after_its_time(client, engine):
    with Session(engine) as s:
        u = s.scalar(select(AppUser).where(AppUser.email == "rita@example.com"))
        u.locked_until = now() - timedelta(minutes=1)
        s.commit()
    assert sign_in(client, "rita@example.com").status_code == 200


def test_logout_removes_the_cookie(client):
    sign_in(client, "rita@example.com")
    assert client.post("/api/v1/auth/logout").status_code == 204
    assert client.get("/api/v1/projects").status_code == 401


def test_forged_or_expired_tokens_are_refused(client, engine):
    client.cookies.set(COOKIE_NAME, "not-a-real-token")
    assert client.get("/api/v1/projects").status_code == 401
    expired = make_token(user(engine, "rita@example.com"), timedelta(seconds=-1))
    client.cookies.set(COOKIE_NAME, expired)
    assert client.get("/api/v1/projects").status_code == 401


def test_sign_ins_are_in_the_audit_log_under_the_users_name(client, engine):
    sign_in(client, "rita@example.com")
    with Session(engine) as s:
        entry = s.scalar(select(AuditLog).where(AuditLog.action == "sign_in"))
        assert entry.actor == "Rita Researcher"


def test_audit_entries_without_an_explicit_actor_use_the_signed_in_user(client, engine):
    # 改密码写审计日志时不传 actor：和审核、改分类等业务操作一样，取登录时记在 session.info 上的姓名
    sign_in(client, "rita@example.com")
    client.post(
        "/api/v1/auth/password",
        json={"current_password": PASSWORD, "new_password": "newpass99"},
    )
    with Session(engine) as s:
        entry = s.scalar(select(AuditLog).where(AuditLog.action == "change_password"))
        assert entry.actor == "Rita Researcher"


# ---------- 改密码 ----------


def test_change_password_checks_the_old_one_and_the_rules(client):
    sign_in(client, "rita@example.com")
    url = "/api/v1/auth/password"
    assert (
        client.post(
            url, json={"current_password": "x", "new_password": "newpass99"}
        ).json()["code"]
        == "wrong_password"
    )
    assert (
        client.post(
            url, json={"current_password": PASSWORD, "new_password": "short1"}
        ).json()["code"]
        == "weak_password"
    )
    assert (
        client.post(
            url, json={"current_password": PASSWORD, "new_password": "onlyletters"}
        ).json()["code"]
        == "weak_password"
    )
    assert (
        client.post(
            url, json={"current_password": PASSWORD, "new_password": PASSWORD}
        ).json()["code"]
        == "same_password"
    )
    assert (
        client.post(
            url, json={"current_password": PASSWORD, "new_password": "newpass99"}
        ).status_code
        == 200
    )
    # 这个浏览器拿到了新通行证，接着能用；新密码能登录，旧的不行
    assert client.get("/api/v1/projects").status_code == 200
    assert sign_in(TestClient(app), "rita@example.com", "newpass99").status_code == 200
    assert sign_in(TestClient(app), "rita@example.com", PASSWORD).status_code == 401


def test_changing_the_password_signs_out_other_browsers(client):
    other = TestClient(app)
    sign_in(other, "rita@example.com")
    sign_in(client, "rita@example.com")
    client.post(
        "/api/v1/auth/password",
        json={"current_password": PASSWORD, "new_password": "newpass99"},
    )
    assert other.get("/api/v1/projects").status_code == 401


def test_password_rules():
    assert password_problem("abc12") == "Use at least 8 characters."
    assert password_problem("abcdefgh") == "Use both letters and numbers."
    assert password_problem("abcdefg1") is None
    pw = temporary_password()
    assert len(pw) == 12 and password_problem(pw) is None


# ---------- 用户管理（管理员） ----------


def test_admin_adds_a_user_who_must_change_the_temporary_password(client, engine):
    sign_in(client, "admin@example.com")
    r = client.post(
        "/api/v1/users",
        json={"name": "Nina New", "email": "Nina@Example.com", "role": "reviewer"},
    )
    assert r.status_code == 201
    temp = r.json()["temporary_password"]
    assert r.json()["user"]["email"] == "nina@example.com"
    assert r.json()["user"]["must_change_password"] is True
    assert user(engine, "nina@example.com").password_hash != temp  # 只存哈希

    nina = TestClient(app)
    assert sign_in(nina, "nina@example.com", temp).status_code == 200
    blocked = nina.get("/api/v1/projects")
    assert blocked.status_code == 403
    assert blocked.json()["code"] == "password_change_required"
    assert nina.get("/api/v1/auth/me").json()["must_change_password"] is True
    nina.post(
        "/api/v1/auth/password",
        json={"current_password": temp, "new_password": "ninapass1"},
    )
    assert nina.get("/api/v1/projects").status_code == 200


def test_the_same_email_cannot_be_added_twice(client):
    sign_in(client, "admin@example.com")
    r = client.post(
        "/api/v1/users", json={"name": "Again", "email": "RITA@example.com"}
    )
    assert r.status_code == 409
    assert r.json()["code"] == "email_taken"


def test_admin_lists_users_changes_roles_and_disables(client, engine):
    sign_in(client, "admin@example.com")
    users = client.get("/api/v1/users").json()
    assert [u["name"] for u in users] == [
        "Ada Admin",
        "Rex Reviewer",
        "Rita Researcher",
    ]
    rita_id = user(engine, "rita@example.com").id

    rita = TestClient(app)
    sign_in(rita, "rita@example.com")
    r = client.patch(
        f"/api/v1/users/{rita_id}", json={"role": "reviewer", "is_active": False}
    )
    assert r.json()["role"] == "reviewer" and r.json()["is_active"] is False
    assert rita.get("/api/v1/projects").status_code == 401  # 停用：已登录的也马上失效
    r = sign_in(TestClient(app), "rita@example.com")
    assert r.status_code == 403 and r.json()["code"] == "account_disabled"


def test_admin_cannot_lock_themselves_out(client, engine):
    sign_in(client, "admin@example.com")
    admin_id = user(engine, "admin@example.com").id
    for body in ({"is_active": False}, {"role": "researcher"}):
        r = client.patch(f"/api/v1/users/{admin_id}", json=body)
        assert r.status_code == 400
        assert r.json()["code"] == "cannot_change_self"


def test_reset_password_unlocks_and_gives_a_new_temporary_password(client, engine):
    for _ in range(5):
        sign_in(TestClient(app), "rita@example.com", "wrong")
    sign_in(client, "admin@example.com")
    rita_id = user(engine, "rita@example.com").id
    temp = client.post(f"/api/v1/users/{rita_id}/reset-password").json()[
        "temporary_password"
    ]
    r = sign_in(TestClient(app), "rita@example.com", temp)
    assert r.status_code == 200
    assert r.json()["must_change_password"] is True


def test_only_admins_manage_users(client):
    sign_in(client, "rita@example.com")
    r = client.get("/api/v1/users")
    assert r.status_code == 403
    assert r.json()["code"] == "not_allowed"
    assert (
        client.post(
            "/api/v1/users", json={"name": "X", "email": "x@example.com"}
        ).status_code
        == 403
    )


# ---------- 审核人能做和不能做的 ----------


def test_reviewers_read_and_review_but_cannot_change_the_study_data(client):
    sign_in(client, "rita@example.com")
    project = client.post("/api/v1/projects", json={"name": "Services"}).json()
    dp = client.post(
        f"/api/v1/projects/{project['id']}/datapoints", json={"name": "C1"}
    ).json()

    rex = TestClient(app)
    sign_in(rex, "rex@example.com")
    assert rex.get("/api/v1/projects").status_code == 200
    assert rex.get(f"/api/v1/datapoints/{dp['id']}/mappings").status_code == 200
    # 审核接口对审核人开放（这里只看“没被权限挡住”：空列表本身不合法，返回 422）
    assert (
        rex.post(
            f"/api/v1/datapoints/{dp['id']}/mappings/confirm", json={"mapping_ids": []}
        ).status_code
        != 403
    )
    refused = [
        rex.post("/api/v1/projects", json={"name": "Mine"}),
        rex.post(f"/api/v1/projects/{project['id']}/datapoints", json={"name": "C2"}),
        rex.put(f"/api/v1/datapoints/{dp['id']}/goal-scope", json={}),
        rex.post(f"/api/v1/datapoints/{dp['id']}/runs", json={"kind": "classify"}),
        rex.patch("/api/v1/activities/1", json={"category": "Waste"}),
        rex.post("/api/v1/files/preview", files={"file": ("a.csv", b"a,b\n1,2\n")}),
        rex.delete(f"/api/v1/datapoints/{dp['id']}/files/1"),
    ]
    for r in refused:
        assert r.status_code == 403, r.text
        assert r.json()["code"] == "not_allowed"


# ---------- 命令行：第一个管理员、管理员忘记密码 ----------


def test_command_line_creates_the_first_admin_and_resets_a_password(engine):
    from app.users import create_admin, reset_password

    def factory():
        return Session(engine)

    assert (
        create_admin("Boss", "Boss@Example.com", "short", factory)
        == "Use at least 8 characters."
    )
    assert create_admin("Boss", "boss@example.com", "bosspass1", factory) == ""
    assert create_admin("Boss", "boss@example.com", "bosspass1", factory).startswith(
        "There is already"
    )
    assert user(engine, "boss@example.com").role == UserRole.ADMIN

    temp = reset_password("boss@example.com", factory)
    assert temp is not None and user(engine, "boss@example.com").must_change_password
    assert reset_password("nobody@example.com", factory) is None


def test_command_line_asks_again_when_the_password_is_not_accepted(monkeypatch, capsys):
    from app import users

    answers = iter(["12345678", "boss2026", "boss2026"])
    monkeypatch.setattr(users.getpass, "getpass", lambda prompt="": next(answers))
    assert users._ask_password() == "boss2026"
    assert (
        "Not accepted: Use both letters and numbers. Try again."
        in capsys.readouterr().out
    )

    monkeypatch.setattr(users.getpass, "getpass", lambda prompt="": "short")
    assert users._ask_password(tries=2) is None


# ---------- 注册 ----------


def test_sign_up_creates_a_researcher_and_signs_them_in(client, engine):
    assert client.get("/api/v1/auth/options").json() == {"allow_sign_up": True}
    r = client.post(
        "/api/v1/auth/signup",
        json={
            "name": " Nina New ",
            "email": "Nina@Example.com",
            "password": "ninapass1",
        },
    )
    assert r.status_code == 201, r.text
    assert r.json()["role"] == "researcher" and r.json()["name"] == "Nina New"
    assert COOKIE_NAME in r.cookies
    assert client.get("/api/v1/auth/me").json()["email"] == "nina@example.com"
    with Session(engine) as s:
        log = s.scalar(select(AuditLog).where(AuditLog.action == "sign_up"))
        assert log.actor == "Nina New"


def test_sign_up_refuses_a_taken_email_a_weak_password_and_when_closed(
    client, monkeypatch
):
    def sign_up(email, password="ninapass1"):
        return client.post(
            "/api/v1/auth/signup",
            json={"name": "Nina", "email": email, "password": password},
        )

    assert sign_up("RITA@example.com").json()["code"] == "email_taken"
    assert sign_up("nina@example.com", "12345678").json()["code"] == "weak_password"
    assert sign_up("not-an-email").status_code == 422
    monkeypatch.setenv("ALLOW_SIGN_UP", "0")
    assert client.get("/api/v1/auth/options").json() == {"allow_sign_up": False}
    r = sign_up("nina@example.com")
    assert r.status_code == 403 and r.json()["code"] == "sign_up_closed"


# ---------- 忘记密码 ----------


def reset_link(client, monkeypatch, email):
    """请求重置链接，返回“发出去”的链接里的 token（测试里不真发邮件）。"""
    sent = []
    monkeypatch.setattr(
        "app.api.auth.send_reset_link", lambda to, name, link: sent.append(link)
    )
    r = client.post("/api/v1/auth/forgot", json={"email": email})
    assert r.status_code == 202
    return sent[0].split("?reset=")[1] if sent else None


def test_forgot_password_sends_a_link_that_resets_the_password_once(
    client, engine, monkeypatch
):
    sign_in(client, "rita@example.com")
    other_browser = TestClient(app)
    other_browser.cookies.update(client.cookies)

    token = reset_link(client, monkeypatch, "Rita@Example.com")
    assert token
    r = client.post("/api/v1/auth/reset/check", json={"token": token})
    assert r.json() == {"email": "rita@example.com"}

    r = client.post(
        "/api/v1/auth/reset", json={"token": token, "new_password": "12345678"}
    )
    assert r.json()["code"] == "weak_password"
    r = client.post(
        "/api/v1/auth/reset", json={"token": token, "new_password": "ritanew22"}
    )
    assert r.status_code == 200, r.text
    assert sign_in(TestClient(app), "rita@example.com", "ritanew22").status_code == 200
    assert other_browser.get("/api/v1/auth/me").status_code == 401  # 旧登录失效

    # 用过一次就失效
    r = client.post("/api/v1/auth/reset/check", json={"token": token})
    assert r.status_code == 400 and r.json()["code"] == "reset_link_invalid"


def test_forgot_password_answers_the_same_for_unknown_emails_and_rejects_bad_links(
    client, monkeypatch
):
    assert reset_link(client, monkeypatch, "nobody@example.com") is None
    for token in ["nonsense", reset_link(client, monkeypatch, "rex@example.com") + "x"]:
        r = client.post("/api/v1/auth/reset/check", json={"token": token})
        assert r.json()["code"] == "reset_link_invalid"


def test_reset_links_expire_after_30_minutes(client, monkeypatch):
    import time as real_time

    token = reset_link(client, monkeypatch, "rex@example.com")
    later = real_time.time() + 31 * 60
    monkeypatch.setattr("itsdangerous.timed.time.time", lambda: later)
    r = client.post("/api/v1/auth/reset/check", json={"token": token})
    assert r.json()["code"] == "reset_link_invalid"


def test_without_smtp_the_reset_link_is_printed_for_the_developer(monkeypatch, caplog):
    from app import mail

    monkeypatch.delenv("SMTP_HOST", raising=False)
    monkeypatch.setattr(mail, "load_dotenv", lambda: None)
    with caplog.at_level("WARNING", logger="uvicorn.error"):
        mail.send_reset_link("rita@example.com", "Rita", "http://x/?reset=abc")
    assert "http://x/?reset=abc" in caplog.text


def test_with_smtp_the_reset_link_is_emailed(monkeypatch):
    from app import mail

    sent = {}

    class FakeSMTP:
        def __init__(self, host, port, timeout):
            sent["server"] = (host, port)

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def starttls(self):
            pass

        def login(self, user, password):
            sent["login"] = user

        def send_message(self, message):
            sent["to"], sent["body"] = message["To"], message.get_content()

    monkeypatch.setattr(mail, "load_dotenv", lambda: None)
    monkeypatch.setattr(mail.smtplib, "SMTP", FakeSMTP)
    for k, v in {
        "SMTP_HOST": "smtp.example.com",
        "SMTP_USER": "me@example.com",
    }.items():
        monkeypatch.setenv(k, v)
    mail.send_reset_link("rita@example.com", "Rita", "http://x/?reset=abc")
    assert sent["server"] == ("smtp.example.com", 587)
    assert sent["login"] == "me@example.com" and sent["to"] == "rita@example.com"
    assert "http://x/?reset=abc" in sent["body"]
