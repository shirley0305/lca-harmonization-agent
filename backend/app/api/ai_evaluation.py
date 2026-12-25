"""AI evaluation 页（12/20，11 号计划第 ③ 项）：把评估脚本的结果交给页面——Agent 的建议能信到什么程度。

数据从哪来：评估脚本（scripts/evaluate_calibration.py、analyze_badcases.py、evaluate_harmonization.py、
llm_trace_report.py --per-run、evaluate_matching.py --learning-curve / --industry-transfer、
evaluate_report.py --publish）把**只有汇总数字**的
结果写进 docs/evaluation/*.json（没有活动名、客户信息，可以公开，也随仓库和镜像发布）。
这里只读这些文件、原样交给页面；页面负责挑出要展示的部分。重新跑评估 → 文件变了 → 页面跟着变，不用改代码。

为什么不在请求时现算：评估要用专家答案（私有数据，不在服务器上）而且要调用 LLM，只能在本机跑；
页面展示的是“这个 Agent 的能力”，不是某一份研究的结果，所以每个人看到的都一样。

某个文件不存在（还没跑过那项评估）→ 那一节是 null，页面显示“还没测”；文件坏了也只当没有，不让整页出错。
"""

import json
import logging
from pathlib import Path

from fastapi import APIRouter
from pydantic import BaseModel

from app.db import SessionDep
from app.usage import usage

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api/v1", tags=["ai-evaluation"])

ROOT = Path(__file__).resolve().parents[3]
EVAL_DIR = ROOT / "docs" / "evaluation"
FILES = {
    "calibration": "calibration.json",
    "badcases": "badcases.json",
    "harmonization": "harmonization.json",
    "run_costs": "run_costs.json",
    "memory": "memory_generalization.json",
    "report": "report_draft.json",  # 12/21 报告草稿：三种写作设置的核对结果和花费（scripts/evaluate_report.py --publish）
}


class AiEvaluationOut(BaseModel):
    # 哪个模型的结果（错题归因用的模型；校准按它挑同一个模型的那一组）
    model: str | None
    calibration: dict | None
    badcases: dict | None
    harmonization: dict | None
    run_costs: dict | None
    memory: dict | None
    report: dict | None = None


def _read(name: str) -> dict | None:
    path = EVAL_DIR / name
    if not path.is_file():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as e:
        logger.warning("Evaluation file %s could not be read: %s", path, e)
        return None
    return data if isinstance(data, dict) else None


@router.get("/ai-evaluation", response_model=AiEvaluationOut)
def ai_evaluation() -> AiEvaluationOut:
    data = {key: _read(name) for key, name in FILES.items()}
    model = (data["badcases"] or {}).get("model")
    calibration = data["calibration"]
    if calibration is not None:
        models = calibration.get("models") or {}
        # 只交一个模型的校准结果：和错题归因同一个模型；没有就取第一个
        chosen = model if model in models else next(iter(models), None)
        model = model or chosen
        calibration = (
            {"date": calibration.get("date"), "model": chosen, **models[chosen]}
            if chosen
            else None
        )
    run_costs = data["run_costs"]
    if run_costs is not None:
        run_costs = {k: v for k, v in run_costs.items() if k != "run_rows"}
    return AiEvaluationOut(
        model=model,
        calibration=calibration,
        badcases=data["badcases"],
        harmonization=data["harmonization"],
        run_costs=run_costs,
        memory=data["memory"],
        report=data["report"],
    )


@router.get("/ai-evaluation/usage")
def ai_evaluation_usage(session: SessionDep) -> dict:
    """12/23 使用指标：从这个系统的审核决定现算（不是评估文件）；只有计数和比例（app/usage.py）。"""
    return usage(session)
