"""把因子库从干净数据集（CSV）导入数据库（Issue #3）。

输入（由 scripts/build_clean_dataset.py 和 scripts/build_factor_impacts.py 生成，都在 data/private/）：
  factors.csv            每个因子一行；value 列 = GWP100（kg CO2-eq，专家口径）
  impact_categories.csv  其他影响指标的清单（CED、ReCiPe midpoint）
  factor_impacts.csv     ecoinvent 因子在其他指标下的值（长表）
  literature_reference_products.csv  （可选）文献因子的 reference_product：factor_id, reference_product。
                         ecoinvent 每条都有 reference_product，文献因子的名称却常是论文标题（如 "LCA study of a delivery van"），
                         补上它代表什么产品，检索才找得到（见 app/agent/retrieve.py）。只补 factors.csv 里空着的

来源开关（--sources 或环境变量 FACTOR_SOURCES）：
  full    ecoinvent + SEFR + 文献：本机开发、评估、给 SIMTech 内部看
  public  只有 SEFR + 文献：对外演示、公网部署（ecoinvent 是商业许可数据）

重复运行是安全的：按因子编号（code）和“因子 × 指标”更新已有的行，不会产生重复，
也不会改变已有因子的 id，所以已经指向它们的映射（ef_mapping）不受影响。

公网部署：先在本机 --export-public <文件夹> 写出只含公开来源的文件，只把那个文件夹传到服务器，
在服务器上 --sources public --data-dir <文件夹> 导入。这样 ecoinvent 的数据根本不离开本机。
"""

import argparse
import csv
import os
import re
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path

from sqlalchemy import insert, select, update
from sqlalchemy.orm import Session

from app.models import EmissionFactor, FactorImpact, FactorSource, ImpactCategory

# GWP100 的定义写在代码里：所有来源都有它，值来自 factors.csv 的 value 列
GWP100 = {
    "code": "gwp100",
    "method": "IPCC 2021 (PCF excl. biogenic CO2 uptake)",
    "name": "climate change: GWP100",
    "unit": "kg CO2-eq",
}


@dataclass(frozen=True)
class SourceGroup:
    """factors.csv 的 source 列有十几种写法，导入时归成 3 个来源。"""

    name: str
    version: str
    public_ok: bool
    licence_note: str


ECOINVENT = SourceGroup(
    "ecoinvent",
    "3.11 cut-off",
    False,
    "Commercial licence: local development and evaluation only",
)
SEFR = SourceGroup(
    "SEFR",
    "public export",
    True,
    "Singapore Emission Factors Registry, public export (NetZeroHub.SG)",
)
LITERATURE = SourceGroup(
    "Literature / expert-derived",
    "Matrix EF sheet",
    True,
    "Literature values and composite factors recorded by the experts",
)


def source_group(source: str) -> SourceGroup:
    if source.startswith("ecoinvent"):
        return ECOINVENT
    if source.startswith("SEFR"):
        return SEFR
    return LITERATURE


def year_of(source: str) -> int | None:
    """'SEFR (National Environment Agency (NEA), Singapore, 2024)' → 2024"""
    found = re.search(r"(\d{4})\)\s*$", source)
    return int(found.group(1)) if found else None


def to_float(text: str | None) -> float | None:
    """空值或不是数字（如订阅才能看的 SEFR 因子）→ None，不当作 0。"""
    try:
        return float(text) if text not in (None, "") else None
    except ValueError:
        return None


def read_csv(path: Path) -> list[dict[str, str]]:
    with open(path, newline="", encoding="utf-8") as fh:
        return list(csv.DictReader(fh))


@dataclass
class ImportReport:
    factors_added: int = 0
    factors_updated: int = 0
    values_added: int = 0
    values_updated: int = 0
    skipped_non_public: int = 0


def import_factors(
    session: Session,
    factors_csv: Path,
    categories_csv: Path | None = None,
    impacts_csv: Path | None = None,
    sources: str = "full",
    reference_products_csv: Path | None = None,
) -> ImportReport:
    if sources not in ("full", "public"):
        raise ValueError("sources must be 'full' or 'public'")
    public_only = sources == "public"
    report = ImportReport()

    if public_only:
        # 已有 ecoinvent 的数据库不能“变成”公开版：公开部署要用一个新的空数据库
        licensed = session.scalar(
            select(FactorSource.id).where(FactorSource.public_ok.is_(False)).limit(1)
        )
        if licensed is not None:
            raise RuntimeError(
                "This database already holds licensed factors (ecoinvent). "
                "Use a fresh database for a public deployment."
            )

    # 1. 指标：GWP100 + （完整版时）CSV 里的其他指标
    category_rows = [GWP100]
    if categories_csv is not None and not public_only:
        category_rows += read_csv(categories_csv)
    category_ids = {
        row["code"]: _upsert_category(session, row) for row in category_rows
    }

    # 2. 来源和因子
    extra_products = (
        {
            r["factor_id"]: r["reference_product"]
            for r in read_csv(reference_products_csv)
        }
        if reference_products_csv is not None
        else {}
    )
    source_ids: dict[SourceGroup, int] = {}
    factor_rows, gwp_values = [], {}
    for row in read_csv(factors_csv):
        group = source_group(row["source"])
        if public_only and not group.public_ok:
            report.skipped_non_public += 1
            continue
        if group not in source_ids:
            source_ids[group] = _upsert_source(session, group)
        factor_rows.append(
            {
                "code": row["factor_id"],
                "factor_source_id": source_ids[group],
                "name": row["name"],
                "reference_product": row.get("reference_product")
                or extra_products.get(row["factor_id"])
                or None,
                "unit": row["unit"],
                "geography": row.get("geography") or None,
                "year": year_of(row["source"]),
            }
        )
        gwp_values[row["factor_id"]] = to_float(row.get("value"))

    factor_ids = _upsert_factors(session, factor_rows, report)

    # 3. 指标值：GWP 来自 factors.csv；其他指标来自 factor_impacts.csv（只有 ecoinvent）
    values = [
        (factor_ids[code], category_ids["gwp100"], value)
        for code, value in gwp_values.items()
        if value is not None
    ]
    if impacts_csv is not None and not public_only:
        for row in read_csv(impacts_csv):
            value = to_float(row["value"])
            if row["factor_code"] in factor_ids and value is not None:
                values.append(
                    (
                        factor_ids[row["factor_code"]],
                        category_ids[row["category_code"]],
                        value,
                    )
                )
    _upsert_values(session, values, report)

    session.commit()
    return report


