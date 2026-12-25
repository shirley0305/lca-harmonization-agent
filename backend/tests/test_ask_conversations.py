"""问答对话存到服务器 + 长对话摘要（12/25）。

用 test_ask.py 的剧本式假 LLM（Script）；摘要那一步是 complete_json，这里加一个记下输入的假实现。
"""

# ruff: noqa: F811

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session
from test_api_results import build, client, engine  # noqa: F401
from test_ask import Script, use

from app.agent.conversation import KEEP, strip_numbers
from app.agent.llm import LLMError
from app.models import AskConversation, AskTurn, Datapoint
from app.study_delete import delete_datapoint


class Summarizing(Script):
    """回答按剧本；摘要按 summaries 给（字符串或异常）。"""

    def __init__(
        self,
        *replies,
        summaries=(
            "They asked about electricity; it is the hotspot at 0.5 kg and 72.6%.",
        ),
    ):
        super().__init__(*replies)
        self.summaries = list(summaries)
        self.summary_inputs: list[str] = []

    def complete_json(self, system, user):
        self.summary_inputs.append(user)
        s = self.summaries.pop(0) if len(self.summaries) > 1 else self.summaries[0]
        if isinstance(s, Exception):
            raise s
        return {"summary": s}, 30


def ask(client, dp, question, conversation_id=None):
    body = {"question": question}
    if conversation_id is not None:
        body["conversation_id"] = conversation_id
    r = client.post(f"/api/v1/datapoints/{dp}/ask", json=body)
    assert r.status_code == 200, r.text
    return r.json()


def test_answers_are_kept_and_follow_ups_use_the_saved_history(client, engine):
    dp = build(engine)
    llm = use(Summarizing({"answer": "Electricity is the hotspot."}))
    first = ask(client, dp, "What is the hotspot?")
    cid = first["conversation_id"]
    assert cid is not None and first["summarized_turns"] == 0
    second = ask(client, dp, "And the second largest?", cid)
    assert second["conversation_id"] == cid
    # 第二问时，服务器把第一问的问答带给了模型（页面没有发 history）
    sent = llm.messages[-1]
    assert {"role": "user", "content": "What is the hotspot?"} in sent
    assert {"role": "assistant", "content": "Electricity is the hotspot."} in sent

    listed = client.get(f"/api/v1/datapoints/{dp}/ask/conversations").json()
    assert [(c["id"], c["title"], c["turns"]) for c in listed] == [
        (cid, "What is the hotspot?", 2)
    ]
    detail = client.get(f"/api/v1/ask/conversations/{cid}").json()
    assert [t["question"] for t in detail["items"]] == [
        "What is the hotspot?",
        "And the second largest?",
    ]
    assert detail["items"][0]["answer"]["answer"] == "Electricity is the hotspot."
    assert "proposal" not in detail["items"][0]["answer"]
    # 不带 conversation_id = 新对话
    assert ask(client, dp, "New topic")["conversation_id"] != cid


def test_long_conversations_summarise_the_older_turns_without_numbers(client, engine):
    dp = build(engine)
    llm = use(Summarizing({"answer": "An answer."}))
    cid = ask(client, dp, "Q1")["conversation_id"]
    for i in range(2, KEEP + 2):  # 一共 KEEP + 1 轮：第 1 轮变成“更早的”
        ask(client, dp, f"Q{i}", cid)
    assert llm.summary_inputs == []  # 还没超过 KEEP 轮：不用摘要
    out = ask(client, dp, "Q-next", cid)
    assert out["summarized_turns"] == 1
    assert "Researcher: Q1" in llm.summary_inputs[0]
    sent = llm.messages[-1]
    summary = next(
        m["content"]
        for m in sent
        if m["role"] == "system" and m["content"].startswith("Summary of the earlier")
    )
    assert "electricity" in summary and "0.5" not in summary and "72.6" not in summary
    # 原样带的只有最近 KEEP 轮（Q2…），Q1 只在摘要里
    users = [m["content"] for m in sent if m["role"] == "user"]
    assert "Q1" not in users and users[:KEEP] == [f"Q{i}" for i in range(2, KEEP + 2)]
    with Session(engine) as s:
        c = s.get(AskConversation, cid)
        assert c.summary_turns == 1 and "0.5" not in c.summary


def test_a_failed_summary_keeps_the_older_turns_instead(client, engine):
    dp = build(engine)
    llm = use(Summarizing({"answer": "An answer."}, summaries=(LLMError("down"),)))
    cid = ask(client, dp, "Q1")["conversation_id"]
    for i in range(2, KEEP + 3):
        ask(client, dp, f"Q{i}", cid)
    users = [m["content"] for m in llm.messages[-1] if m["role"] == "user"]
    assert "Q1" in users  # 摘要没做成：没进摘要的轮次原样带上
    with Session(engine) as s:
        assert s.get(AskConversation, cid).summary_turns == 0


def test_conversations_are_private_and_can_be_deleted(client, engine):
    dp = build(engine)
    use(Summarizing({"answer": "ok"}))
    cid = ask(client, dp, "Mine")["conversation_id"]
    with Session(engine) as s:  # 换成别人的对话
        s.get(AskConversation, cid).created_by = "someone else"
        s.commit()
    assert client.get(f"/api/v1/datapoints/{dp}/ask/conversations").json() == []
    assert client.get(f"/api/v1/ask/conversations/{cid}").status_code == 404
    r = client.post(
        f"/api/v1/datapoints/{dp}/ask", json={"question": "x", "conversation_id": cid}
    )
    assert r.status_code == 404 and r.json()["code"] == "conversation_not_found"
    assert client.delete(f"/api/v1/ask/conversations/{cid}").status_code == 404

    own = ask(client, dp, "Mine again")["conversation_id"]
    assert client.delete(f"/api/v1/ask/conversations/{own}").status_code == 204
    assert client.get(f"/api/v1/datapoints/{dp}/ask/conversations").json() == []
    with Session(engine) as s:
        assert (
            s.scalars(select(AskTurn).where(AskTurn.conversation_id == own)).all() == []
        )
        delete_datapoint(s, s.get(Datapoint, dp))
        s.commit()
        assert s.scalars(select(AskConversation)).all() == []


def test_streamed_answers_are_saved_too(client, engine):
    dp = build(engine)
    use(Summarizing({"answer": "Streamed."}))
    r = client.post(
        f"/api/v1/datapoints/{dp}/ask/stream", json={"question": "Stream me"}
    )
    assert r.status_code == 200 and '"conversation_id"' in r.text
    listed = client.get(f"/api/v1/datapoints/{dp}/ask/conversations").json()
    assert listed[0]["title"] == "Stream me" and listed[0]["turns"] == 1


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        (
            "Electricity is the hotspot at 0.5 kg (72.6%).",
            "Electricity is the hotspot at kg.",
        ),
        (
            "They compared Scope 3 and GWP100 for 1,200 kWh.",
            "They compared Scope 3 and GWP100 for kWh.",
        ),
    ],
)
def test_numbers_are_taken_out_of_summaries(text, expected):
    assert strip_numbers(text) == expected
