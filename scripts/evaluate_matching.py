"""评估因子匹配（PoC 第二步的正式版）：用专家在 Matrix EF sheet 选的因子当答案。

用法（本机；需要已导入因子库的 data/app.db，以及 data/private/ 下的干净数据集）：
  uv run scripts/evaluate_matching.py --retrieval-only                  # 只测 BM25 检索召回率，不调用 LLM
  uv run scripts/evaluate_matching.py --retrieval-only --expand         # 检索召回率，带系统的 LLM 查询扩展（只调扩展，约 19 次；有缓存就不调）
  uv run scripts/evaluate_matching.py --subset sample                   # 样例合同：完整流水线（会调用 LLM）
  uv run scripts/evaluate_matching.py                                   # 全部 362 个活动
  uv run scripts/evaluate_matching.py --memory-folds 5                 # 纠错记忆（S2）的效果：5 折模拟
  uv run scripts/evaluate_matching.py --learning-curve                 # 学习曲线：审核过的合同越多，没见过的活动越准吗（12/20）
  uv run scripts/evaluate_matching.py --industry-transfer              # 跨行业：只用别的行业的纠正，新行业能用上吗（12/20）
  加 --show-misses 列出没检索到 / 没选对的活动；加 --fresh 不用缓存重新问 LLM
  uv run scripts/evaluate_matching.py --check                           # 回归检查：和基线比，变差就失败（退出码 1）
  uv run scripts/evaluate_matching.py --update-baseline                 # 把这次结果存为新基线（scripts/eval_baseline.json）
  uv run scripts/evaluate_matching.py --review openai --check           # 复核 Agent 实验：第二个模型复核没把握的第 1 名
  加 --baseline 文件 换一个基线文件（例如先存一份“关掉思考模式”的基线，再比加了复核的）

复核 Agent（12/7 实验）：--review 后面写 data/private/compare_models.json 里的模型 label。
排序给出 Top-3 后，第 1 名置信度 < 0.9 的再让这个模型看一遍候选和理由，不同意就换第 1 名（app/agent/match.py 的 REVIEW_PROMPT）。
它的回答和排序的回答存在同一个缓存文件里（key 含模型名，互不影响）。

回归检查（12/7）：改了检索、prompt、匹配流水线以后跑一次 --check，防止“改坏了却不知道”。
- 和单元测试同一个思路，只是守的是“AI 的准确率”而不是“代码的对错”
- 代码和 prompt 没变时，LLM 的回答全部来自缓存 → 不花钱、结果和基线完全一样；改了 prompt 才会真的问 LLM
- 总分（召回、Top-1、Top-3）比基线低超过容差（默认 2 个百分点：同一设置三次运行相差约 2 点）就失败，
  并列出“以前对、现在错”的活动编号，方便用 --show-misses 看原因
- 只能在本机跑：专家答案和 ecoinvent 因子是私有数据，不进仓库，所以 CI 里跑不了（CI 测的是比较逻辑本身）
- 基线只存活动编号（A0001…）和结果代码，没有活动名、没有客户信息，可以进仓库

纠错记忆模拟（--memory-folds N）：活动按编号固定分成 N 份；每次用其他 N−1 份的专家选择当“研究员过去的纠正”
（写进 correction_memory），匹配剩下的一份。同一份活动先不带记忆、再带记忆各跑一次（查询扩展的分批相同，
不带记忆的排序问题和以前一字不差 → 大多从缓存来），两次的差别只来自记忆。结果按“有原题记忆 / 只有相似记忆 / 没有”分组。
评估活动按“活动名 + 单位”去过重，所以原题记忆很少；同一活动在多个合同里重复出现时，真实使用中第一次纠正后
以后都会命中原题——脚本另外报告这类活动有多少（不调用 LLM）。

完整流水线 = 系统里的 run_matching（查询扩展 → 检索 → Top-3 → 防编造 → 存表），
在内存数据库里跑：因子库从 data/app.db 复制过来，真实数据库不会被改动。
LLM 的回答缓存在 outputs/match_llm_cache.json：同样的问题只问一次，重跑不再请求，结果可复现。
判分（同 PoC，只报严格命中率）：ecoinvent 按名称（忽略地区），SEFR / 文献按同义组（factor_aliases.csv）。
"""

import argparse
import csv
import hashlib
import json
import os
import re
import sys
import threading
from collections import Counter
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from dotenv import load_dotenv
from sqlalchemy import insert, select
from sqlalchemy.orm import Session