def export_public(
    factors_csv: Path, out_dir: Path, reference_products_csv: Path | None = None
) -> int:
    """写出只含公开来源（SEFR、文献）的因子文件，给公网部署用；返回写出的因子数。

    out_dir/factors.csv 和原文件同一种格式，所以服务器上用同一个导入命令。
    文献因子的 reference_product 补充表也只留下公开因子的行。
    """
    with open(factors_csv, newline="", encoding="utf-8") as fh:
        reader = csv.DictReader(fh)
        columns = reader.fieldnames or []
        rows = [row for row in reader if source_group(row["source"]).public_ok]

    out_dir.mkdir(parents=True, exist_ok=True)
    with open(out_dir / "factors.csv", "w", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(fh, fieldnames=columns)
        writer.writeheader()
        writer.writerows(rows)

    if reference_products_csv is not None:
        kept = {row["factor_id"] for row in rows}
        extra = [r for r in read_csv(reference_products_csv) if r["factor_id"] in kept]
        target = out_dir / "literature_reference_products.csv"
        with open(target, "w", newline="", encoding="utf-8") as fh:
            writer = csv.DictWriter(fh, fieldnames=["factor_id", "reference_product"])
            writer.writeheader()
            writer.writerows(extra)
    return len(rows)


def _upsert_category(session: Session, row: dict[str, str]) -> int:
    category = session.scalar(
        select(ImpactCategory).where(ImpactCategory.code == row["code"])
    )
    if category is None:
        category = ImpactCategory(code=row["code"])
        session.add(category)
    category.method, category.name, category.unit = (
        row["method"],
        row["name"],
        row["unit"],
    )
    session.flush()  # 让数据库分配 id
    return category.id


def _upsert_source(session: Session, group: SourceGroup) -> int:
    source = session.scalar(
        select(FactorSource).where(
            FactorSource.name == group.name, FactorSource.version == group.version
        )
    )
    if source is None:
        source = FactorSource(name=group.name, version=group.version)
        session.add(source)
    source.public_ok, source.licence_note = group.public_ok, group.licence_note
    session.flush()
    return source.id


def _upsert_factors(
    session: Session, rows: list[dict], report: ImportReport
) -> dict[str, int]:
    """新编号批量插入，已有编号批量更新（批量操作：2.5 万行几秒内完成）。"""
    existing = dict(
        session.execute(select(EmissionFactor.code, EmissionFactor.id)).all()
    )
    new = [r for r in rows if r["code"] not in existing]
    old = [{**r, "id": existing[r["code"]]} for r in rows if r["code"] in existing]
    if new:
        session.execute(insert(EmissionFactor), new)
    if old:
        session.execute(update(EmissionFactor), old)  # 按主键 id 更新
    report.factors_added += len(new)
    report.factors_updated += len(old)
    return dict(session.execute(select(EmissionFactor.code, EmissionFactor.id)).all())


def _upsert_values(
    session: Session,
    values: Iterable[tuple[int, int, float]],
    report: ImportReport,
) -> None:
    existing = {
        (factor_id, category_id): row_id
        for row_id, factor_id, category_id in session.execute(
            select(
                FactorImpact.id, FactorImpact.factor_id, FactorImpact.impact_category_id
            )
        )
    }
    new, old = [], []
    for factor_id, category_id, value in values:
        row_id = existing.get((factor_id, category_id))
        if row_id is None:
            new.append(
                {
                    "factor_id": factor_id,
                    "impact_category_id": category_id,
                    "value": value,
                }
            )
        else:
            old.append({"id": row_id, "value": value})
    if new:
        session.execute(insert(FactorImpact), new)
    if old:
        session.execute(update(FactorImpact), old)
    report.values_added += len(new)
    report.values_updated += len(old)


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="Import the factor library")
    parser.add_argument("--data-dir", default="data/private", type=Path)
    parser.add_argument(
        "--sources",
        choices=["full", "public"],
        default=os.getenv("FACTOR_SOURCES", "full"),
        help="full = ecoinvent + SEFR + literature; public = SEFR + literature",
    )
    parser.add_argument(
        "--export-public",
        metavar="DIR",
        type=Path,
        help="write the public factors (SEFR + literature) to DIR and stop; "
        "the database is not touched",
    )
    args = parser.parse_args(argv)

    def optional(name: str) -> Path | None:
        path = args.data_dir / name
        return path if path.exists() else None

    if args.export_public is not None:
        written = export_public(
            args.data_dir / "factors.csv",
            args.export_public,
            optional("literature_reference_products.csv"),
        )
        print(f"wrote {written} public factors to {args.export_public}")
        return

    from app.db import SessionLocal

    with SessionLocal() as session:
        report = import_factors(
            session,
            args.data_dir / "factors.csv",
            optional("impact_categories.csv"),
            optional("factor_impacts.csv"),
            sources=args.sources,
            reference_products_csv=optional("literature_reference_products.csv"),
        )
    print(f"sources={args.sources}: {report}")


if __name__ == "__main__":
    main()
