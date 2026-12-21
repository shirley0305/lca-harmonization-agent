# ruff: noqa: F811  — client / engine 是从 test_api_results 借来的 pytest fixture
"""测试 Dashboard（M7，FR-32）。

FR-32 验收：每个 datapoint 在 Dashboard 上的数字和它自己页面上的一致。所以测试直接拿同一个
datapoint 去调各页面的接口（结果页、审核页、datapoint 列表），逐项比。
数据集复用 #11 结果计算的手算数据集（9 条活动：6 条已接受、1 条待审、1 条没有合适因子、1 条没匹配）。
"""

from sqlalchemy.orm import Session
from test_api_results import HAND_GWP, REFERENCE, build, client, engine  # noqa: F401

from app.models import Datapoint, Project


def dashboard(client):
    r = client.get("/api/v1/dashboard")
    assert r.status_code == 200
    return {row["datapoint_id"]: row for row in r.json()}


def test_figures_equal_those_on_the_datapoints_own_pages(client, engine):
    dp = build(engine)
    row = dashboard(client)[dp]

    # ④ 结果页：默认指标（第一个）的每功能单位和覆盖率
    results = client.get(f"/api/v1/datapoints/{dp}/results").json()
    first = results["categories"][0]
    h = row["headline"]
    assert h["code"] == first["code"] == "gwp100"
    assert h["per_fu"] == first["per_fu"]
    assert abs(h["per_fu"] - HAND_GWP / REFERENCE) < 1e-9  # 也和手算一致
    assert (h["flows"], h["counted"]) == (
        first["coverage"]["flows"],
        first["coverage"]["with_value"],
    )
    assert h["reference_unit"] == "m2*man-day"

    # ③ 审核页：待审 / 已审核的条数
    mappings = client.get(f"/api/v1/datapoints/{dp}/mappings").json()
    to_review = sum(m["status"] == "suggested" for m in mappings)
    # 12/16：Overview 的 Inventory 卡片用它
    assert 0 <= row["classified"] <= row["activities"]
    assert (row["to_review"], row["reviewed"], row["matched"]) == (
        to_review,
        len(mappings) - to_review,
        len(mappings),
    )

    # ② 清单：活动条数、导入的文件
    activities = client.get(f"/api/v1/datapoints/{dp}/activities").json()
    files = client.get(f"/api/v1/datapoints/{dp}/files").json()
    assert (row["activities"], row["files"]) == (len(activities), len(files))

    # ① Goal & Scope：和 datapoint 列表里的“已设置”一致
    listed = client.get(f"/api/v1/projects/{row['project_id']}/datapoints").json()
    assert row["goal_scope_complete"] == next(
        d["goal_scope_complete"] for d in listed if d["id"] == dp
    )
    # 还有 1 条活动没匹配 → 下一步是匹配因子
    assert row["next_step"] == "match"


def test_next_step_follows_the_four_phases(client, engine):
    with Session(engine) as s:
        p = Project(name="Q")
        s.add_all(
            [
                Datapoint(project=p, name="empty"),
                Datapoint(
                    project=p,
                    name="scoped",
                    functional_unit="1 unit",
                    reference_amount=1,
                    reference_unit="unit",
                ),
            ]
        )
        s.commit()
    rows = {r["datapoint_name"]: r for r in dashboard(client).values()}
    # 12/21：还没有活动 → 先导入（Matrix 会把阶段等填进 Goal & Scope）
    assert rows["empty"]["next_step"] == "upload"
    assert rows["empty"]["headline"] is None
    assert rows["scoped"]["next_step"] == "upload"
    assert rows["empty"]["activities"] == 0 and rows["empty"]["files"] == 0


def test_after_importing_an_unscoped_study_points_to_goal_and_scope(client, engine):
    # 12/21：先导入了文件、Goal & Scope 还没设完（没选指标等）→ 下一步回 Goal & Scope 检查
    from app.models import Activity

    with Session(engine) as s:
        dp = Datapoint(project=Project(name="R"), name="imported first")
        s.add(dp)
        s.flush()
        s.add(
            Activity(
                datapoint_id=dp.id,
                raw_name="Diesel",
                name_scrubbed="Diesel",
                quantity=1,
                unit="l",
            )
        )
        s.commit()
    rows = {r["datapoint_name"]: r for r in dashboard(client).values()}
    assert rows["imported first"]["next_step"] == "goal_scope"


def test_a_fully_reviewed_datapoint_points_to_results(client, engine):
    dp = build(engine)
    with Session(engine) as s:
        from sqlalchemy import select

        from app.models import Activity, EfMapping, MappingStatus

        for a in s.scalars(select(Activity).where(Activity.datapoint_id == dp)):
            if a.mapping is None:
                s.add(
                    EfMapping(
                        activity_id=a.id,
                        status=MappingStatus.REJECTED,
                        no_suitable_factor=True,
                    )
                )
            elif a.mapping.status == MappingStatus.SUGGESTED:
                a.mapping.status = MappingStatus.APPROVED
        s.commit()
    row = dashboard(client)[dp]
    assert (row["to_review"], row["reviewed"], row["activities"]) == (0, 9, 9)
    assert row["next_step"] == "results"


def test_without_gwp_the_headline_falls_back_to_the_first_category(client, engine):
    # #21 要 GWP；Goal & Scope 没选 GWP100 时才用第一个指标（这里是 CED）
    dp = build(engine)
    with Session(engine) as s:
        d = s.get(Datapoint, dp)
        d.impact_categories = [c for c in d.impact_categories if c.code != "gwp100"]
        s.commit()
    first = client.get(f"/api/v1/datapoints/{dp}/results").json()["categories"][0]
    h = dashboard(client)[dp]["headline"]
    assert (
        (h["code"], h["per_fu"])
        == ("ced_total", first["per_fu"])
        == (first["code"], first["per_fu"])
    )


def test_empty_dashboard(client):
    assert client.get("/api/v1/dashboard").json() == []