from app.agent import match, match_graph
from app.agent.llm import LLMClient, OpenAICompatibleClient, llm_from_env
from app.agent.match import MatchItem, expand_prompt, parse_expansions
from app.agent.match_graph import run_matching
from app.agent.memory import activity_key, load_memories, recall
from app.agent.retrieve import factor_index
from app.agent.scrub import scrub
from app.db import Base, SessionLocal, make_engine
from app.models import (
    Activity,
    CorrectionMemory,
    Datapoint,
    EfMapping,
    EmissionFactor,
    FactorSource,
    Project,
)
from app.units import standardize

DATA = ROOT / "data" / "private"
OUT = ROOT / "outputs"
BASELINE = ROOT / "scripts" / "eval_baseline.json"
# 每个活动的结果代码（从好到差）：1 = Top-1 对；3 = Top-3 里有；r = 检索到了但没选进 Top-3；
# x = 检索都没检索到；f = 请求失败（不算答错，不进准确率的分母）
RANK = {"1": 4, "3": 3, "r": 2, "x": 1, "f": 0}


def read_csv(name: str) -> list[dict]:
    with open(DATA / name, encoding="utf-8") as f:
        return list(csv.DictReader(f))


def usable(system: str, user: str, answer: dict) -> bool:
    """回答能不能用：不能用的不缓存（否则流水线重试时又从缓存拿到同一个坏回答）。

    排序回答用系统自己的 parse_ranking 检查（候选条数从 prompt 里数出来，编号只看范围）；
    查询扩展的回答 parse_expansions 会跳过坏的条目，只要求是非空的 JSON 对象。
    """
    if not isinstance(answer, dict) or not answer:
        return False
    if system == match.RANK_PROMPT:
        n = len(re.findall(r"^C\d{2} \|", user, flags=re.MULTILINE))
        candidates = [SimpleNamespace(id=k) for k in range(n)]
        return match.parse_ranking(answer, candidates) is not None
    if system == match.REVIEW_PROMPT:
        n = len(re.findall(r"^C\d{2} \|", user, flags=re.MULTILINE))
        candidates = [SimpleNamespace(id=k) for k in range(n)]
        return match.parse_review(answer, candidates) is not None
    return True


class CachingLLM:
    """评估专用：把 LLM 的回答按（模型 + 两段 prompt）的哈希存进文件；同样的问题不再请求。

    11/5 修了两个问题：
    - --fresh 以前从空缓存开始、保存时整个文件被这次的回答覆盖（别的子集、别的折的回答都丢了）；
      现在 --fresh 只是不读旧回答，新回答合并进文件
    - 回答以前先缓存再校验：坏回答进了缓存，重试拿到的还是它；现在只缓存 usable() 的回答
    保存时先读一遍文件再合并，同一次运行里的两个 CachingLLM（查询扩展、完整流水线）不会互相覆盖。
    """

    def __init__(self, inner: LLMClient, path: Path, fresh: bool = False):
        self.inner, self.path, self.model = inner, path, inner.model
        # 服务商的额外参数（如关掉思考模式）也算进缓存的 key：开 / 关思考的回答分开存，互不覆盖
        self.variant = getattr(inner, "extra_body", None)
        self.cache = self._read()
        self.fresh = fresh
        self.asked: set[str] = set()  # --fresh 时这次已经问过的（同一次运行里仍然复用）
        self.hits = 0
        self.rejected = 0  # 不能用、没缓存的回答
        self._lock = threading.Lock()  # 排序节点用多个线程同时问

    def _read(self) -> dict:
        return json.loads(self.path.read_text("utf-8")) if self.path.exists() else {}

    def complete_json(self, system: str, user: str) -> tuple[dict, int]:
        parts = [self.model, system, user]
        if self.variant:  # 没有额外参数时 key 和以前一样，旧缓存照常能用
            parts.insert(1, json.dumps(self.variant, sort_keys=True))
        key = hashlib.sha256(json.dumps(parts).encode()).hexdigest()
        with self._lock:
            if key in self.cache and (not self.fresh or key in self.asked):
                self.hits += 1
                return self.cache[key], 0
        answer, tokens = self.inner.complete_json(system, user)  # 出错时不缓存
        with self._lock:
            if usable(system, user, answer):
                self.cache[key] = answer
                self.asked.add(key)
            else:
                self.rejected += 1
        return answer, tokens

    def save(self) -> None:
        self.path.parent.mkdir(exist_ok=True)
        with self._lock:
            merged = {**self._read(), **self.cache}
            tmp = self.path.with_suffix(".tmp")
            tmp.write_text(json.dumps(merged, ensure_ascii=False), "utf-8")
            tmp.replace(self.path)  # 写一半中断也不会留下坏文件
            self.cache = merged


