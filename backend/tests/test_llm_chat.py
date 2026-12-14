"""OpenAICompatibleClient.chat（12/11，问答的原生 Function Calling + 流式）：不联网，换掉 SDK 客户端，
用和 openai SDK 一样形状的假响应，检查拼接、回调、用量、错误。"""

from types import SimpleNamespace as NS

import pytest

from app.agent.llm import LLMError, OpenAICompatibleClient


def client_returning(result):
    llm = OpenAICompatibleClient("http://localhost", "key", "m")
    sent = {}

    def create(**kwargs):
        sent.update(kwargs)
        if isinstance(result, Exception):
            raise result
        return result

    llm._client = NS(chat=NS(completions=NS(create=create)))
    return llm, sent


def call(index, id=None, name=None, args=None):
    return NS(index=index, id=id, function=NS(name=name, arguments=args))


def chunk(content=None, calls=None, reasoning=None, usage=None, choices=True):
    delta = NS(content=content, tool_calls=calls, reasoning_content=reasoning)
    return NS(choices=[NS(delta=delta)] if choices else [], usage=usage)


def test_one_shot_reply_with_tool_calls():
    msg = NS(
        content=None,
        tool_calls=[NS(id="c1", function=NS(name="hotspots", arguments="{}"))],
        reasoning_content="think",
    )
    usage = NS(total_tokens=42, prompt_tokens=40, completion_tokens=2)
    llm, sent = client_returning(NS(choices=[NS(message=msg)], usage=usage))
    reply = llm.chat([{"role": "user", "content": "q"}], [{"type": "function"}])
    assert reply.content == "" and reply.tokens == 42 and reply.reasoning == "think"
    assert [(c.id, c.name, c.arguments) for c in reply.tool_calls] == [
        ("c1", "hotspots", "{}")
    ]
    assert sent["tools"] == [{"type": "function"}] and "stream" not in sent
    assert llm.last_usage is usage


def test_streaming_joins_pieces_and_calls_back():
    usage = NS(total_tokens=99, prompt_tokens=90, completion_tokens=9)
    chunks = [
        chunk(reasoning="hmm"),
        chunk(content="Hel"),
        chunk(content="lo"),
        chunk(calls=[call(0, "c1", "answer", '{"te')]),
        chunk(calls=[call(0, args='xt": "hi"}')]),
        chunk(calls=[call(1, "c2", "overview", "{}")]),
        chunk(usage=usage, choices=False),
    ]
    llm, sent = client_returning(iter(chunks))
    seen = []
    reply = llm.chat([], [], on_delta=lambda *a: seen.append(a))
    assert sent["stream"] is True and sent["stream_options"] == {"include_usage": True}
    assert "tools" not in sent  # 没有工具就不传
    assert reply.content == "Hello" and reply.reasoning == "hmm" and reply.tokens == 99
    assert [(c.name, c.arguments) for c in reply.tool_calls] == [
        ("answer", '{"text": "hi"}'),
        ("overview", "{}"),
    ]
    assert seen[:2] == [("text", "Hel"), ("text", "lo")]
    assert ("tool_args", "answer", 'xt": "hi"}') in seen


def test_request_failures_become_llm_errors():
    llm, _ = client_returning(RuntimeError("connection reset"))
    with pytest.raises(LLMError, match="connection reset"):
        llm.chat([], [])
    assert llm.last_usage is None
