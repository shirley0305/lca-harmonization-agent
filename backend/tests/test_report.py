"""报告草稿的 LangGraph 图（12/21）：假 LLM + 内存 checkpoint，不调真模型、不碰文件。"""

import json
import re

import pytest
from langgraph.checkpoint.memory import InMemorySaver
from sqlalchemy.orm import Session
from test_api_results import build, engine  # noqa: F401

from app.agent import report
from app.agent.grounding import numbers
from app.agent.llm import FakeLLM, LLMError
from app.lcia import calculate
from app.models import Datapoint


def first_number(user: str) -> str:
    """DATA 里第一个够大的数（≥ 21，核对时不会被当成“小整数不查”）。"""
    data = user.split("DATA:\n", 1)[1].split("\n\nYour previous draft", 1)[0]
    return next(
        (f"{n:g}" for n in numbers(data) if abs(n) > 20 and not 1900 <= n <= 2100),
        "small",
    )


def section_number(user: str) -> str:
    """editor 看到的 SECTIONS 里第一个够大的数（假 editor 用它写摘要）。"""
    return next(
        (f"{n:g}" for n in numbers(user) if abs(n) > 20 and not 1900 <= n <= 2100),
        "small",
    )


def fake(plan=None, write=None, edit=None):
    """planner、writer、editor 用不同的系统提示词：按提示词分开回答。"""

    def answer(system: str, user: str) -> dict:
        if system == report.EDIT_PROMPT:
            if isinstance(edit, Exception):
                raise edit
            if edit is not None:
                return edit(user)
            return {"summary": f"In short: {section_number(user)}.", "notes": []}
        if system == report.PLAN_PROMPT:
            if isinstance(plan, Exception):
                raise plan
            return plan if plan is not None else {"sections": [
                {"title": "Results", "brief": "Totals.", "sources": ["hotspots", "nope"]},
                {"title": "Limitations", "brief": "Gaps.", "sources": ["completeness"]},
            ]}  # fmt: skip
        title = re.search(r"SECTION: (.*)", user).group(1)
        if write is not None:
            return write(title, user)
        return {"paragraphs": [f"{title}: the value is {first_number(user)}."]}

    return FakeLLM(answer)


@pytest.fixture
def dp(engine):  # noqa: F811
    return build(engine)


def graph_for(engine, llm, saver=None):  # noqa: F811
    return report.build_graph(llm, lambda: Session(engine), saver or InMemorySaver())


def test_plan_pauses_for_review_then_writes_the_approved_outline(engine, dp):  # noqa: F811
    g = graph_for(engine, fake())
    report.start(g, dp)
    s = report.snapshot(g, dp, running=False)
    assert s["status"] == "review"
    assert s["planned_by"] == "planner"
    # 不认识的来源（nope）被去掉
    assert s["outline"][0] == {
        "title": "Results",
        "brief": "Totals.",
        "sources": ["hotspots"],
    }
    assert s["sections"] == []

    # 研究员改了标题、加了一节
    edited = [
        {"title": "Main results", "brief": "Totals.", "sources": ["hotspots"]},
        s["outline"][1],
        {"title": "Factors", "brief": "Review.", "sources": ["review_status"]},
    ]
    report.approve(g, dp, edited)
    s = report.snapshot(g, dp, running=False)
    assert s["status"] == "done"
    assert [x["title"] for x in s["sections"]] == [
        "Main results",
        "Limitations",
        "Factors",
    ]
    assert all(
        x["text"] and x["flags"] == [] and x["error"] is None for x in s["sections"]
    )
    assert s["written"] == 3


def test_default_outline_when_the_planner_fails(engine, dp):  # noqa: F811
    for bad in (LLMError("down"), {"sections": "not a list"}):
        g = graph_for(engine, fake(plan=bad))
        report.start(g, dp)
        s = report.snapshot(g, dp, running=False)
        assert s["planned_by"] == "default"
        assert [x["title"] for x in s["outline"]] == [
            x["title"] for x in report.DEFAULT_OUTLINE
        ]


def test_checker_sends_invented_numbers_back_to_the_writer(engine, dp):  # noqa: F811
    tries: dict[str, int] = {}

    def write(title, user):
        tries[title] = tries.get(title, 0) + 1
        if "not in DATA (987654)" in user:  # 第二次：checker 的反馈里点了名
            return {"paragraphs": [f"{title} is {first_number(user)}."]}
        return {"paragraphs": [f"{title} is 987654."]}

    g = graph_for(engine, fake(write=write))
    report.start(g, dp)
    report.approve(g, dp, report.snapshot(g, dp, False)["outline"])
    sections = report.snapshot(g, dp, False)["sections"]
    assert all(x["flags"] == [] and x["rewritten"] for x in sections)
    assert set(tries.values()) == {2}


