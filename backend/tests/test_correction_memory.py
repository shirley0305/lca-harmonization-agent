"""测试纠错记忆（S2，FR-18）：怎么记、怎么查、怎么在匹配里用，以及查看 / 删除接口。

FR-18 验收标准：纠正之后，同一条活动重新运行时，纠正的因子排第一（test_fr18_... 走完整个接口流程）。
样例因子库里电力有 3 个因子：E00001（ecoinvent）、S0001（SEFR）、L001（文献）。
"""

# ruff: noqa: F811
# ↑ 测试环境 client 写在 test_api_mappings.py，导入后 pytest 按参数名交给下面的测试

from types import SimpleNamespace

from conftest import TEST_USER
from sqlalchemy import select
from test_agent_match_graph import (  # noqa: F401
    add_datapoint,
    pick_first,
    rank_calls,
    session,
)
from test_api_inventory import new_datapoint, upload
from test_api_mappings import client  # noqa: F401

from app.agent.llm import FakeLLM, LLMError
from app.agent.match import EXPAND_PROMPT
from app.agent.match_graph import run_matching
from app.agent.memory import (
    MEMORY_CONFIDENCE,
    load_memories,
    normalize,
    recall,
    remember,
    similarity,
)
from app.auth import current_user
from app.main import app
from app.models import (
    Activity,
    CorrectionMemory,
    EfMapping,
    EmissionFactor,
    MappingStatus,
    UserRole,
)

# ---------- 规范化和相似度 ----------


def test_names_are_normalised_so_small_spelling_differences_match():
    assert normalize("Laptops (for staff)") == normalize("laptop staff")
    assert normalize("Electricity - Office") == "electricity office"


def test_similarity_is_the_share_of_common_words():
    assert similarity("electricity office", "electricity office") == 1
    assert similarity("electricity office", "electricity laptop") == 1 / 3
    assert similarity("", "electricity") == 0


# ---------- 什么时候记 ----------


def factor_id(session, code):
    return session.scalars(
        select(EmissionFactor.id).where(EmissionFactor.code == code)
    ).one()


def decided(session, dp, chosen_code, changed):
    """模拟审核接口做完决定后的映射（审核接口会调用 remember）。"""
    activity = session.scalars(
        select(Activity).where(Activity.datapoint_id == dp)
    ).first()
    mapping = EfMapping(
        activity_id=activity.id,
        chosen_factor_id=factor_id(session, chosen_code) if chosen_code else None,
        status=MappingStatus.APPROVED,
        changed_from_agent=changed,
    )
    session.add(mapping)
    session.flush()
    return mapping


def test_accepting_the_agent_is_remembered_too_and_a_correction_replaces_it(session):
    # FR-19：直接接受 Agent 的第 1 名也记，同样的活动以后得到同一个已审核的因子
    dp = add_datapoint(session, [("Electricity (office)", "kWh")])
    accepted = remember(session, decided(session, dp, "E00001", changed=False))
    assert accepted.factor_id == factor_id(session, "E00001")
    assert len(session.scalars(select(CorrectionMemory)).all()) == 1

    dp2 = add_datapoint(session, [("Electricity (office)", "kWh")])
    memory = remember(session, decided(session, dp2, "S0001", changed=True))
    assert memory.id == accepted.id  # 同一条记忆，改成最新的决定
    assert memory.factor_id == factor_id(session, "S0001")
    assert (memory.activity_name, memory.unit, memory.times_used) == (
        "Electricity (office)",
        "kWh",
        1,
    )
    assert memory.updated_by == "researcher"


def test_choosing_the_same_factor_again_counts_and_a_new_choice_replaces_it(session):
    def correct(code, changed=True):
        dp = add_datapoint(session, [("Electricity (office)", "kWh")])
        return remember(session, decided(session, dp, code, changed))

    correct("S0001")
    # 下一份研究：Agent 已经按记忆把 S0001 放第 1，研究员接受（不算改了 Agent）→ 次数 +1
    assert correct("S0001", changed=False).times_used == 2
    # 研究员改了主意：以最新一次为准，次数重新算
    latest = correct("L001")
    assert latest.factor_id == factor_id(session, "L001") and latest.times_used == 1
    assert len(session.scalars(select(CorrectionMemory)).all()) == 1