def copy_factor_library(target: Session) -> None:
    """因子表从真实数据库复制到评估用的内存数据库（只读真实数据库）。"""
    with SessionLocal() as source:
        for model in (FactorSource, EmissionFactor):
            cols = [c.name for c in model.__table__.columns]
            rows = [
                dict(zip(cols, r, strict=True))
                for r in source.execute(select(*model.__table__.columns))
            ]
            target.execute(insert(model), rows)
    target.commit()


def system_expansions(acts: list[dict]) -> dict[str, list[str]]:
    """和 run_matching 的 prepare + expand 一样分组、分批地问 LLM，返回 活动编号 → 检索关键词。

    分组方式和完整流水线一致（同名、同标准单位、同方向合并），所以两边共用同一份 LLM 缓存。
    """
    llm = CachingLLM(llm_from_env(fallback=False), OUT / "match_llm_cache.json")
    items: list[MatchItem] = []
    item_of: dict[str, int] = {}
    seen: dict[tuple, int] = {}
    for a in acts:
        _, std_unit = standardize(1.0, a["unit"])
        name, unit = scrub(a["activity"]), std_unit or a["unit"]
        key = (name.lower(), unit, a["io"] or None)
        if key not in seen:
            seen[key] = len(items) + 1
            items.append(MatchItem(seen[key], name, unit, a["io"] or None))
        item_of[a["activity_id"]] = seen[key]
    by_item: dict[int, list[str]] = {}
    try:
        for start in range(0, len(items), match_graph.EXPAND_BATCH):
            batch = items[start : start + match_graph.EXPAND_BATCH]
            answer, _ = llm.complete_json(match.EXPAND_PROMPT, expand_prompt(batch))
            by_item.update(parse_expansions(answer, batch))
    finally:
        llm.save()
    return {aid: by_item.get(i, []) for aid, i in item_of.items()}


def fold_of(activity_id: str, folds: int) -> int:
    """活动编号 → 第几份（固定的：同样的编号每次分到同一份，结果可复现）。"""
    return int(hashlib.sha256(activity_id.encode()).hexdigest(), 16) % folds


def add_memories(
    session: Session, acts: list[dict], answers: dict[str, list[str]]
) -> int:
    """把这些活动的专家选择写成纠错记忆（模拟研究员在以前的研究里改过）。返回写了几条。

    专家给过几个因子时用第一个；规范化后同名同单位的只记第一条（和系统的唯一约束一样）。
    """
    id_of = dict(session.execute(select(EmissionFactor.code, EmissionFactor.id)).all())
    seen: set[tuple[str, str]] = set()
    for a in acts:
        factor_id = next(
            (id_of[c] for c in answers[a["activity_id"]] if c in id_of), None
        )
        if factor_id is None:
            continue
        _, std_unit = standardize(1.0, a["unit"])
        key = activity_key(
            Activity(raw_name=a["activity"], unit=a["unit"], std_unit=std_unit)
        )
        if not key[0] or key in seen:
            continue
        seen.add(key)
        session.add(
            CorrectionMemory(
                factor_id=factor_id,
                activity_name_norm=key[0],
                activity_name=scrub(a["activity"]),
                unit=key[1],
                updated_by="evaluation",
            )
        )
    session.flush()
    return len(seen)