def test_numbers_still_invented_after_the_rewrite_are_flagged(engine, dp):  # noqa: F811
    g = graph_for(engine, fake(write=lambda t, u: {"paragraphs": ["It is 987654."]}))
    report.start(g, dp)
    report.approve(g, dp, report.snapshot(g, dp, False)["outline"])
    assert all(
        x["flags"] == [987654.0] for x in report.snapshot(g, dp, False)["sections"]
    )


def test_a_failing_writer_only_loses_its_own_section(engine, dp):  # noqa: F811
    def write(title, user):
        if title == "Limitations":
            raise LLMError("timeout")
        return {"paragraphs": [f"{title}: {first_number(user)}."]}

    g = graph_for(engine, fake(write=write))
    report.start(g, dp)
    report.approve(g, dp, report.snapshot(g, dp, False)["outline"])
    by = {x["title"]: x for x in report.snapshot(g, dp, False)["sections"]}
    assert by["Limitations"]["error"] == "timeout" and by["Limitations"]["text"] == ""
    assert by["Results"]["error"] is None and by["Results"]["text"]


def test_a_new_graph_continues_from_the_checkpoint(engine, dp):  # noqa: F811
    # 模拟重启后端：同一个 checkpoint 存储，重新编译图，从停下的地方（等确认）继续
    saver = InMemorySaver()
    report.start(graph_for(engine, fake(), saver), dp)
    g2 = graph_for(engine, fake(), saver)
    assert report.snapshot(g2, dp, False)["status"] == "review"
    report.approve(g2, dp, report.snapshot(g2, dp, False)["outline"])
    assert report.snapshot(g2, dp, False)["status"] == "done"


def test_redraft_replaces_one_section(engine, dp):  # noqa: F811
    llm = fake()
    g = graph_for(engine, llm)
    report.start(g, dp)
    report.approve(g, dp, report.snapshot(g, dp, False)["outline"])
    before = report.snapshot(g, dp, False)["sections"]
    summary_before = report.snapshot(g, dp, False)["summary"]["text"]
    new = fake(
        write=lambda title, user: {"paragraphs": [f"New text {first_number(user)}."]},
        edit=lambda user: {"summary": "Edited again.", "notes": []},
    )
    llm._answer = new._answer  # 图里的 editor 用建图时的 LLM：换掉它的回答
    report.redraft(g, llm, dp, 1)
    snap = report.snapshot(g, dp, False)
    assert snap["sections"][0] == before[0]
    assert snap["sections"][1]["text"].startswith("New text")
    # 12/21：一节变了，editor 跟着重新汇总；之后状态仍是 done（不是 stopped）
    assert (
        summary_before != "Edited again." and snap["summary"]["text"] == "Edited again."
    )
    assert snap["status"] == "done"


def test_writers_only_get_their_sections_data(engine, dp):  # noqa: F811
    llm = fake()
    g = graph_for(engine, llm)
    report.start(g, dp)
    report.approve(g, dp, report.snapshot(g, dp, False)["outline"])
    writes = [u for s, u in llm.calls if s == report.WRITE_PROMPT]
    results = next(u for u in writes if "SECTION: Results" in u)
    data = json.loads(results.split("DATA:\n", 1)[1])
    assert set(data) == {"hotspots"}


def test_clean_outline_rules():
    with pytest.raises(ValueError):
        report.clean_outline([])
    with pytest.raises(ValueError):
        report.clean_outline([{"title": "  "}])
    with pytest.raises(ValueError):
        report.clean_outline([{"title": "x"}] * (report.MAX_SECTIONS + 1))
    assert report.clean_outline([{"title": "A", "sources": ["x"]}]) == [
        {"title": "A", "brief": "", "sources": ["overview"]}
    ]


def test_gather_reports_what_is_not_available(engine):  # noqa: F811
    # 还没有结果的研究：结果类工具写原因，不让报告失败
    with Session(engine) as s:
        from app.models import Project

        d = Datapoint(project=Project(name="Q"), name="empty")
        s.add(d)
        s.commit()
        data = report.gather(s, d)
    assert "overview" in data and "not_available" in data["hotspots"]


