# ruff: noqa: F811  — client / engine 是从 test_api_results 借来的 pytest fixture
"""删除一份研究（12/15）：只有管理员、要输入名称确认、全部数据一起删、写审计日志、别的研究不受影响。"""

from conftest import TEST_USER
from sqlalchemy import func, select
from sqlalchemy.orm import Session
from test_api_results import build, client, engine  # noqa: F401

from app.auth import current_user
from app.main import app
from app.models import (
    Activity,
    AuditLog,
    Datapoint,
    EfMapping,
    EmissionFactor,
    LifeCycleStage,
    Process,
    SourceFile,
    UserRole,
)


def as_admin():
    admin = type(TEST_USER)(
        **{**vars(TEST_USER), "role": UserRole.ADMIN, "name": "admin"}
    )
    app.dependency_overrides[current_user] = lambda: admin


def count(s, model, **where):
    q = select(func.count()).select_from(model)
    for k, v in where.items():
        q = q.where(getattr(model, k) == v)
    return s.scalar(q)


def test_an_admin_deletes_a_study_and_all_its_data(client, engine):
    dp = build(engine)
    with Session(engine) as s:  # 另一份研究：删 dp 时不能被波及
        keep = Datapoint(project_id=s.get(Datapoint, dp).project_id, name="Keep")
        keep.stages = [LifeCycleStage(name="Operations", seq=1)]
        s.add(keep)
        s.commit()
        other = keep.id
        factors = count(s, EmissionFactor)
        assert count(s, Activity, datapoint_id=dp) > 0
        assert s.scalar(select(func.count()).select_from(EfMapping)) > 0
    as_admin()
    r = client.request(
        "DELETE", f"/api/v1/datapoints/{dp}", json={"confirm_name": "D1"}
    )
    assert r.status_code == 200, r.text
    assert r.json()["activities_deleted"] > 0
    with Session(engine) as s:
        assert s.get(Datapoint, dp) is None
        for model in (Activity, LifeCycleStage, Process, SourceFile):
            assert count(s, model, datapoint_id=dp) == 0
        assert count(s, LifeCycleStage, datapoint_id=other) == 1  # 另一份研究不受影响
        assert count(s, EmissionFactor) == factors  # 因子库不动
        log = s.scalars(select(AuditLog).where(AuditLog.action == "delete")).one()
        assert log.entity_id == dp and log.before["name"] == "D1"
        assert log.before["activities"] == r.json()["activities_deleted"]


def test_deleting_needs_an_admin_and_the_exact_name(client, engine):
    dp = build(engine)
    r = client.request(
        "DELETE", f"/api/v1/datapoints/{dp}", json={"confirm_name": "D1"}
    )
    assert r.status_code == 403  # 默认的测试用户是研究员
    as_admin()
    r = client.request(
        "DELETE", f"/api/v1/datapoints/{dp}", json={"confirm_name": "d1"}
    )
    assert r.status_code == 422 and r.json()["code"] == "name_mismatch"
    r = client.request("DELETE", "/api/v1/datapoints/9999", json={"confirm_name": "D1"})
    assert r.status_code == 404
    with Session(engine) as s:
        assert s.get(Datapoint, dp) is not None