def match_and_score(
    acts: list[dict],
    llm: "CachingLLM",
    truth: dict[str, set[str]],
    identity,
    names: dict[str, str],
    answers: dict[str, list[str]],
    memory_from: list[dict] | None = None,
    reviewer: LLMClient | None = None,
) -> tuple[list[dict], object]:
    """内存数据库里跑一次系统的 run_matching 并逐条打分。memory_from：这些活动的专家选择先写成纠错记忆。"""
    engine = make_engine("sqlite://")
    Base.metadata.create_all(engine)
    with Session(engine) as session:
        copy_factor_library(session)
        if memory_from:
            add_memories(session, memory_from, answers)
        memories = load_memories(session)
        dp = Datapoint(project=Project(name="eval"), name="eval")
        session.add(dp)
        session.flush()
        rows = {}
        for a in acts:
            _, std_unit = standardize(1.0, a["unit"])
            rows[a["activity_id"]] = Activity(
                datapoint_id=dp.id,
                raw_name=a["activity"],
                name_scrubbed=a["activity"],
                unit=a["unit"],
                std_unit=std_unit,
                flow_type=a["io"] or None,
            )
        session.add_all(rows.values())
        session.flush()
        result = run_matching(session, dp.id, llm, reviewer=reviewer)

        code_of = {f.id: f.code for f in session.scalars(select(EmissionFactor))}
        cand_of = {
            aid: result.candidates[item]
            for item, aids in result.members.items()
            for aid in aids
        }
        out_rows = []
        for a in acts:
            activity = rows[a["activity_id"]]
            mapping = session.scalars(
                select(EfMapping).where(EfMapping.activity_id == activity.id)
            ).one()
            picks = [code_of[s.factor_id] for s in mapping.suggestions]
            t = truth[a["activity_id"]]
            found = recall(
                scrub(a["activity"]), activity.std_unit or activity.unit, memories
            )
            out_rows.append(
                {
                    "activity_id": a["activity_id"],
                    "activity": a["activity"],
                    "unit": a["unit"],
                    "expert": "; ".join(
                        names.get(c, c) for c in answers[a["activity_id"]]
                    ),
                    "agent_1": names.get(picks[0], "") if picks else "",
                    "agent_2": names.get(picks[1], "") if len(picks) > 1 else "",
                    "agent_3": names.get(picks[2], "") if len(picks) > 2 else "",
                    "confidence_1": mapping.suggestions[0].confidence if picks else "",
                    "reviewer_changed": bool(picks)
                    and mapping.suggestions[0].reason.startswith("Reviewer:"),
                    "no_suitable": mapping.no_suitable_factor,
                    # 请求失败（没给出建议）不算答错：单独计数，不进准确率的分母（NFR-10）
                    "failed": not picks and not mapping.no_suitable_factor,
                    "retrieved": bool(
                        t & {identity(c.code) for c in cand_of[activity.id]}
                    ),
                    "top1": bool(picks) and identity(picks[0]) in t,
                    "top3": any(identity(c) in t for c in picks),
                    "memory": "exact"
                    if found.exact
                    else "similar"
                    if found.similar
                    else "none",
                }
            )
    engine.dispose()
    return out_rows, result


def score(rows: list[dict]) -> tuple[int, int, int, int]:
    """(答了的条数, Top-1 命中, Top-3 命中, 失败条数)"""
    answered = [r for r in rows if not r["failed"]]
    return (
        len(answered),
        sum(r["top1"] for r in answered),
        sum(r["top3"] for r in answered),
        len(rows) - len(answered),
    )


def pct(hit: int, n: int) -> str:
    return f"{hit}/{n} = {hit / n:.0%}" if n else "-"


# ---------- 回归检查（--check / --update-baseline） ----------


def reviewer_from_config(label: str) -> OpenAICompatibleClient:
    """复核用的模型：从 data/private/compare_models.json 里按 label 找（key 在 .env，配置里只写变量名）。"""
    models = json.loads((DATA / "compare_models.json").read_text("utf-8"))
    found = [m for m in models if m["label"] == label]
    if not found:
        sys.exit(f"No model labelled {label!r} in data/private/compare_models.json.")
    m = found[0]
    load_dotenv()
    key = os.getenv(m["api_key_env"])
    if not key:
        sys.exit(f"{m['api_key_env']} is not set in .env.")
    return OpenAICompatibleClient(
        m["base_url"], key, m["model"], m.get("temperature", 0), m.get("extra_body")
    )


def outcome_code(row: dict) -> str:
    if row["failed"]:
        return "f"
    if row["top1"]:
        return "1"
    if row["top3"]:
        return "3"
    return "r" if row["retrieved"] else "x"


def summarize_outcome(rows: list[dict]) -> dict:
    """一次评估的结果：三个总分（百分比）+ 每个活动的结果代码。"""
    codes = {r["activity_id"]: outcome_code(r) for r in rows}
    answered = [c for c in codes.values() if c != "f"]
    n = len(codes)

    def rate(hit: int, total: int) -> float:
        return round(100 * hit / total, 1) if total else 0.0

    return {
        "activities": n,
        "failed": n - len(answered),
        "recall": rate(sum(c in "13r" for c in codes.values()), n),
        "top1": rate(sum(c == "1" for c in answered), len(answered)),
        "top3": rate(sum(c in "13" for c in answered), len(answered)),
        "per_activity": dict(sorted(codes.items())),
    }