def test_results_exist_in_the_fixture(engine, dp):  # noqa: F811
    with Session(engine) as s:
        assert calculate(s, s.get(Datapoint, dp)).categories


def test_sqlite_checkpoints_survive_a_restart(engine, dp, tmp_path, monkeypatch):  # noqa: F811
    # 本机真实用的存法：单独的 SQLite 文件。第一个连接起草到“等确认”，关掉；
    # 新连接（像重启后端）读到同一个状态，确认后写完
    import sqlite3

    from langgraph.checkpoint.sqlite import SqliteSaver

    from app.agent import checkpoint

    monkeypatch.setenv("CHECKPOINT_DB", str(tmp_path / "cp.db"))
    monkeypatch.setattr(checkpoint, "_saver", None)
    first = checkpoint.checkpointer()
    assert isinstance(first, SqliteSaver)
    report.start(graph_for(engine, fake(), first), dp)
    first.conn.close()

    again = SqliteSaver(sqlite3.connect(tmp_path / "cp.db", check_same_thread=False))
    g = graph_for(engine, fake(), again)
    assert report.snapshot(g, dp, False)["status"] == "review"
    report.approve(g, dp, report.snapshot(g, dp, False)["outline"])
    assert report.snapshot(g, dp, False)["status"] == "done"
    again.conn.close()


def test_the_fixed_95_percent_range_is_not_flagged_but_a_made_up_number_is():
    # 12/21 用户试用：方法固定的 95% 不是结果，不该标黄；编出来的数照样标
    data = {"uncertainty": {"low": 934.5, "high": 1400.0}}
    text = "The 95% uncertainty range is 934.5 to 1400.0 kg, about 812.3 at the median."
    assert report.check(text, data) == [812.3]


def test_each_writer_knows_what_the_other_sections_cover(engine, dp):  # noqa: F811
    # 12/21 用户试用：并行的 writer 互相看不到，几节重复讲同一个发现 → 每个 writer 拿到别的节的标题和要点
    seen: dict[str, str] = {}

    def write(title, user):
        seen[title] = user
        return {"paragraphs": [f"{title}."]}

    graph = graph_for(engine, fake(write=write))
    report.start(graph, dp)
    report.approve(graph, dp, report.snapshot(graph, dp, False)["outline"])
    others = seen["Results"].split("OTHER SECTIONS:\n", 1)[1].split("\n\nDATA:", 1)[0]
    assert others == "- Limitations: Gaps."
    assert "- Results:" not in seen["Results"]
    assert "- Results: Totals." in seen["Limitations"]

    # 重写一节时也一样
    seen.clear()
    report.redraft(graph, fake(write=write), dp, 1)
    assert "- Results: Totals." in seen["Limitations"]


def test_the_planner_only_offers_sources_with_data_and_drops_empty_sections():
    # 12/21：查不到数据的来源不给 planner 看；planner 仍选了的去掉，整节都没数据的节去掉
    data = {
        "overview": {"name": "x"},
        "sensitivity": {"not_available": "No candidates."},
    }
    assert "- sensitivity:" not in report.plan_prompt(data)
    assert "- overview:" in report.plan_prompt(data)
    outline = [
        {"title": "A", "brief": "", "sources": ["overview", "sensitivity"]},
        {"title": "B", "brief": "", "sources": ["sensitivity"]},
    ]
    assert report.fit_to_data(outline, data) == [
        {"title": "A", "brief": "", "sources": ["overview"]}
    ]
    only_empty = [{"title": "B", "brief": "", "sources": ["sensitivity"]}]
    assert report.fit_to_data(only_empty, data) == only_empty


def test_writers_run_at_most_max_parallel_at_a_time(engine, dp, monkeypatch):  # noqa: F811
    # 12/21：8 节一起调 LLM 可能被限流 → 同时最多 MAX_PARALLEL 个
    import threading
    import time

    monkeypatch.setattr(report, "MAX_PARALLEL", 2)
    lock, now, peak = threading.Lock(), [0], [0]

    def write(title, user):
        with lock:
            now[0] += 1
            peak[0] = max(peak[0], now[0])
        time.sleep(0.05)
        with lock:
            now[0] -= 1
        return {"paragraphs": [f"{title}."]}

    graph = graph_for(engine, fake(write=write))
    report.start(graph, dp)
    outline = [
        {"title": f"S{i}", "brief": "", "sources": ["overview"]} for i in range(6)
    ]
    report.approve(graph, dp, outline)
    assert report.snapshot(graph, dp, False)["status"] == "done"
    assert peak[0] == 2


