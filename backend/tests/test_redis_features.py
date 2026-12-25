"""Redis 三件事（12/23，app/redis_conn.py）：限流计数、模型回答缓存、Agent 运行的任务队列。用 fakeredis，不用真 Redis。"""

# ruff: noqa: F811

import fakeredis
import pytest
from rq import SimpleWorker
from sqlalchemy.orm import Session, sessionmaker
from test_api_inventory import new_datapoint, upload
from test_api_runs import answer_all, client, engine, llm_box  # noqa: F401

from app import jobs
from app.agent.classify import SYSTEM_PROMPT
from app.agent.llm import FakeLLM, LLMFormatError
from app.agent.llm_cache import RedisCachingLLM, cached
from app.agent.runner import fail_interrupted_runs
from app.agent.tracing import TracingLLM
from app.models import AgentRun, LlmCall, RunStatus
from app.rate_limit import WINDOW, Limiter, RedisLimiter, active_limiter
from app.redis_conn import use_redis


@pytest.fixture
def fake():
    r = fakeredis.FakeRedis()
    use_redis(r)
    yield r
    use_redis(None)


def test_the_redis_window_slides_like_the_one_in_memory(fake):
    now = [1000.0]
    lim = RedisLimiter(fake, clock=lambda: now[0])
    assert lim.take(("ask", 1), 2) is None
    now[0] += 600
    assert lim.take(("ask", 1), 2) is None
    assert lim.take(("ask", 1), 2) == WINDOW - 600  # 和内存版同样的答案
    assert lim.take(("ask", 2), 2) is None  # 别的用户不受影响
    now[0] = 1000 + WINDOW
    assert lim.take(("ask", 1), 2) is None
    assert lim.take(("ask", 1), 2) == 600
    # 两个“进程”（两个 RedisLimiter）数的是同一份
    other = RedisLimiter(fake, clock=lambda: now[0])
    assert other.take(("ask", 1), 2) == 600
    assert isinstance(active_limiter(), RedisLimiter)


def test_without_redis_the_limiter_stays_in_memory():
    assert isinstance(active_limiter(), Limiter)


def test_the_same_question_is_answered_from_the_cache(fake, monkeypatch):
    inner = FakeLLM(lambda s, u: {"answer": u})
    llm = cached(inner)
    assert isinstance(llm, RedisCachingLLM)
    assert llm.complete_json(SYSTEM_PROMPT, "a") == ({"answer": "a"}, 100)
    assert llm.complete_json(SYSTEM_PROMPT, "a") == (
        {"answer": "a"},
        0,
    )  # 没再问、没花 token
    assert llm.complete_json(SYSTEM_PROMPT, "b") == (
        {"answer": "b"},
        100,
    )  # 问题不同：真问
    assert len(inner.calls) == 2 and llm.hits == 1
    assert 0 < fake.ttl(next(iter(fake.keys("cradle:llm:*")))) <= 24 * 3600

    def bad(s, u):
        raise LLMFormatError("not JSON", text="??", tokens=5)

    broken = cached(FakeLLM(bad))
    for _ in range(2):  # 格式不对的回答不存：每次都真的再问
        with pytest.raises(LLMFormatError):
            broken.complete_json(SYSTEM_PROMPT, "c")

    monkeypatch.setenv("LLM_CACHE_TTL_HOURS", "0")
    assert cached(inner) is inner  # 0 = 不缓存


def test_a_cached_answer_is_traced_with_no_tokens(fake, engine):
    factory = sessionmaker(bind=engine)
    traced = TracingLLM(cached(FakeLLM(lambda s, u: {"ok": True})), factory)
    traced.complete_json(SYSTEM_PROMPT, "same")
    traced.complete_json(SYSTEM_PROMPT, "same")
    traced.save()
    with Session(engine) as s:
        assert sorted(c.input_tokens + c.output_tokens for c in s.query(LlmCall)) == [
            0,
            100,
        ]


def test_without_redis_nothing_is_cached():
    inner = FakeLLM(lambda s, u: {})
    assert cached(inner) is inner