def compare_to_baseline(
    baseline: dict, current: dict, tolerance: float = 2.0
) -> tuple[bool, list[str]]:
    """(通过没有, 报告的每一行)。总分比基线低超过 tolerance 个百分点 = 不通过。"""
    if set(baseline["per_activity"]) != set(current["per_activity"]):
        message = (
            f"The baseline has {baseline['activities']} activities, this run has "
            f"{current['activities']}: run the same set (no --subset / --limit) to compare."
        )
        return False, [message]
    if current["failed"] > 0.05 * current["activities"]:
        message = (
            f"{current['failed']} requests failed - not comparable; run again "
            "(cached answers are reused)."
        )
        return False, [message]
    ok, lines = True, []
    for key, label in (("recall", "Recall"), ("top1", "Top-1"), ("top3", "Top-3")):
        before, now = baseline[key], current[key]
        worse = now < before - tolerance
        ok = ok and not worse
        mark = "WORSE" if worse else "ok"
        lines.append(
            f"{label:7s} {before:5.1f}% -> {now:5.1f}%  ({now - before:+.1f})  {mark}"
        )
    old, new = baseline["per_activity"], current["per_activity"]
    broke = sorted(a for a in old if RANK[new[a]] < RANK[old[a]])
    fixed = sorted(a for a in old if RANK[new[a]] > RANK[old[a]])
    lines.append(f"{len(broke)} activities got worse, {len(fixed)} got better.")
    if broke:
        shown = ", ".join(f"{a} ({old[a]}->{new[a]})" for a in broke[:20])
        lines.append(f"  worse: {shown}" + (" ..." if len(broke) > 20 else ""))
    return ok, lines


def memory_simulation(acts, answers, folds, llm, truth, identity, names) -> None:
    """--memory-folds：每份活动不带记忆、带记忆各跑一次，按记忆类型分组比较。"""
    before, after = {}, {}
    for k in range(folds):
        test = [a for a in acts if fold_of(a["activity_id"], folds) == k]
        others = [a for a in acts if fold_of(a["activity_id"], folds) != k]
        print(
            f"fold {k + 1}/{folds}: {len(test)} activities, memory from {len(others)}"
        )
        try:
            plain, _ = match_and_score(test, llm, truth, identity, names, answers)
            remembered, _ = match_and_score(
                test, llm, truth, identity, names, answers, memory_from=others
            )
        finally:
            llm.save()
        before.update({r["activity_id"]: r for r in plain})
        after.update({r["activity_id"]: r for r in remembered})

    print(
        f"\n{llm.hits} answers from cache, {llm.rejected} unusable answers not cached"
    )
    print(
        "group            n    without memory (Top-1 | Top-3)      with memory (Top-1 | Top-3)"
    )
    for group in ("exact", "similar", "none", "all"):
        ids = [i for i, r in after.items() if group == "all" or r["memory"] == group]
        b = score([before[i] for i in ids])
        a = score([after[i] for i in ids])
        print(
            f"{group:10s} {len(ids):5d}    {pct(b[1], b[0]):>14s} | {pct(b[2], b[0]):>14s}"
            f"    {pct(a[1], a[0]):>14s} | {pct(a[2], a[0]):>14s}"
        )
    failed = sum(r["failed"] for r in after.values()) + sum(
        r["failed"] for r in before.values()
    )
    if failed > 0.05 * 2 * len(acts):
        print(
            f"WARNING: {failed} failed requests - run again (cached answers are reused)."
        )

    OUT.mkdir(exist_ok=True)
    path = OUT / "matching_eval_memory.csv"
    with open(path, "w", newline="", encoding="utf-8") as f:
        fields = ["activity_id", "activity", "unit", "memory", "expert"]
        w = csv.DictWriter(
            f,
            fields
            + [
                "before_1",
                "before_top1",
                "before_top3",
                "after_1",
                "after_top1",
                "after_top3",
            ],
        )
        w.writeheader()
        for i, r in after.items():
            w.writerow(
                {k: r[k] for k in fields}
                | {
                    "before_1": before[i]["agent_1"],
                    "before_top1": before[i]["top1"],
                    "before_top3": before[i]["top3"],
                    "after_1": r["agent_1"],
                    "after_top1": r["top1"],
                    "after_top3": r["top3"],
                }
            )
    print(f"details: {path}")


# ---------- 12/20：学习曲线、跨行业泛化（结果只存汇总数字到 docs/evaluation/memory_generalization.json）----------

GENERALIZATION = ROOT / "docs" / "evaluation" / "memory_generalization.json"
CURVE_STEPS = (0, 1, 3, 6, 12, 24)  # 模拟研究员已经审核了几份合同（共 24 份）
INDUSTRIES = ("cleaning", "security", "professional")


def contract_order(sources: dict[str, list[str]]) -> list[str]:
    """所有合同排一个固定的“审核顺序”：按文件名的哈希打乱（三个行业混在一起，每次都一样）。"""
    files = sorted({f for fs in sources.values() for f in fs})
    return sorted(files, key=lambda f: hashlib.sha256(f.encode()).hexdigest())


