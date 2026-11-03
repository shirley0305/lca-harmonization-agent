"""端到端测试（UI）用的后端：一个全新的临时数据库 + 样例因子库 + 不联网的假 LLM。

为什么单独一个启动文件：浏览器测试要一个真的在跑的后端（真的接口、真的数据库），
但不能连 DeepSeek（CI 里没有 key、不花钱、结果要固定），也不能用研究员自己的数据库。
所以这里先准备好数据库，再把“LLM 工厂”换成假的（和 test_api_runs.py 换法一样），然后启动 uvicorn。

用法（Playwright 会自动运行它，见 frontend/playwright.config.ts）：
    uv run python backend/tests/e2e_server.py           # 监听 127.0.0.1:8000

假 LLM 的回答（规则很简单，只为让流程走得通，不追求准确）：
- 分类：名字里有 electric → Electricity，waste / incinerat → Waste，transport / commute → Transport，
  其余 Materials and equipment；commute → Employee Commute，其余 Service related；需要时 flow_type = input
- 查询扩展：活动名本身
- 排序：检索到候选就把前两个按顺序给出（第 1 个置信度 0.95，会被“一键接受 ≥ 90%”接受）；没有候选 → 没有合适因子

“忘记密码”的邮件（Week 9，frontend/e2e/account.spec.ts）：不真的发邮件，把重置链接记在 OUTBOX 里，
测试用 GET /api/v1/e2e/outbox?email=… 读出最近一条。这个接口**只在这个测试服务器里**有，正式的后端没有。
"""

import json
import os
import re
import sys
import tempfile
from pathlib import Path

TESTS = Path(__file__).resolve().parent
# 必须在导入 app 之前设好：app.db 在导入时读取 DATABASE_URL
DB_FILE = Path(tempfile.mkdtemp(prefix="cradle-e2e-")) / "e2e.db"
os.environ["DATABASE_URL"] = f"sqlite:///{DB_FILE}"
os.environ.setdefault("SESSION_SECRET", "e2e-only-secret")  # 不在 data/ 里生成密钥文件
sys.path.insert(0, str(TESTS.parent))

import uvicorn
from sqlalchemy.orm import Session

from app.agent.llm import FakeLLM
from app.agent.match import EXPAND_PROMPT
from app.api import auth as auth_api
from app.api.runs import get_llm_factory
from app.auth import hash_password
from app.db import Base, make_engine
from app.factor_import import import_factors
from app.main import app
from app.models import AppUser, UserRole

SAMPLES = TESTS / "data"

# 端到端测试登录用的账号（只在这个临时数据库里；见 frontend/e2e/workflow.spec.ts）
E2E_EMAIL, E2E_PASSWORD = "e2e@example.com", "e2e-pass-1"


def _tier1(name: str) -> str:
    n = name.lower()
    if "electric" in n:
        return "Electricity"
    if "waste" in n or "incinerat" in n:
        return "Waste"
    if "transport" in n or "commute" in n:
        return "Transport"
    return "Materials and equipment"


def ask_answer(user: str) -> dict:
    """研究问答（C1）的剧本：第一步按问题里的词选一个工具；拿到结果后把工具给的数字写成一句话。"""
    body = json.loads(user)
    q = body["question"].lower()
    done = body["tool_results_so_far"]
    if not done:
        tool = (
            "data_issues"
            if "problem" in q
            else "review_status"
            if "review" in q
            else "top_activities"
        )
        return {"tool": tool, "args": {}}
    step = done[0]
    if "error" in step:
        return {"answer": f"Not available yet: {step['error']}", "activity_ids": []}
    r = step["result"]
    if step["tool"] == "top_activities":
        top = r["activities"][0]
        return {
            "answer": f"The largest contributor is {top['name']} with {top['value']} "
            f"per functional unit ({top['share']} of {r['total_per_functional_unit']}).",
            "activity_ids": [top["id"]],
        }
    if step["tool"] == "review_status":
        return {
            "answer": f"{r['approved']} of {r['activities']} activities are approved.",
            "activity_ids": [],
        }
    return {
        "answer": f"There are {r['open_issues']} open data problems.",
        "activity_ids": [i["id"] for i in r["issues"]],
    }


def answer(system: str, user: str) -> dict:
    if system.startswith("You answer a researcher's questions"):  # 研究问答（C1）
        return ask_answer(user)
    if system == EXPAND_PROMPT:
        rows = json.loads(user)["activities"]
        return {"results": [{"id": a["id"], "queries": [a["activity"]]} for a in rows]}
    if '"tier1"' in system:  # 分类
        rows = json.loads(user)["activities"]
        return {
            "results": [
                {
                    "id": a["id"],
                    "tier1": _tier1(a["activity"]),
                    "scope": "commute"
                    if "commute" in a["activity"].lower()
                    else "service",
                    "flow_type": "input",
                }
                for a in rows
            ]
        }
    # 排序：候选按 “C01 | …” 一行一个列在 prompt 里
    n = len(re.findall(r"^C\d+ \|", user, flags=re.MULTILINE))
    if n == 0:
        return {"candidates": [], "no_suitable_factor": True, "reason": "No candidate."}
    return {
        "candidates": [
            {
                "rank": r,
                "id": f"C{r:02d}",
                "reason": "E2E pick",
                "confidence": 1.05 - r / 10,
            }
            for r in range(1, min(n, 2) + 1)
        ]
    }


# ---- “发出去的邮件”：只记下来，给测试读 ----
OUTBOX: list[dict[str, str]] = []


def keep_reset_link(to: str, name: str, link: str) -> None:
    OUTBOX.append({"to": to, "name": name, "link": link})


def last_reset_link(email: str) -> dict[str, str | None]:
    """测试专用：这个邮箱最近收到的重置链接（没有 → link 为空）。"""
    sent = [m for m in OUTBOX if m["to"].lower() == email.lower()]
    return {"link": sent[-1]["link"] if sent else None}


def prepare() -> None:
    engine = make_engine(os.environ["DATABASE_URL"])
    Base.metadata.create_all(engine)
    with Session(engine) as s:
        import_factors(
            s,
            factors_csv=SAMPLES / "factors_sample.csv",
            categories_csv=SAMPLES / "impact_categories_sample.csv",
            impacts_csv=SAMPLES / "factor_impacts_sample.csv",
        )
        s.add(
            AppUser(
                name="E2E Admin",
                email=E2E_EMAIL,
                role=UserRole.ADMIN,
                password_hash=hash_password(E2E_PASSWORD),
            )
        )
        s.commit()
    engine.dispose()


if __name__ == "__main__":
    prepare()
    app.dependency_overrides[get_llm_factory] = lambda: lambda: FakeLLM(answer)
    auth_api.send_reset_link = keep_reset_link  # 接口里用的是导入进来的名字，换这个
    app.add_api_route("/api/v1/e2e/outbox", last_reset_link, methods=["GET"])
    uvicorn.run(app, host="127.0.0.1", port=int(os.getenv("E2E_API_PORT", "8000")))