def test_no_suitable_factor_and_other_units_are_kept_apart(session):
    dp = add_datapoint(session, [("Electricity (office)", "kWh")])
    assert remember(session, decided(session, dp, None, changed=True)) is None
    dp2 = add_datapoint(session, [("Electricity (office)", "MJ")])
    remember(session, decided(session, dp2, "E00001", changed=True))
    dp3 = add_datapoint(session, [("Electricity (office)", "kWh")])
    remember(session, decided(session, dp3, "S0001", changed=True))
    units = sorted(m.unit for m in session.scalars(select(CorrectionMemory)))
    assert units == ["MJ", "kWh"]  # 同名不同单位是两条记忆


# ---------- 怎么查 ----------


def test_recall_finds_the_same_activity_and_similar_ones_with_the_same_unit(session):
    for name, unit, code in [
        ("Electricity (office)", "kWh", "S0001"),
        ("Electricity office lighting", "kWh", "L001"),
        ("Electricity office", "MJ", "E00001"),  # 单位不同：不算
        ("Tap water", "kg", "E00002"),  # 不相似
    ]:
        dp = add_datapoint(session, [(name, unit)])
        remember(session, decided(session, dp, code, changed=True))
    memories = load_memories(session)

    found = recall("electricity, office", "kWh", memories)
    assert found.exact.factor.code == "S0001"
    assert [m.factor.code for m in found.similar] == ["L001"]  # 重合 2/3

    nothing = recall("Diesel for vans", "L", memories)
    assert nothing.exact is None and nothing.similar == ()


# ---------- 匹配流水线里怎么用 ----------


def remember_choice(session, name, unit, code):
    dp = add_datapoint(session, [(name, unit)])
    remember(session, decided(session, dp, code, changed=True))


def suggestions(session, dp):
    mapping = session.scalars(
        select(EfMapping).join(Activity).where(Activity.datapoint_id == dp)
    ).one()
    return mapping, [(s.factor_id, s.confidence, s.reason) for s in mapping.suggestions]


def test_a_remembered_factor_is_ranked_first_and_the_llm_picks_move_down(session):
    remember_choice(session, "Electricity (laptop)", "kWh", "L001")
    dp = add_datapoint(session, [("Electricity (laptop)", "kWh")])
    # LLM 选 C01、C02；记忆里的 L001 排在候选最前面，所以 C01 就是它 → 去重后剩 C02 顺延到第 2
    run_matching(session, dp, FakeLLM(pick_first))

    mapping, picks = suggestions(session, dp)
    l001 = factor_id(session, "L001")
    assert mapping.chosen_factor_id == l001
    assert picks[0][:2] == (l001, MEMORY_CONFIDENCE)
    assert "earlier review" in picks[0][2] and "once" in picks[0][2]
    assert [p[2] for p in picks[1:]] == ["pick 2"]


def test_the_memory_still_gives_a_suggestion_when_the_llm_fails(session):
    remember_choice(session, "Electricity (laptop)", "kWh", "S0001")
    dp = add_datapoint(session, [("Electricity (laptop)", "kWh")])

    def broken(system, user):
        if system == EXPAND_PROMPT:
            return {"results": []}
        raise LLMError("timeout")

    result = run_matching(session, dp, FakeLLM(broken))
    assert result.no_suggestion == 0 and result.suggested == 1
    _, picks = suggestions(session, dp)
    assert [p[0] for p in picks] == [factor_id(session, "S0001")]


def test_similar_corrections_are_examples_in_the_prompt_and_always_candidates(session):
    remember_choice(session, "Tap water office", "kg", "E00002")
    dp = add_datapoint(session, [("Tap water kitchen office", "kg")])
    llm = FakeLLM(pick_first)
    run_matching(session, dp, llm)

    (prompt,) = rank_calls(llm)
    assert "PAST CORRECTIONS" in prompt
    # 例子指向候选编号；记忆里的因子排在候选最前面
    assert '"Tap water office" (kg) -> C01' in prompt
    assert (
        prompt.split("CANDIDATES")[1]
        .splitlines()[1]
        .startswith("C01 | tap water production (synthetic)")
    )
    # 相似的不是原题：仍由 LLM 决定，置信度用 LLM 给的
    _, picks = suggestions(session, dp)
    assert picks[0][1] != MEMORY_CONFIDENCE


