"""PoC 第二步：用真实数据评估 “活动 → 排放因子” 推荐的准确率。

流程（两段式：先检索，再精选）：
  活动名 ──①本地检索（BM25，不联网）──> 最多 40 个候选 ──②LLM 挑 Top-3──> 与专家答案对比

运行（在 lca-harmonization-agent 文件夹里）：
  uv run scripts/poc/evaluate.py --retrieval-only            # 只测第①步：专家答案有没有被检索进候选（不调用 LLM）
  uv run scripts/poc/evaluate.py --subset sample --dry-run     # 打印第一条要发给 LLM 的内容（不调用 LLM）
  uv run scripts/poc/evaluate.py --subset sample --expand-llm   # 样例合同的 31 个活动，跑一次（--expand-llm：先让 LLM 生成检索关键词）
  uv run scripts/poc/evaluate.py --expand-llm --runs 3          # 全部 362 个活动，跑 3 次看波动
  uv run scripts/poc/evaluate.py --expand-llm --retrieval-only   # 先让 LLM 生成检索关键词，看召回率能提高多少

数据最小化：发给 LLM 的只有“活动名（已脱敏）+ 单位 + 输入/输出方向 + 候选因子名/单位/地区”。
专家答案、数量、公司信息、因子数值都只在本地使用。
"""
import argparse, csv, hashlib, json, math, os, re, statistics, time
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
DATA = ROOT / "data" / "private"
OUT_DIR = ROOT / "outputs"


# ---------- 1. 读数据 ----------
def read_csv(name):
    with open(DATA / name, encoding="utf-8") as f:
        return list(csv.DictReader(f))


def load():
    acts = read_csv("activities.csv")
    factors = {f["factor_id"]: f for f in read_csv("factors.csv")}
    answers = {r["activity_id"]: set(r["expert_factor_ids"].split(";")) for r in read_csv("answers.csv")}
    sources = {r["activity_id"]: r["source_files"] for r in read_csv("activity_sources.csv")}
    alias = {}                                     # 因子 ID → 同义组名
    for g in read_csv("factor_aliases.csv"):
        for fid in g["factor_ids"].split(";"):
            alias[fid] = g["group"]
    return acts, factors, answers, sources, alias


# ---------- 2. 候选池：ecoinvent 按名称去重（同名多地区只留一个代表），SEFR 和文献全留 ----------
GEO_PREF = ["SG", "RoW", "GLO"]


def build_pool(factors):
    by_name = defaultdict(list)
    local = []
    for f in factors.values():
        if f["factor_id"].startswith("E"):
            by_name[f["name"]].append(f)
        else:
            local.append(f)
    eco = []
    for name, fs in by_name.items():
        fs.sort(key=lambda f: GEO_PREF.index(f["geography"]) if f["geography"] in GEO_PREF else 9)
        eco.append(fs[0])
    return eco, local


# ---------- 3. BM25 检索（纯 Python，经典的关键词相关度算法） ----------
# 核心思想：一个词在这条因子名里出现、而在所有因子名里又比较少见 → 这条因子得分高。
# 类比统计：像 TF-IDF 加权，只是对长文本做了平滑。
TOKEN = re.compile(r"[a-z0-9]+")
STOP = {"of", "for", "the", "and", "a", "to", "in", "e", "g", "only", "market", "production", "from", "with", "unit"}


def tokens(text):
    out = []
    for t in TOKEN.findall(str(text).lower()):
        if t in STOP:
            continue
        out.append(t[:-1] if len(t) > 3 and t.endswith("s") else t)   # 极简词干：去掉复数 s
    return out


class BM25:
    def __init__(self, docs, k1=1.5, b=0.75):
        self.docs = [tokens(d) for d in docs]
        self.avg = sum(map(len, self.docs)) / max(1, len(self.docs))
        df = Counter(t for d in self.docs for t in set(d))
        n = len(self.docs)
        self.idf = {t: math.log(1 + (n - c + 0.5) / (c + 0.5)) for t, c in df.items()}
        self.k1, self.b = k1, b

    def top(self, query, k):
        q = set(tokens(query))
        scores = []
        for i, d in enumerate(self.docs):
            tf = Counter(d)
            s = 0.0
            for t in q:
                if t in tf:
                    s += self.idf[t] * tf[t] * (self.k1 + 1) / (tf[t] + self.k1 * (1 - self.b + self.b * len(d) / self.avg))
            if s > 0:
                scores.append((s, i))
        scores.sort(reverse=True)
        return [i for _, i in scores[:k]]


