"""从导师的 Matrix 工作簿（两种版式）抽取专家选定的排放因子 → expert_mappings_all.csv

用法（输出在 data/private/，不进 Git）：
  uv run scripts/extract_expert_mappings.py <Matrix 文件夹> data/private/expert_mappings_all.csv

规则：
- 每个 Matrix 的 EF sheet：找到 "Activity" 表头行，按列名定位单位、SEFR/文献因子、ecoinvent UUID/名称等列
- 只保留专家实际给了因子的行（类型为 ecoinvent 或 SEFR/Literature，且因子名不为空）
- 行业由文件名判断（Cleaning / Security / 其余为 professional）
接着运行 scripts/build_clean_dataset.py 生成干净数据集。
"""
import csv, glob, os, re, sys
import openpyxl

FIELDS = ["industry", "source_file", "activity", "activity_unit", "io", "expert_source", "expert_factor",
          "sefr_value", "sefr_unit", "ecoinvent_name", "ecoinvent_uuid", "ecoinvent_unit", "unit_consistent"]


def norm(v):
    return re.sub(r"\s+", " ", str(v)).strip().lower() if v is not None else ""


def s(v):
    return "" if v is None else str(v)


def read_ef_sheet(path):
    """返回 EF sheet 里的原始行（每行一个 dict）；没有 EF sheet 返回空列表。"""
    wb = openpyxl.load_workbook(path, read_only=True, data_only=True)
    if "EF" not in wb.sheetnames:
        return []
    rows = [list(r) for r in wb["EF"].iter_rows(values_only=True)]
    h = next(i for i, r in enumerate(rows[:20]) if norm(r[0]) == "activity")   # 表头行
    hdr = [norm(v) for v in rows[h]]

    def col(pred):
        return next((j for j, v in enumerate(hdr) if pred(v)), None)

    c_unit = col(lambda v: v.startswith("unit from activity"))
    c_name = col(lambda v: v == "name")
    c_val = col(lambda v: v == "ef data")
    c_efu = col(lambda v: v == "ef unit")
    c_type = col(lambda v: v.startswith("type of ef"))
    c_ecou = col(lambda v: v.startswith("unit from ecoinvent"))
    c_chk = col(lambda v: v.startswith("check for units"))
    # ecoinvent UUID / 名称：标在表头上方某一行；找不到就按 UUID 的样子找
    c_uuid = c_econ = None
    for r in rows[:h]:
        for j, v in enumerate(r):
            if norm(v) == "uuid" and c_uuid is None:
                c_uuid = j
            if norm(v) == "ef name" and c_econ is None:
                c_econ = j
    if c_uuid is None:
        uu = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-")
        for r in rows[h + 1:h + 60]:
            j = next((j for j, v in enumerate(r) if isinstance(v, str) and uu.match(v)), None)
            if j is not None:
                c_uuid, c_econ = j, j + 1
                break

    out, blank = [], 0
    for r in rows[h + 1:]:
        act = r[0]
        if act in (None, "") or norm(act) == "0":
            blank += 1
            if blank >= 3:          # 连续 3 行空 = 表结束
                break
            continue
        blank = 0
        g = lambda c: r[c] if c is not None and c < len(r) else None
        typ = g(c_type)
        if norm(act).startswith("spare") or norm(typ) not in ("ecoinvent", "sefr/literature", ""):
            continue
        out.append(dict(activity=act, unit=g(c_unit),
                        io=g(2) if c_name != 2 and norm(g(2)) in ("input", "output", "intermediate") else None,
                        type=typ, sefr_name=g(c_name), sefr_value=g(c_val), sefr_unit=g(c_efu),
                        eco_uuid=g(c_uuid), eco_name=g(c_econ), eco_unit=g(c_ecou), unit_ok=g(c_chk)))
    return out


def industry(filename):
    return "cleaning" if "Cleaning" in filename else "security" if "Security" in filename else "professional"


def to_mapping(filename, m):
    """一行 EF sheet → 一条专家答案；专家没给因子的行返回 None。"""
    t = s(m["type"]).strip().lower()
    eco = t == "ecoinvent"
    factor = s(m["eco_name"] if eco else m["sefr_name"]).strip()
    if not t or not factor:
        return None
    if not eco:
        factor = re.sub(r"^SEFR\s*-\s*", "", factor).strip()
    return dict(industry=industry(filename), source_file=filename, activity=s(m["activity"]).strip(),
                activity_unit=s(m["unit"]), io=s(m["io"]),
                expert_source="ecoinvent" if eco else "SEFR/Literature", expert_factor=factor,
                sefr_value=s(m["sefr_value"]), sefr_unit=s(m["sefr_unit"]),
                ecoinvent_name=s(m["eco_name"]).strip(), ecoinvent_uuid=s(m["eco_uuid"]).strip(),
                ecoinvent_unit=s(m["eco_unit"]).strip(), unit_consistent=s(m["unit_ok"]))


def main(src, out_csv):
    files = sorted(glob.glob(os.path.join(src, "**", "Matrix*.xlsx"), recursive=True), key=os.path.basename)   # 按文件名排序，活动 ID 才稳定
    rows = []
    for p in files:
        name = os.path.basename(p)
        got = [x for x in (to_mapping(name, m) for m in read_ef_sheet(p)) if x]
        print(f"{name}: {len(got)}", file=sys.stderr)
        rows += got
    with open(out_csv, "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=FIELDS)
        w.writeheader()
        w.writerows(rows)
    print(f"共 {len(files)} 个文件、{len(rows)} 条专家答案 → {out_csv}", file=sys.stderr)


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2])
