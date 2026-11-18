"""压力测试（Locust，NFR-05）：20 个研究员同时用网页时，不调用 LLM 的页面够不够快。

NFR-05：不调用 LLM 的页面，20 个并发用户下 95% 的请求 2 秒内返回（p95 ≤ 2 s）。

为什么只测这些接口：分类、因子匹配、问答要调用 LLM —— 速度取决于 DeepSeek 而不是本系统的服务器，
压测还会真的花 API 费用。它们的速度另外按 NFR-04 计时（50 条活动 3 分钟内出建议）。

每个模拟用户：开始时登录一次（和真人一样用 session cookie），然后随机地看各个页面要读的数据，
每次之间停 1–3 秒（像一个人在读页面）。权重 = 真实使用时哪个页面打开得多。

运行（Mac 上，不用装进项目：uvx 临时下载 Locust）：
    export CRADLE_EMAIL=<账号邮箱>  CRADLE_PASSWORD=<密码>
    uvx locust -f loadtest/locustfile.py --host https://<地址> \
        --users 20 --spawn-rate 2 --run-time 3m --headless \
        --csv loadtest/results/run --html loadtest/results/report.html
结束时打印每个接口的 p95；有接口超过 2 秒、或有请求出错，退出码为 1（像测试失败）。

注意：账号输错 5 次密码会锁 15 分钟——先在浏览器里确认账号密码能登录再跑。
"""

import os
import random

from locust import HttpUser, between, events, task

P95_LIMIT_MS = 2000  # NFR-05
API = "/api/v1"


class Researcher(HttpUser):
    wait_time = between(1, 3)

    def on_start(self):
        r = self.client.post(
            f"{API}/auth/login",
            json={
                "email": os.environ["CRADLE_EMAIL"],
                "password": os.environ["CRADLE_PASSWORD"],
            },
            name="POST /auth/login",
        )
        r.raise_for_status()
        # 选一个算得出结果的研究来看（All studies 页面用的同一个接口；有 headline = 有结果）。
        # 线上要先有这样的研究（导入演示文件、匹配、填好 Goal & Scope），否则结果类页面会 409
        rows = self.client.get(f"{API}/dashboard", name="GET /dashboard").json()
        ready = [row["datapoint_id"] for row in rows if row["headline"]]
        if not ready:
            raise RuntimeError(
                "No study with results on this server: import the demo file, match factors "
                "and fill in Goal & Scope first."
            )
        self.dp = random.choice(ready)

    def _get(self, path: str, name: str):
        self.client.get(f"{API}/datapoints/{self.dp}{path}", name=name)

    @task(1)
    def page(self):  # 网页本身（nginx 发静态文件）
        self.client.get("/", name="GET / (web page)")

    @task(2)
    def dashboard(self):
        self.client.get(f"{API}/dashboard", name="GET /dashboard")

    @task(3)
    def inventory(self):
        self._get("/activities", "GET /datapoints/{id}/activities")

    @task(3)
    def review(self):
        self._get("/mappings?sort=attention", "GET /datapoints/{id}/mappings")

    @task(3)
    def results(self):
        self._get("/results", "GET /datapoints/{id}/results")

    @task(2)
    def breakdown(self):
        self._get("/interpretation", "GET /datapoints/{id}/interpretation")

    @task(1)
    def process_map(self):
        self._get("/process-map", "GET /datapoints/{id}/process-map")

    @task(1)
    def recent_activity(self):
        self._get("/audit-log", "GET /datapoints/{id}/audit-log")

    @task(1)
    def reliability(self):  # 不确定性分析：10,000 轮 Monte Carlo，最重的一个读接口
        self._get("/uncertainty", "GET /datapoints/{id}/uncertainty")


@events.quitting.add_listener
def check_nfr05(environment, **_):
    """结束时对照 NFR-05：每个接口的 p95 ≤ 2 s，且没有请求出错。"""
    stats = environment.stats
    print(f"\nNFR-05 check (p95 limit {P95_LIMIT_MS} ms):")
    failed = False
    for entry in sorted(stats.entries.values(), key=lambda e: e.name):
        p95 = entry.get_response_time_percentile(0.95)
        ok = p95 <= P95_LIMIT_MS and entry.num_failures == 0
        failed |= not ok
        print(
            f"  {'ok  ' if ok else 'FAIL'} {entry.name:<42} n={entry.num_requests:<5} "
            f"p95={p95:>6.0f} ms  failures={entry.num_failures}"
        )
    total = stats.total
    print(
        f"  all requests: n={total.num_requests}, p95={total.get_response_time_percentile(0.95):.0f} ms, "
        f"failures={total.num_failures}, {total.total_rps:.1f} requests/s"
    )
    if failed:
        environment.process_exit_code = 1