def test_the_editor_writes_a_checked_summary_and_notes_after_all_sections(engine, dp):  # noqa: F811
    # 12/21 editor：所有节写完才跑一次；摘要的数字只能来自各节正文；提示只留真实节名
    seen = []

    def edit(user):
        seen.append(user)
        return {
            "summary": "The total is 4321.5, mostly from one stage.",
            "notes": [
                {
                    "sections": ["Results", "Limitations"],
                    "note": "Both explain the hotspot.",
                },
                {"sections": ["Nope"], "note": "Made-up section."},
                {"sections": ["Results"], "note": ""},
            ],
        }

    g = graph_for(engine, fake(edit=edit))
    report.start(g, dp)
    report.approve(g, dp, report.snapshot(g, dp, False)["outline"])
    snap = report.snapshot(g, dp, False)
    assert len(seen) == 2  # 4321.5 不在各节里 → 退回重写一次
    assert "## Results" in seen[0] and "## Limitations" in seen[0]
    assert "4321.5" in seen[1]
    s = snap["summary"]
    assert s["flags"] == [4321.5] and s["rewritten"] and s["error"] is None
    assert s["notes"] == [
        {"sections": ["Results", "Limitations"], "note": "Both explain the hotspot."}
    ]


def test_a_failing_editor_leaves_the_sections_and_finishes(engine, dp):  # noqa: F811
    g = graph_for(engine, fake(edit=LLMError("timeout")))
    report.start(g, dp)
    report.approve(g, dp, report.snapshot(g, dp, False)["outline"])
    snap = report.snapshot(g, dp, False)
    assert snap["status"] == "done"
    assert all(x["text"] for x in snap["sections"])
    assert (
        snap["summary"]["error"] == "LLM request failed: timeout"
        or "timeout" in snap["summary"]["error"]
    )


def test_the_word_file_starts_with_the_summary_and_leaves_out_the_notes(engine, dp):  # noqa: F811
    import io

    from docx import Document

    from app.report_export import to_docx

    with Session(engine) as s:
        d = s.get(Datapoint, dp)
        data = to_docx(
            d,
            [{"title": "Results", "text": "Total 99.6.", "flags": [], "error": None}],
            {
                "text": "In short: 99.6.",
                "flags": [812.3],
                "notes": [{"sections": ["Results"], "note": "Secret note."}],
            },
        )
    text = [p.text for p in Document(io.BytesIO(data)).paragraphs]
    assert text.index("Executive summary") < text.index("1 Results")
    assert "In short: 99.6." in text
    assert any("812.3" in t for t in text)
    assert not any("Secret note" in t for t in text)


def test_writing_steps_can_turn_off_thinking_without_touching_other_steps(
    engine,  # noqa: F811
    dp,
    monkeypatch,
):
    # 12/21：REPORT_LLM_EXTRA_BODY 只加在 writer / editor 的请求上；planner、其他 Agent 不受影响
    from app.agent import llm as llm_module

    seen: dict[str, list] = {}

    def answer(system, user):
        seen.setdefault(system, []).append(llm_module._OPTIONS.get())
        if system == report.PLAN_PROMPT:
            return {
                "sections": [{"title": "Results", "brief": "", "sources": ["hotspots"]}]
            }
        if system == report.EDIT_PROMPT:
            return {"summary": "Short.", "notes": []}
        return {"paragraphs": ["Text."]}

    monkeypatch.setenv("REPORT_LLM_EXTRA_BODY", '{"thinking": {"type": "disabled"}}')
    g = graph_for(engine, FakeLLM(answer))
    report.start(g, dp)
    report.approve(g, dp, report.snapshot(g, dp, False)["outline"])
    off = {"thinking": {"type": "disabled"}}
    assert seen[report.PLAN_PROMPT] == [None]
    assert seen[report.WRITE_PROMPT] == [off]
    assert seen[report.EDIT_PROMPT] == [off]
    assert llm_module._OPTIONS.get() is None  # 用完就恢复

    monkeypatch.setenv("REPORT_LLM_EXTRA_BODY", "[1]")
    with pytest.raises(LLMError, match="REPORT_LLM_EXTRA_BODY"):
        report.writing_options()