def curve_sets(
    acts: list[dict], sources: dict[str, list[str]], steps=CURVE_STEPS, folds: int = 5
) -> tuple[list[dict], dict[int, list[dict]]]:
    """(考试题, 每一步的记忆来源)。

    考试题 = 第 0 份（fold_of）的活动，固定不变；记忆只来自其余活动里、出现在前 k 份合同中的
    （研究员审核那 k 份合同时改过的）。考试题自己从不进记忆 → 量的是“没见过的活动”能不能受益。
    """
    test = [a for a in acts if fold_of(a["activity_id"], folds) == 0]
    pool = [a for a in acts if fold_of(a["activity_id"], folds) != 0]
    order = contract_order(sources)
    memory = {}
    for k in steps:
        seen = set(order[:k])
        memory[k] = [a for a in pool if seen & set(sources.get(a["activity_id"], []))]
    return test, memory


def industry_sets(acts: list[dict], industry: str) -> tuple[list[dict], list[dict]]:
    """(只属于这个行业的活动, 完全不属于这个行业的活动 = 记忆来源)。跨行业出现的活动两边都不放。"""
    test = [a for a in acts if a["industry"] == industry]
    others = [a for a in acts if industry not in a["industry"].split(";")]
    return test, others


def _rates(rows: list[dict]) -> dict:
    answered, top1, top3, failed = score(rows)
    return {
        "activities": len(rows),
        "failed": failed,
        "top1": round(100 * top1 / answered, 1) if answered else None,
        "top3": round(100 * top3 / answered, 1) if answered else None,
    }


def _save_generalization(key: str, value) -> None:
    data = (
        json.loads(GENERALIZATION.read_text("utf-8")) if GENERALIZATION.exists() else {}
    )
    data[key] = value | {"date": datetime.now(UTC).date().isoformat()}
    GENERALIZATION.parent.mkdir(parents=True, exist_ok=True)
    GENERALIZATION.write_text(json.dumps(data, indent=1) + "\n", encoding="utf-8")
    print(f"saved: {GENERALIZATION.relative_to(ROOT)}")


def learning_curve(acts, answers, llm, truth, identity, names) -> None:
    sources = {
        r["activity_id"]: [s for s in r["source_files"].split(";") if s]
        for r in read_csv("activity_sources.csv")
    }
    test, memory = curve_sets(acts, sources)
    total = len(contract_order(sources))
    points = []
    for k, mem in memory.items():
        print(f"{k:2d}/{total} contracts reviewed: memory from {len(mem)} activities …")
        try:
            rows, _ = match_and_score(
                test, llm, truth, identity, names, answers, memory_from=mem or None
            )
        finally:
            llm.save()
        r = _rates(rows) | {
            "contracts_reviewed": k,
            "memory_activities": len(mem),
            "with_similar_memory": sum(x["memory"] != "none" for x in rows),
        }
        points.append(r)
        print(
            f"   Top-1 {r['top1']}%  Top-3 {r['top3']}%  ({r['with_similar_memory']} test activities had a similar correction)"
        )
    _save_generalization(
        "learning_curve",
        {"test_activities": len(test), "contracts": total, "points": points},
    )


def industry_transfer(acts, answers, llm, truth, identity, names) -> None:
    result = {}
    for industry in INDUSTRIES:
        test, others = industry_sets(acts, industry)
        print(
            f"{industry}: {len(test)} activities, memory from {len(others)} in other industries …"
        )
        try:
            plain, _ = match_and_score(test, llm, truth, identity, names, answers)
            moved, _ = match_and_score(
                test, llm, truth, identity, names, answers, memory_from=others
            )
        finally:
            llm.save()
        result[industry] = {
            "without_memory": _rates(plain),
            "memory_from_other_industries": _rates(moved)
            | {"with_similar_memory": sum(x["memory"] != "none" for x in moved)},
        }
        print(f"   without memory {result[industry]['without_memory']}")
        print(
            f"   other-industry memory {result[industry]['memory_from_other_industries']}"
        )
    _save_generalization("industry_transfer", result)