def test_runs_go_through_the_queue_and_survive_a_backend_restart(
    fake, client, engine, monkeypatch
):
    factory = sessionmaker(bind=engine)
    monkeypatch.setattr(jobs, "session_factory", factory)
    monkeypatch.setattr(jobs, "llm_factory", lambda: FakeLLM(answer_all))
    dp = new_datapoint(client)
    upload(client, dp)
    r = client.post(f"/api/v1/datapoints/{dp}/runs", json={"kind": "classify"})
    assert r.status_code == 202
    run_id = r.json()["id"]
    # 后端没有自己跑：任务在队列里等 worker
    assert client.get(f"/api/v1/runs/{run_id}").json()["status"] == "queued"
    assert jobs.live_run_ids() == {run_id}

    # 后端重启：队列里的运行不算被打断
    with Session(engine) as s:
        fail_interrupted_runs(s, keep=jobs.live_run_ids())
    assert client.get(f"/api/v1/runs/{run_id}").json()["status"] == "queued"

    # 同一个运行再放一次：还是同一个任务（幂等）
    assert jobs.enqueue_run(run_id, False)
    assert len(jobs.queue()) == 1

    SimpleWorker([jobs.queue()], connection=fake).work(burst=True)  # worker 取出来跑完
    run = client.get(f"/api/v1/runs/{run_id}").json()
    assert run["status"] == "succeeded" and run["processed"] == run["total"] > 0
    assert jobs.live_run_ids() == set()
    acts = client.get(f"/api/v1/datapoints/{dp}/activities").json()
    assert {a["category"] for a in acts} == {
        "Materials and equipment (Service related)"
    }

    # 已经完成的运行再交给 worker：什么都不做
    assert jobs.run_job(run_id, False) == "skipped"


def test_a_run_left_running_by_a_dead_worker_starts_again(
    fake, client, engine, monkeypatch
):
    factory = sessionmaker(bind=engine)
    monkeypatch.setattr(jobs, "session_factory", factory)
    monkeypatch.setattr(jobs, "llm_factory", lambda: FakeLLM(answer_all))
    dp = new_datapoint(client)
    upload(client, dp)
    with Session(engine) as s:  # 上一个 worker 跑到一半死了：状态停在 running
        run = AgentRun(datapoint_id=dp, status=RunStatus.RUNNING, processed=7, total=20)
        s.add(run)
        s.commit()
        run_id = run.id
    assert jobs.run_job(run_id, False) == "done"
    with Session(engine) as s:
        run = s.get(AgentRun, run_id)
        assert run.status == RunStatus.SUCCEEDED and run.processed == run.total


def test_a_run_is_marked_failed_only_when_no_retries_are_left(
    fake, engine, monkeypatch
):
    factory = sessionmaker(bind=engine)
    monkeypatch.setattr(jobs, "session_factory", factory)
    with Session(engine) as s:
        from app.models import Datapoint, Project

        dp = Datapoint(project=Project(name="P"), name="D")
        s.add(dp)
        s.flush()
        run = AgentRun(datapoint_id=dp.id, status=RunStatus.RUNNING)
        s.add(run)
        s.commit()
        run_id = run.id

    class Job:
        args = (run_id, False)
        retries_left = 1

    jobs._mark_failed(Job, fake, RuntimeError, RuntimeError("worker died"), None)
    with Session(engine) as s:
        assert s.get(AgentRun, run_id).status == RunStatus.RUNNING  # 还要重试：先不动
    Job.retries_left = 0
    jobs._mark_failed(Job, fake, RuntimeError, RuntimeError("worker died"), None)
    with Session(engine) as s:
        run = s.get(AgentRun, run_id)
        assert run.status == RunStatus.FAILED and "could not finish" in run.error


def test_when_redis_is_down_runs_and_limits_still_work(client, monkeypatch):
    """设了 REDIS_URL 但 Redis 连不上：运行照旧在后端进程里跑，限流退回内存计数——不让整个系统停摆。"""
    from redis import Redis

    use_redis(Redis.from_url("redis://127.0.0.1:1/0", socket_connect_timeout=0.2))
    try:
        dp = new_datapoint(client)
        upload(client, dp)
        r = client.post(f"/api/v1/datapoints/{dp}/runs", json={"kind": "classify"})
        assert r.status_code == 202
        assert (
            client.get(f"/api/v1/runs/{r.json()['id']}").json()["status"] == "succeeded"
        )
    finally:
        use_redis(None)