def test_provider_options_are_merged_into_the_request_but_not_sent_to_the_backup():
    from types import SimpleNamespace

    from app.agent.fallback import FallbackLLM
    from app.agent.llm import OpenAICompatibleClient, provider_options

    sent = []

    def create(**kwargs):
        sent.append(kwargs.get("extra_body"))
        msg = SimpleNamespace(content='{"ok": 1}')
        return SimpleNamespace(choices=[SimpleNamespace(message=msg)], usage=None)

    client = OpenAICompatibleClient("http://x", "k", "m", extra_body={"a": 1})
    client._client = SimpleNamespace(
        chat=SimpleNamespace(completions=SimpleNamespace(create=create))
    )
    client.complete_json("s", "u")
    with provider_options({"thinking": {"type": "disabled"}}):
        client.complete_json("s", "u")
    assert sent == [{"a": 1}, {"a": 1, "thinking": {"type": "disabled"}}]

    backup_saw = []

    def down(system, user):
        raise LLMError("primary down")

    def backup(system, user):
        from app.agent import llm as llm_module

        backup_saw.append(llm_module._OPTIONS.get())
        return {"ok": 1}

    both = FallbackLLM(FakeLLM(down), FakeLLM(backup))
    with provider_options({"thinking": {"type": "disabled"}}):
        both.complete_json("s", "u")
    assert backup_saw == [None]


def test_writers_do_not_get_database_ids():
    # 12/21：编号对写作没用，还会让 checker 把碰巧等于编号的数当成有出处
    data = {
        "top_activities": {
            "activities": [
                {"id": 47, "activity_id": 52, "name": "CCTV", "value": 271200.0}
            ]
        }
    }
    got = report.section_data(data, {"sources": ["top_activities"]})
    assert got == {
        "top_activities": {"activities": [{"name": "CCTV", "value": 271200.0}]}
    }
    assert report.check("CCTV has id 47 and adds 271,200 kg.", got) == [47]


def test_a_section_sent_back_by_the_checker_is_rewritten_with_the_normal_settings(
    engine,  # noqa: F811
    dp,
    monkeypatch,
):
    # 12/21 评估：关掉思考模式快 3.7 倍但标黄从 0% 到 2% → 第一遍快写，退回的那次用平常设置（思考开着）
    from app.agent import llm as llm_module

    used = []

    def write(title, user):
        used.append(llm_module._OPTIONS.get())
        return {"paragraphs": [f"{title}: 8123.4."]}  # 不在数据里 → 退回一次

    monkeypatch.setenv("REPORT_LLM_EXTRA_BODY", '{"thinking": {"type": "disabled"}}')
    g = graph_for(engine, fake(write=write))
    report.start(g, dp)
    report.approve(g, dp, [{"title": "Results", "brief": "", "sources": ["hotspots"]}])
    assert used == [{"thinking": {"type": "disabled"}}, None]


def test_a_fast_draft_that_is_not_valid_json_is_written_again_with_the_normal_settings(
    engine,  # noqa: F811
    dp,
    monkeypatch,
):
    # 12/23 评估：快写偶尔回的不是合法 JSON → 用平常设置（思考开着）再写一次，这一节不算失败
    from app.agent import llm as llm_module

    used = []

    def answer(system, user):
        mode = llm_module._OPTIONS.get()
        used.append((system, mode))
        if system == report.PLAN_PROMPT:
            return {
                "sections": [{"title": "Results", "brief": "", "sources": ["hotspots"]}]
            }
        if mode:  # 快写：坏了（格式问题）
            from app.agent.llm import LLMFormatError

            raise LLMFormatError("LLM did not return valid JSON.", "not json")
        if system == report.EDIT_PROMPT:
            return {"summary": "Short.", "notes": []}
        return {"paragraphs": ["Text."]}

    monkeypatch.setenv("REPORT_LLM_EXTRA_BODY", '{"thinking": {"type": "disabled"}}')
    g = graph_for(engine, FakeLLM(answer))
    report.start(g, dp)
    report.approve(g, dp, report.snapshot(g, dp, False)["outline"])
    snap = report.snapshot(g, dp, False)
    assert (
        snap["sections"][0]["error"] is None and snap["sections"][0]["text"] == "Text."
    )
    assert snap["summary"]["error"] is None
    off = {"thinking": {"type": "disabled"}}
    assert [m for s, m in used if s == report.WRITE_PROMPT] == [off, None]
    assert [m for s, m in used if s == report.EDIT_PROMPT] == [off, None]

    # 没开快写：不重试，这一节照常写成出错
    monkeypatch.delenv("REPORT_LLM_EXTRA_BODY")

    def always_bad(system, user):
        if system == report.PLAN_PROMPT:
            return {
                "sections": [{"title": "Results", "brief": "", "sources": ["hotspots"]}]
            }
        raise LLMError("LLM did not return valid JSON.")

    g2 = graph_for(engine, FakeLLM(always_bad))
    report.start(g2, dp)
    report.approve(g2, dp, report.snapshot(g2, dp, False)["outline"])
    assert "valid JSON" in report.snapshot(g2, dp, False)["sections"][0]["error"]