def recurring_activities(acts: list[dict]) -> None:
    """同一活动（名字 + 单位）出现在几个合同里：出现 ≥ 2 次的，真实使用中第一次纠正后以后都命中原题。"""
    sources = {
        r["activity_id"]: [s for s in r["source_files"].split(";") if s]
        for r in read_csv("activity_sources.csv")
    }
    ids = [a["activity_id"] for a in acts]
    occurrences = sum(len(sources.get(i, [])) for i in ids)
    repeated = [i for i in ids if len(sources.get(i, [])) >= 2]
    later = sum(len(sources[i]) - 1 for i in repeated)
    print(
        f"\nrecurring activities: {len(repeated)}/{len(ids)} appear in 2+ source files; "
        f"of {occurrences} activity occurrences, {later} ({later / occurrences:.0%}) come after "
        "the first one and would get an exact memory once it is corrected"
    )


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument(
        "--retrieval-only", action="store_true", help="只测 BM25 检索召回率，不调用 LLM"
    )
    ap.add_argument(
        "--subset",
        choices=["all", "sample", "cleaning", "security", "professional"],
        default="all",
    )
    ap.add_argument("--limit", type=int)
    ap.add_argument("--show-misses", action="store_true")
    ap.add_argument("--fresh", action="store_true", help="不用缓存，全部重新问 LLM")
    ap.add_argument(
        "--expand-batch",
        type=int,
        help="查询扩展每次问几条（系统默认 20；PoC 是 1，即每条单独问）——用来对比召回率",
    )
    ap.add_argument(
        "--poc-expansions",
        action="store_true",
        help="和 --retrieval-only 一起用：检索时用 PoC 缓存的 LLM 关键词（outputs/expansions.json），不调用 LLM",
    )
    ap.add_argument(
        "--expand",
        action="store_true",
        help="和 --retrieval-only 一起用：检索时带上系统的 LLM 查询扩展（和完整流水线同一份缓存）",
    )
    ap.add_argument(
        "--memory-folds",
        type=int,
        metavar="N",
        help="纠错记忆（S2）的效果：N 折模拟（会调用 LLM，见文件开头说明）",
    )
    ap.add_argument(
        "--check",
        action="store_true",
        help="回归检查：和基线比，变差就失败（退出码 1）",
    )
    ap.add_argument(
        "--update-baseline", action="store_true", help="把这次结果存为新基线"
    )
    ap.add_argument(
        "--tolerance", type=float, default=2.0, help="回归检查的容差（百分点）"
    )
    ap.add_argument(
        "--baseline",
        type=Path,
        default=BASELINE,
        help="基线文件（默认 scripts/eval_baseline.json）",
    )
    ap.add_argument(
        "--review",
        metavar="LABEL",
        help="复核 Agent：compare_models.json 里的模型 label",
    )
    ap.add_argument(
        "--learning-curve",
        action="store_true",
        help="学习曲线：审核过 0–24 份合同后，没见过的活动准确率（会调用 LLM）",
    )
    ap.add_argument(
        "--industry-transfer",
        action="store_true",
        help="跨行业：只用其他行业的纠正当记忆（会调用 LLM）",
    )
    args = ap.parse_args()
    if args.expand_batch:
        match_graph.EXPAND_BATCH = args.expand_batch  # 只改这次评估，不改系统默认值

    acts = read_csv("activities.csv")
    answers = {
        r["activity_id"]: r["expert_factor_ids"].split(";")
        for r in read_csv("answers.csv")
    }
    alias = {
        fid: g["group"]
        for g in read_csv("factor_aliases.csv")
        for fid in g["factor_ids"].split(";")
    }
    if args.subset == "sample":  # 样例合同的关键字放在 data/private（客户名不写进代码）
        key = (DATA / "sample_source.txt").read_text(encoding="utf-8").strip()
        sources = {
            r["activity_id"]: r["source_files"]
            for r in read_csv("activity_sources.csv")
        }
        acts = [a for a in acts if key in sources[a["activity_id"]]]
    elif args.subset != "all":
        acts = [a for a in acts if args.subset in a["industry"]]
    acts = acts[: args.limit]

    with SessionLocal() as session:
        # 每个因子编号的名称（专家答案可能是 ecoinvent 的另一个地区版本，不在索引的代表因子里）
        names = {
            code: name
            for code, name in session.execute(
                select(EmissionFactor.code, EmissionFactor.name)
            )
        }

    def identity(code: str) -> str:
        """比较用的“身份”：ecoinvent 按名称（忽略地区），SEFR / 文献按同义组或编号。"""
        if code.startswith("E"):
            return "E:" + names.get(code, code)
        return "G:" + alias.get(code, code)

    truth = {
        a["activity_id"]: {identity(c) for c in answers[a["activity_id"]]} for a in acts
    }
    n = len(acts)

    if args.retrieval_only:
        with SessionLocal() as session:
            index = factor_index(session)
        expansions = {}
        if args.poc_expansions:
            expansions = json.loads((OUT / "expansions.json").read_text("utf-8"))
        elif args.expand:
            expansions = system_expansions(acts)
        hits = []
        for a in acts:
            queries = expansions.get(a["activity_id"], ())
            _, std_unit = standardize(1.0, a["unit"])  # 和系统一样用标准单位检索
            found = index.search(scrub(a["activity"]), std_unit or a["unit"], queries)
            if truth[a["activity_id"]] & {identity(c.code) for c in found}:
                hits.append(a)
        label = (
            "BM25 + PoC's cached LLM queries"
            if args.poc_expansions
            else "BM25 + system LLM queries"
            if args.expand
            else "BM25"
        )
        print(
            f"{n} activities; {label} retrieval recall: {len(hits)}/{n} = {len(hits) / n:.0%}"
        )
        totals = Counter(i for a in acts for i in a["industry"].split(";"))
        got = Counter(i for a in hits for i in a["industry"].split(";"))
        for ind, total in sorted(totals.items()):
            print(f"  {ind}: {got[ind]}/{total}")
        if args.show_misses:
            for a in acts:
                if a not in hits:
                    expert = "; ".join(
                        names.get(c, c)[:60] for c in answers[a["activity_id"]]
                    )
                    print(f"  x {a['activity'][:55]:55s} <- expert: {expert}")
        return

    # ---- 完整流水线：内存数据库 + 系统里的 run_matching ----
    llm = CachingLLM(
        llm_from_env(fallback=False), OUT / "match_llm_cache.json", fresh=args.fresh
    )
    if args.learning_curve:
        learning_curve(acts, answers, llm, truth, identity, names)
        return
    if args.industry_transfer:
        industry_transfer(acts, answers, llm, truth, identity, names)
        return
    if args.memory_folds:
        memory_simulation(acts, answers, args.memory_folds, llm, truth, identity, names)
        recurring_activities(acts)
        return
    print(f"Matching {n} activities with {llm.model} …")
    reviewer = None
    if args.review:
        reviewer = CachingLLM(
            reviewer_from_config(args.review), OUT / "match_llm_cache.json"
        )
        print(f"  with {reviewer.model} reviewing first picks below 90% confidence")
    try:
        out_rows, result = match_and_score(
            acts, llm, truth, identity, names, answers, reviewer=reviewer
        )
    finally:
        llm.save()
        if reviewer:
            reviewer.save()
    answered, top1, top3, failed = score(out_rows)
    recall_hits = sum(r["retrieved"] for r in out_rows)

    OUT.mkdir(exist_ok=True)
    with open(OUT / "matching_eval.csv", "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, list(out_rows[0]))
        w.writeheader()
        w.writerows(out_rows)
    print(
        f"{result.items} asked, {result.tokens} tokens, {llm.hits} answers from cache, "
        f"{llm.rejected} unusable answers not cached"
    )
    print(
        f"no suggestion (failed): {result.no_suggestion}; no suitable factor: {result.no_suitable}; errors: {len(result.errors)}"
    )
    print(
        f"retrieval recall (with query expansion): {recall_hits}/{n} = {recall_hits / n:.0%}"
    )
    if answered:
        print(
            f"Top-1: {top1}/{answered} = {top1 / answered:.0%}   Top-3: {top3}/{answered} = {top3 / answered:.0%}"
            f"   (strict; {failed} failed requests left out)"
        )
    if failed > 0.05 * n:
        print(
            f"WARNING: {failed}/{n} requests failed - the scores are not reliable; run again (cached answers are reused)."
        )
    if reviewer:
        changed = sum(r["reviewer_changed"] for r in out_rows)
        print(
            f"reviewer: {reviewer.hits} answers from cache; changed the first pick of "
            f"{changed} activities"
        )
    print(f"details: {OUT / 'matching_eval.csv'}")
    current = summarize_outcome(out_rows)
    if args.update_baseline:
        current = {"model": llm.model, **current}
        args.baseline.write_text(json.dumps(current, indent=1) + "\n", encoding="utf-8")
        print(f"baseline saved: {args.baseline}")
    elif args.check:
        baseline = json.loads(args.baseline.read_text(encoding="utf-8"))
        ok, lines = compare_to_baseline(baseline, current, args.tolerance)
        print(f"\nRegression check against {args.baseline.name} ({baseline['model']}):")
        for line in lines:
            print("  " + line)
        print("  PASSED" if ok else "  FAILED")
        if not ok:
            sys.exit(1)
    if args.show_misses:
        for r in out_rows:
            if not r["top3"]:
                if r["failed"]:
                    why = "request failed"
                elif r["no_suitable"]:
                    why = "said no suitable factor"
                else:
                    why = (
                        "not retrieved" if not r["retrieved"] else "ranked differently"
                    )
                print(
                    f"  x {r['activity'][:45]:45s} [{why}] agent: {r['agent_1'][:40]} | expert: {r['expert'][:40]}"
                )


if __name__ == "__main__":
    main()