def test_without_memories_the_prompt_is_unchanged(session):
    dp = add_datapoint(session, [("Electricity (laptop)", "kWh")])
    llm = FakeLLM(pick_first)
    run_matching(session, dp, llm)
    assert "PAST CORRECTIONS" not in rank_calls(llm)[0]


# ---------- 接口：FR-18 验收 + 查看 / 删除 ----------


def match(client, dp):
    r = client.post(f"/api/v1/datapoints/{dp}/runs", json={"kind": "match"})
    assert r.status_code == 202, r.text
    names = {
        a["id"]: a["name"]
        for a in client.get(f"/api/v1/datapoints/{dp}/activities").json()
    }
    rows = client.get(f"/api/v1/datapoints/{dp}/mappings").json()
    return {names[m["activity_id"]]: m for m in rows}


def test_fr18_after_a_correction_a_rerun_returns_the_corrected_factor_first(client):
    dp = new_datapoint(client)
    upload(client, dp)
    electricity = match(client, dp)["Electricity (laptop)"]
    agent_first = electricity["chosen"]["id"]
    other = next(
        f
        for f in client.get("/api/v1/factors?q=electricity").json()
        if f["id"] != agent_first
    )
    r = client.patch(
        f"/api/v1/mappings/{electricity['id']}",
        json={"action": "choose", "factor_id": other["id"]},
    )
    assert r.status_code == 200 and r.json()["changed_from_agent"] is True

    (memory,) = client.get("/api/v1/correction-memory").json()
    assert memory["activity_name"] == "Electricity (laptop)"
    assert memory["factor"]["id"] == other["id"] and memory["updated_at"].endswith("Z")

    # 另一份研究导入同样的文件：电力的第 1 名就是研究员纠正的因子
    dp2 = new_datapoint(client)
    upload(client, dp2)
    again = match(client, dp2)["Electricity (laptop)"]
    assert again["chosen"]["id"] == other["id"]
    assert again["suggestions"][0]["confidence"] == MEMORY_CONFIDENCE
    assert "earlier review" in again["suggestions"][0]["reason"]
    # 接受它：不算改了 Agent，但记忆的次数 +1
    client.patch(f"/api/v1/mappings/{again['id']}", json={"action": "accept"})
    (memory,) = client.get("/api/v1/correction-memory").json()
    assert memory["times_used"] == 2


def test_a_wrong_memory_can_be_deleted_but_not_by_a_reviewer(client):
    dp = new_datapoint(client)
    upload(client, dp)
    electricity = match(client, dp)["Electricity (laptop)"]
    other = next(
        f
        for f in client.get("/api/v1/factors?q=electricity").json()
        if f["id"] != electricity["chosen"]["id"]
    )
    client.patch(
        f"/api/v1/mappings/{electricity['id']}",
        json={"action": "choose", "factor_id": other["id"]},
    )
    (memory,) = client.get("/api/v1/correction-memory").json()

    app.dependency_overrides[current_user] = lambda: SimpleNamespace(
        id=None,
        name="rex",
        email="rex@example.com",
        role=UserRole.REVIEWER,
        must_change_password=False,
    )
    assert client.get("/api/v1/correction-memory").status_code == 200
    assert client.delete(f"/api/v1/correction-memory/{memory['id']}").status_code == 403
    app.dependency_overrides[current_user] = lambda: TEST_USER  # 换回研究员

    assert client.delete(f"/api/v1/correction-memory/{memory['id']}").status_code == 204
    assert client.get("/api/v1/correction-memory").json() == []
    missing = client.delete(f"/api/v1/correction-memory/{memory['id']}")
    assert missing.status_code == 404 and missing.json()["code"] == "memory_not_found"