def test_a_section_can_carry_a_small_table_whose_numbers_are_checked_too(engine, dp):  # noqa: F811
    # 12/23：比较几样东西时用小表；表里的数和正文一样核对；不合格的表丢掉、这一节照常
    assert report.clean_table({"columns": ["A"], "rows": [["1"]]}) is None  # 只有一列
    assert report.clean_table({"columns": ["A", "B"], "rows": [["1"], ["x", 2]]}) == {
        "title": "", "columns": ["A", "B"], "rows": [["x", "2"]],
    }  # fmt: skip
    many = report.clean_table(
        {"columns": ["A", "B"], "rows": [["a", i] for i in range(20)]}
    )
    assert len(many["rows"]) == report.MAX_TABLE_ROWS

    tries = []

    def write(title, user):
        tries.append(user)
        table = {
            "title": "Largest",
            "columns": ["Stage", "kg"],
            "rows": [["X", first_number(user)], ["Y", "8123.4"]],
        }
        return {"paragraphs": ["See the table."], "table": table}

    seen_by_editor = []

    def edit(user):
        seen_by_editor.append(user)
        return {"summary": "Short.", "notes": []}

    g = graph_for(engine, fake(write=write, edit=edit))
    report.start(g, dp)
    report.approve(g, dp, [{"title": "Results", "brief": "", "sources": ["hotspots"]}])
    sec = report.snapshot(g, dp, False)["sections"][0]
    assert sec["table"]["columns"] == ["Stage", "kg"]
    assert sec["flags"] == [8123.4] and len(tries) == 2  # 表里编出来的数被退回一次
    assert "Table: Largest" in seen_by_editor[0] and "Stage | kg" in seen_by_editor[0]


def test_the_word_file_has_the_section_table():
    import io
    from types import SimpleNamespace

    from docx import Document

    from app.report_export import to_docx

    dp = SimpleNamespace(
        name="Contract 1",
        functional_unit="one contract",
        project=SimpleNamespace(name="Demo Co"),
    )
    table = {
        "title": "Alternatives",
        "columns": ["Factor", "Change"],
        "rows": [["Grid", "+8.6%"], ["Train", "-2.2%"]],
    }
    data = to_docx(
        dp,
        [
            {
                "title": "Interpretation",
                "text": "Small.",
                "table": table,
                "flags": [],
                "error": None,
            }
        ],
    )
    doc = Document(io.BytesIO(data))
    assert "Table 1.1: Alternatives" in [p.text for p in doc.paragraphs]
    assert [[c.text for c in r.cells] for r in doc.tables[0].rows] == [
        ["Factor", "Change"],
        ["Grid", "+8.6%"],
        ["Train", "-2.2%"],
    ]


def test_a_failed_request_is_not_retried_with_the_normal_settings(
    engine,  # noqa: F811
    dp,
    monkeypatch,
):
    # 12/23：余额不足这类请求失败不重试（重试解决不了还白花钱，还把错误盖住了）；只有格式问题才重写
    calls = []

    def answer(system, user):
        calls.append(system)
        if system == report.PLAN_PROMPT:
            return {
                "sections": [{"title": "Results", "brief": "", "sources": ["hotspots"]}]
            }
        raise LLMError("LLM request failed: Error code: 402 - Insufficient Balance")

    monkeypatch.setenv("REPORT_LLM_EXTRA_BODY", '{"thinking": {"type": "disabled"}}')
    g = graph_for(engine, FakeLLM(answer))
    report.start(g, dp)
    report.approve(g, dp, report.snapshot(g, dp, False)["outline"])
    snap = report.snapshot(g, dp, False)
    assert "402" in snap["sections"][0]["error"]
    assert calls.count(report.WRITE_PROMPT) == 1