# 少量同义词扩展：活动里的日常说法 → 因子库里的专业说法
SYNONYMS = {
    "mrt": "train rail", "lrt": "train rail", "taxi": "car passenger", "commute": "transport passenger",
    "e": "", "waste": "treatment incineration", "incinerated": "incineration", "laptop": "computer laptop",
    "phone": "mobile smartphone", "monitor": "display", "desktop": "computer desktop", "electricity": "electricity grid",
    "diesel": "diesel", "flight": "aircraft", "travel": "transport", "water": "tap water potable",
}


def expand(query):
    words = tokens(query)
    extra = " ".join(SYNONYMS.get(w, "") for w in words)
    return f"{query} {extra}"


# LLM 查询扩展：让 LLM 把日常说法“翻译”成因子库里的专业说法（如 Uniform → polyester textile）
# 只发活动名和单位；结果缓存到 outputs/expansions.json，多次运行共用，让检索结果固定
EXPAND_PROMPT = """You help search an emission-factor database (ecoinvent, Singapore SEFR, LCA literature).
For the activity below from a Singapore services company (cleaning, security or professional services),
give up to 5 short search phrases in database naming style: the product or material it is made of,
the process, transport mode, energy carrier or waste treatment. English only.
Reply with JSON only: {"queries": ["...", "..."]}"""


def llm_expand(client, model, act):
    resp = client.chat.completions.create(
        model=model, temperature=0, response_format={"type": "json_object"},
        messages=[{"role": "system", "content": EXPAND_PROMPT},
                  {"role": "user", "content": f'activity: {act["activity"]}\nunit: {act["unit"]}'}])
    return [str(q) for q in json.loads(resp.choices[0].message.content).get("queries", [])][:5]


# ---------- 4. 调 LLM ----------
SYSTEM_PROMPT = """You are an LCA (life cycle assessment) expert helping a researcher \
choose emission factors (EF) for activity data of a Singapore service company.
Rules:
- Only choose from the CANDIDATES list. Never invent an id.
- Return up to 3 candidates, rank 1 = best.
- Prefer Singapore-specific factors (SEFR or literature, geo=SG) when they fit; otherwise use the best ecoinvent match.
- Consider technology, geography and unit. Set unit_conversion_needed=true if units differ.
- confidence is 0-1.
- Reply with JSON only: {"candidates":[{"rank":1,"id":"C01","reason":"...","confidence":0.9,"unit_conversion_needed":false}]}"""


def build_prompt(act, cands):
    lines = "\n".join(f'C{i+1:02d} | {c["name"]} | unit={c["unit"]} | geo={c["geography"]}' for i, c in enumerate(cands))
    return (f'ACTIVITY\n  name: {act["activity"]}\n  unit: {act["unit"]}\n  direction: {act["io"] or "n/a"}\n'
            f"\nCANDIDATES (id | name | unit | geography)\n{lines}")


def ask_llm(client, model, act, cands, cache=None, run=1):
    user = build_prompt(act, cands)
    # 缓存：同样的问题（模型 + prompt + 候选 + 第几次运行）只请求一次，再跑直接读本地答案（可复现）
    key = hashlib.sha256(json.dumps([model, SYSTEM_PROMPT, user, run]).encode()).hexdigest()
    if cache is not None and key in cache:
        content, tokens = cache[key], 0
    else:
        resp = client.chat.completions.create(
            model=model, temperature=0, response_format={"type": "json_object"},
            messages=[{"role": "system", "content": SYSTEM_PROMPT},
                      {"role": "user", "content": user}])
        content, tokens = resp.choices[0].message.content, resp.usage.total_tokens
        if cache is not None:
            cache[key] = content
    data = json.loads(content)
    picked = []
    for c in sorted(data.get("candidates", []), key=lambda x: x.get("rank", 9))[:3]:
        m = re.fullmatch(r"C(\d+)", str(c.get("id", "")))
        if m and 1 <= int(m.group(1)) <= len(cands):          # 防编造：ID 必须在候选列表里
            picked.append((cands[int(m.group(1)) - 1], c.get("confidence"), c.get("reason", "")))
    return picked, tokens


