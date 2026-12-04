"""把导师的原始数据提炼成一份"干净数据集"（数据最小化）。

用法（先运行 scripts/extract_expert_mappings.py 生成 expert_mappings_all.csv）：
  uv run scripts/build_clean_dataset.py <Matrix 文件夹> <SEFR 导出 xlsx> data/private
需要 data/private/company_names.txt（客户公司名单，每行一个，用于脱敏）。

输出（全部放在 data/private/，不进 Git）：
  factors.csv          候选因子库：ecoinvent 3.11 + SEFR + 文献因子（ID、名称、单位、地区、来源；数值只留本地）
  activities.csv       去重、脱敏后的活动清单（ID、活动名、单位、方向、行业）——这是唯一会发给 AI 的活动信息
  answers.csv          专家答案（活动 ID → 因子 ID），只给代码评估用，绝不发给 AI
  activity_sources.csv 追溯表（活动 ID → 原始文件），只在本地
  ai_payload_preview.csv  "AI 会看到的内容格式"示例：活动名、单位、方向 + 候选因子的名称/单位/地区
                       （候选列这里用专家答案举例；实际发送的候选由检索产生，最多 40 个），可给导师看
"""
import csv, re, glob, collections, openpyxl, sys, os

SRC = sys.argv[1]           # 导师 Matrix 文件夹
SEFR = sys.argv[2]          # SEFR 导出的 xlsx
OUT = sys.argv[3]
os.makedirs(OUT, exist_ok=True)
norm = lambda s: re.sub(r"\s+", " ", str(s or "")).strip().lower()

# 客户公司名单放在 data/private/company_names.txt（每行一个），不写进代码，避免随代码上传
COMPANIES = [l.strip().lower() for l in open(os.path.join(OUT, "company_names.txt"), encoding="utf-8") if l.strip()]
def scrub(text):
    t = str(text)
    for c in COMPANIES:
        t = re.sub(rf"\b{re.escape(c)}\b", "[company]", t, flags=re.I)
    return t

# ---------- 1. 因子库 ----------
factors, by_uuid, by_name = [], {}, {}
def add(fid, name, unit, geo, source, value, value_unit, ref=""):
    factors.append(dict(factor_id=fid, name=name, unit=unit, geography=geo, source=source,
                        reference_product=ref, value=value, value_unit=value_unit))
    return fid

# ecoinvent：取任意一个 Matrix 的 LCIA sheet（24 个文件里完全相同）
lcia_file = sorted(glob.glob(os.path.join(SRC, "**", "Matrix*.xlsx"), recursive=True))[0]
ws = openpyxl.load_workbook(lcia_file, read_only=True, data_only=True)["LCIA"]
it = ws.iter_rows(values_only=True)
hdr = [next(it) for _ in range(4)]
# 数值 = 专家 Matrix 的 “PCF excluding biogenic CO2 uptake”（对齐 PACT）：
#   IPCC 2021 “climate change: total (incl. biogenic CO2)”（第 35 列 AI）减去 “biogenic removals (incl. CO2)”（第 34 列 AH）
# 10/1 核对：24 个 Matrix 里 834 条 ecoinvent 专家答案，820 条与此公式完全一致（其余 14 条是同一个通勤活动的特例）
COL_TOTAL_INCL_BIO, COL_BIO_REMOVALS = 34, 33   # 0 起算的列号；数值只在本地
for i, r in enumerate(it, 1):
    if not r[1]:
        continue
    pcf = r[COL_TOTAL_INCL_BIO] - r[COL_BIO_REMOVALS] if r[COL_TOTAL_INCL_BIO] is not None and r[COL_BIO_REMOVALS] is not None else None
    fid = add(f"E{i:05d}", r[1], r[4], r[2], "ecoinvent 3.11 cut-off", pcf, "kg CO2-eq", r[3])
    by_uuid[str(r[0])] = fid

