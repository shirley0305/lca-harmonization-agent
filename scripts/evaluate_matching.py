"""评估因子匹配（PoC 第二步的正式版）：用专家在 Matrix EF sheet 选的因子当答案。

用法（本机；需要已导入因子库的 data/app.db，以及 data/private/ 下的干净数据集）：
  uv run scripts/evaluate_matching.py --retrieval-only                  # 只测 BM25 检索召回率，不调用 LLM
  uv run scripts/evaluate_matching.py --retrieval-only --expand         # 检索召回率，带系统的 LLM 查询扩展（只调扩展，约 19 次；有缓存就不调）
  uv run scripts/evaluate_matching.py --subset sample                   # 样例合同：完整流水线（会调用 LLM）
  uv run scripts/evaluate_matching.py                                   # 全部 362 个活动
  加 --show-misses 列出没检索到 / 没选对的活动；加 --fresh 不用缓存重新问 LLM

完整流水线 = 系统里的 run_matching（查询扩展 → 检索 → Top-3 → 防编造 → 存表），
在内存数据库里跑：因子库从 data/app.db 复制过来，真实数据库不会被改动。
LLM 的回答缓存在 outputs/match_llm_cache.json：同样的问题只问一次，重跑不再请求，结果可复现。
判分（同 PoC，只报严格命中率）：ecoinvent 按名称（忽略地区），SEFR / 文献按同义组（factor_aliases.csv）。
"""

import argparse
import csv
import hashlib
import json
import sys
import threading
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from sqlalchemy import insert, select  # noqa: E402
from sqlalchemy.orm import Session  # noqa: E402

from app.agent import match, match_graph  # noqa: E402
from app.agent.llm import LLMClient, llm_from_env  # noqa: E402
from app.agent.match import MatchItem, expand_prompt, parse_expansions  # noqa: E402
from app.agent.match_graph import run_matching  # noqa: E402
from app.agent.retrieve import factor_index  # noqa: E402
from app.agent.scrub import scrub  # noqa: E402
from app.db import Base, SessionLocal, make_engine  # noqa: E402
from app.models import (  # noqa: E402
    Activity,
    Datapoint,
    EfMapping,
    EmissionFactor,
    FactorSource,
    Project,
)
from app.units import standardize  # noqa: E402

DATA = ROOT / "data" / "private"
OUT = ROOT / "outputs"


def read_csv(name: str) -> list[dict]:
    with open(DATA / name, encoding="utf-8") as f:
        return list(csv.DictReader(f))


class CachingLLM:
    """评估专用：把 LLM 的回答按（模型 + 两段 prompt）的哈希存进文件；同样的问题不再请求。"""

    def __init__(self, inner: LLMClient, path: Path, fresh: bool = False):
        self.inner, self.path, self.model = inner, path, inner.model
        self.cache = (
            {} if fresh or not path.exists() else json.loads(path.read_text("utf-8"))
        )
        self.hits = 0
        self._lock = threading.Lock()  # 排序节点用多个线程同时问

    def complete_json(self, system: str, user: str) -> tuple[dict, int]:
        key = hashlib.sha256(
            json.dumps([self.model, system, user]).encode()
        ).hexdigest()
        with self._lock:
            if key in self.cache:
                self.hits += 1
                return self.cache[key], 0
        answer, tokens = self.inner.complete_json(system, user)  # 出错时不缓存
        with self._lock:
            self.cache[key] = answer
        return answer, tokens

    def save(self) -> None:
        self.path.parent.mkdir(exist_ok=True)
        self.path.write_text(json.dumps(self.cache, ensure_ascii=False), "utf-8")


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
    llm = CachingLLM(llm_from_env(), OUT / "match_llm_cache.json")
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
    llm = CachingLLM(llm_from_env(), OUT / "match_llm_cache.json", fresh=args.fresh)
    engine = make_engine("sqlite://")
    Base.metadata.create_all(engine)
    with Session(engine) as session:
        copy_factor_library(session)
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
        print(f"Matching {n} activities with {llm.model} …")
        try:
            result = run_matching(session, dp.id, llm)
        finally:
            llm.save()

        code_of = {f.id: f.code for f in session.scalars(select(EmissionFactor))}
        cand_of = {
            aid: result.candidates[item]
            for item, aids in result.members.items()
            for aid in aids
        }
        out_rows, top1, top3, recall, failed = [], 0, 0, 0, 0
        for a in acts:
            activity = rows[a["activity_id"]]
            mapping = session.scalars(
                select(EfMapping).where(EfMapping.activity_id == activity.id)
            ).one()
            picks = [code_of[s.factor_id] for s in mapping.suggestions]
            t = truth[a["activity_id"]]
            hit1 = bool(picks) and identity(picks[0]) in t
            hit3 = any(identity(c) in t for c in picks)
            found = bool(t & {identity(c.code) for c in cand_of[activity.id]})
            # 请求失败（没给出建议）不算答错：单独计数，不进准确率的分母（NFR-10）
            no_answer = not picks and not mapping.no_suitable_factor
            failed += no_answer
            if not no_answer:
                top1, top3 = top1 + hit1, top3 + hit3
            recall += found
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
                    "no_suitable": mapping.no_suitable_factor,
                    "failed": no_answer,
                    "retrieved": found,
                    "top1": hit1,
                    "top3": hit3,
                }
            )

    OUT.mkdir(exist_ok=True)
    with open(OUT / "matching_eval.csv", "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, list(out_rows[0]))
        w.writeheader()
        w.writerows(out_rows)
    print(
        f"{result.items} asked, {result.tokens} tokens, {llm.hits} answers from cache"
    )
    print(
        f"no suggestion (failed): {result.no_suggestion}; no suitable factor: {result.no_suitable}; errors: {len(result.errors)}"
    )
    print(f"retrieval recall (with query expansion): {recall}/{n} = {recall / n:.0%}")
    answered = n - failed
    if answered:
        print(
            f"Top-1: {top1}/{answered} = {top1 / answered:.0%}   Top-3: {top3}/{answered} = {top3 / answered:.0%}"
            f"   (strict; {failed} failed requests left out)"
        )
    if failed > 0.05 * n:
        print(
            f"WARNING: {failed}/{n} requests failed - the scores are not reliable; run again (cached answers are reused)."
        )
    print(f"details: {OUT / 'matching_eval.csv'}")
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