# ---------- 5. 判分 ----------
def key_of(f, alias):
    """比较时用的“身份”：ecoinvent 按名称（忽略地区），SEFR/文献按同义组或 ID。"""
    if f["factor_id"].startswith("E"):
        return "E:" + f["name"]
    return "G:" + alias.get(f["factor_id"], f["factor_id"])


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--subset", choices=["all", "sample", "cleaning", "security", "professional"], default="all")
    ap.add_argument("--limit", type=int)
    ap.add_argument("--runs", type=int, default=1)
    ap.add_argument("--k-eco", type=int, default=20)
    ap.add_argument("--k-local", type=int, default=15)
    ap.add_argument("--retrieval-only", action="store_true")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--workers", type=int, default=3)
    ap.add_argument("--fresh", action="store_true", help="不用缓存，全部重新问 LLM")
    ap.add_argument("--max-cands", type=int, default=40, help="每个活动最多发给 LLM 几个候选（越少 token 越少）")
    ap.add_argument("--expand-llm", action="store_true", help="先让 LLM 生成检索关键词，再做检索")
    args = ap.parse_args()

    acts, factors, answers, sources, alias = load()
    if args.subset == "sample":   # 样例合同：来源文件名里的关键字放在 data/private/sample_source.txt（客户名不写进代码）
        key = (DATA / "sample_source.txt").read_text(encoding="utf-8").strip()
        acts = [a for a in acts if key in sources[a["activity_id"]]]
    elif args.subset != "all":
        acts = [a for a in acts if args.subset in a["industry"]]
    acts = acts[: args.limit]

    eco, local = build_pool(factors)
    bm_eco = BM25([f["name"] for f in eco])
    bm_loc = BM25([f["name"] for f in local])

    client = model = None
    if args.expand_llm or not (args.retrieval_only or args.dry_run):
        from dotenv import load_dotenv
        from openai import OpenAI
        load_dotenv(ROOT / ".env")
        client = OpenAI(base_url=os.environ["LLM_BASE_URL"], api_key=os.environ["LLM_API_KEY"])
        model = os.environ["LLM_MODEL"]
    OUT_DIR.mkdir(exist_ok=True)

    expansions = {}
    if args.expand_llm:
        cache_path = OUT_DIR / "expansions.json"
        expansions = json.loads(cache_path.read_text(encoding="utf-8")) if cache_path.exists() else {}
        todo = [a for a in acts if a["activity_id"] not in expansions]
        if todo:
            print(f"LLM 查询扩展：{len(todo)} 个活动（结果会缓存）...")
            with ThreadPoolExecutor(args.workers) as pool:
                for a, qs in zip(todo, pool.map(lambda a: llm_expand(client, model, a), todo)):
                    expansions[a["activity_id"]] = qs
            cache_path.write_text(json.dumps(expansions, ensure_ascii=False, indent=1), encoding="utf-8")

    def candidates(act):
        # 原活动名取满额候选；每个 LLM 关键词再各补几条；合并去重，最多 --max-cands 条（默认 40：加 --expand-llm 时召回 75%，比 60 条只少 1 个百分点，token 少约 1/3）
        base = expand(f'{act["activity"]} {act["unit"]}')
        found = [local[i] for i in bm_loc.top(base, args.k_local)] + [eco[i] for i in bm_eco.top(base, args.k_eco)]
        for q in expansions.get(act["activity_id"], []):
            found += [local[i] for i in bm_loc.top(q, 3)] + [eco[i] for i in bm_eco.top(q, 6)]
        seen, out = set(), []
        for f in found:
            if f["factor_id"] not in seen:
                seen.add(f["factor_id"]); out.append(f)
        return out[:args.max_cands]

    def truth(act):
        return {key_of(factors[f], alias) for f in answers[act["activity_id"]]}

    cand_map = {a["activity_id"]: candidates(a) for a in acts}
    hit = [bool(truth(a) & {key_of(c, alias) for c in cand_map[a["activity_id"]]}) for a in acts]
    print(f"活动数 {len(acts)}；第①步检索召回率（专家答案在候选里）：{sum(hit)}/{len(hit)} = {sum(hit)/len(hit):.0%}")
    if args.retrieval_only:
        for a, h in zip(acts, hit):
            if not h:
                exp = "; ".join(factors[f]["name"][:60] for f in answers[a["activity_id"]])
                print(f'  ✗ {a["activity"][:55]:55s} ← 专家：{exp}')
        return
    if args.dry_run:
        print("\n=== SYSTEM ===\n" + SYSTEM_PROMPT + "\n\n=== USER ===\n" + build_prompt(acts[0], cand_map[acts[0]["activity_id"]]))
        return

    stamp = time.strftime("%Y%m%d-%H%M")

    cache_file = OUT_DIR / "llm_cache.json"
    cache = {} if args.fresh or not cache_file.exists() else json.loads(cache_file.read_text(encoding="utf-8"))
    summary = []
    for run in range(1, args.runs + 1):
        def one(a):
            err = ""
            for attempt in range(5):                    # 429（请求太多）/ 5xx（服务器忙）→ 等一会再试
                try:
                    picked, tok = ask_llm(client, model, a, cand_map[a["activity_id"]], cache, run)
                    return a, picked, tok, ""
                except Exception as e:                  # 一条失败不影响其他条
                    err = str(e)[:120]
                    if "402" in err or "Insufficient Balance" in err:
                        break                           # 账户不可用：重试也没用
                    if "429" in err or " 50" in err:
                        time.sleep(2 ** attempt + 1)    # 指数退避：2、3、5、9、17 秒
                        continue
                    break
            return a, [], 0, err
        with ThreadPoolExecutor(args.workers) as pool:  # 同时发几个请求，加快速度
            results = list(pool.map(one, acts))

        rows, top1, top3, fails, tokens_used = [], 0, 0, 0, 0
        for a, picked, tok, err in results:
            t = truth(a)
            keys = [key_of(f, alias) for f, _, _ in picked]
            r1 = bool(keys[:1]) and keys[0] in t
            r3 = bool(t & set(keys))
            top1 += r1; top3 += r3; fails += bool(err); tokens_used += tok
            rows.append(dict(activity_id=a["activity_id"], activity=a["activity"], unit=a["unit"], industry=a["industry"],
                             expert="; ".join(factors[f]["name"] for f in answers[a["activity_id"]]),
                             in_candidates=bool(t & {key_of(c, alias) for c in cand_map[a["activity_id"]]}),
                             pick1=picked[0][0]["name"] if picked else "", conf1=picked[0][1] if picked else "",
                             reason1=picked[0][2] if picked else "",
                             pick2=picked[1][0]["name"] if len(picked) > 1 else "",
                             pick3=picked[2][0]["name"] if len(picked) > 2 else "",
                             top1_correct=r1, top3_correct=r3, error=err))
        cache_file.write_text(json.dumps(cache), encoding="utf-8")   # 每次运行后保存缓存
        n = len(acts)
        cached = sum(1 for _, p, tok, err in results if p and tok == 0 and not err)
        print(f"\n第 {run} 次（缓存命中 {cached} 条）")
        print(f"   Top-1 {top1}/{n} = {top1/n:.0%}   Top-3 {top3}/{n} = {top3/n:.0%}   失败 {fails}   token {tokens_used}")
        by_ind = defaultdict(lambda: [0, 0])
        for r in rows:
            for ind in r["industry"].split(";"):
                by_ind[ind][0] += 1; by_ind[ind][1] += r["top3_correct"]
        print("   按行业 Top-3：" + "，".join(f"{k} {v[1]}/{v[0]}" for k, v in sorted(by_ind.items())))
        path = OUT_DIR / f"eval_{args.subset}_{stamp}_run{run}.csv"
        with open(path, "w", newline="", encoding="utf-8") as fh:
            w = csv.DictWriter(fh, fieldnames=list(rows[0])); w.writeheader(); w.writerows(rows)
        account_error = any("Insufficient Balance" in r["error"] for r in rows)
        if fails > 0.05 * n:                            # 失败太多 → 这次的数字不可信，不计入汇总
            print(f"   ⚠ 失败 {fails}/{n} 条，本次不计入汇总（常见原因见 error 列：402 账户不可用 / 429 请求太频繁）")
        else:
            summary.append((top1 / n, top3 / n))
        if account_error:
            print("   ✗ LLM 账户不可用（402），停止后面的运行；检查账户状态后再跑。")
            break

    if len(summary) > 1:
        t1 = [s[0] for s in summary]; t3 = [s[1] for s in summary]
        print(f"\n{len(summary)} 次有效运行汇总：Top-1 均值 {statistics.mean(t1):.1%} ± {statistics.stdev(t1):.1%}，"
              f"Top-3 均值 {statistics.mean(t3):.1%} ± {statistics.stdev(t3):.1%}")
    print(f"逐条结果已写入 outputs/（最后一次：{path.name}）")


if __name__ == "__main__":
    main()