# SEFR
ws = openpyxl.load_workbook(SEFR, read_only=True, data_only=True)["Emission Data"]
for i, r in enumerate(list(ws.iter_rows(min_row=2, values_only=True)), 1):
    if not r[0]:
        continue
    yr = r[5].year if hasattr(r[5], "year") else r[5]
    fid = add(f"S{i:04d}", r[2], r[4], "SG", f"SEFR ({r[7]}, {yr})", r[3], "kg CO2-eq")
    by_name.setdefault(norm(r[2]), fid)

# ---------- 2. 专家答案 ----------
rows = list(csv.DictReader(open(os.path.join(OUT, "expert_mappings_all.csv"), encoding="utf-8")))
def industry(f): return "cleaning" if "Cleaning" in f else "security" if "Security" in f else "professional"
lit = {}
acts, answers, sources = {}, collections.defaultdict(set), collections.defaultdict(set)
unmatched = collections.Counter()
for r in rows:
    key = (norm(scrub(r["activity"])), norm(r["activity_unit"]))
    if key not in acts:
        acts[key] = dict(activity_id=f"A{len(acts)+1:04d}", activity=scrub(r["activity"]).strip(),
                         unit=r["activity_unit"], io=r["io"] or "", industries=set())
    a = acts[key]
    a["industries"].add(industry(r["source_file"]))
    sources[a["activity_id"]].add(r["source_file"])
    if r["expert_source"] == "ecoinvent":
        fid = by_uuid.get(r["ecoinvent_uuid"])
    else:
        name = re.sub(r"^SEFR\s*-\s*", "", r["expert_factor"]).strip()
        fid = by_name.get(norm(name))
        if not fid:   # SEFR 导出里没有 → 文献/组合因子，单独建一条
            k = (norm(name), r["sefr_value"])
            if k not in lit:
                lit[k] = add(f"L{len(lit)+1:03d}", name, (r["sefr_unit"] or "").split("/")[-1],
                             "SG", "Literature / expert-derived (from Matrix EF sheet)",
                             r["sefr_value"], r["sefr_unit"])
            fid = lit[k]
    if fid:
        answers[a["activity_id"]].add(fid)
    else:
        unmatched[r["expert_source"]] += 1

# ---------- 3. 写文件 ----------
def write(name, rows_, fields):
    with open(os.path.join(OUT, name), "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=fields); w.writeheader(); w.writerows(rows_)
write("factors.csv", factors, list(factors[0]))
A = [dict(activity_id=a["activity_id"], activity=a["activity"], unit=a["unit"], io=a["io"],
          industry=";".join(sorted(a["industries"]))) for a in acts.values()]
write("activities.csv", A, list(A[0]))
write("answers.csv", [dict(activity_id=k, expert_factor_ids=";".join(sorted(v)), n_accepted=len(v))
                      for k, v in sorted(answers.items())], ["activity_id", "expert_factor_ids", "n_accepted"])
write("activity_sources.csv", [dict(activity_id=k, source_files=";".join(sorted(v))) for k, v in sorted(sources.items())],
      ["activity_id", "source_files"])
fmap = {f["factor_id"]: f for f in factors}
# 与 scripts/poc/evaluate.py 实际发送的字段一致：活动名、单位、方向；候选因子的名称 / 单位 / 地区
cand = lambda f: f'{fmap[f]["name"]} | unit={fmap[f]["unit"]} | geo={fmap[f]["geography"]}'
prev = [dict(activity=a["activity"], unit=a["unit"], direction=a["io"] or "n/a",
             example_candidates=" ;; ".join(cand(f) for f in sorted(answers.get(a["activity_id"], []))[:2]))
        for a in A[:40]]
write("ai_payload_preview.csv", prev, ["activity", "unit", "direction", "example_candidates"])

print("factors:", collections.Counter(f["factor_id"][0] for f in factors))
print("activities:", len(A), " with answers:", len(answers), " unmatched answer rows:", dict(unmatched))
print("activities with >1 accepted answer:", sum(1 for v in answers.values() if len(v) > 1))
print("scrubbed:", [a["activity"] for a in A if "[company]" in a["activity"]])
