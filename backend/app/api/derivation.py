"""数量的推算过程（第 6 项）：看一条活动的数量是怎么从问卷答案算出来的，改一个参数后按原公式重算。

- GET /api/v1/activities/{id}/derivation
  公式（原样 + 人能看懂的写法）、现在 / 文件里的数量、用到的每个参数（名字、数值、单位、来源类别、来源、备注、
  能不能改、改过没有）。不是从计算表导入的活动：available = false 并说明原因
- PUT /api/v1/activities/{id}/derivation/{cell}  {"value": 0.4, "note": "…"}
  改一个参数（只有不是公式的格子能改；必须写说明）。同一个文件里所有用到它的活动都按原公式重算数量
  （一个参数常常几条活动共用，如使用小时数同时用在笔记本和它的用电上），每条改了的活动写审计日志。
  {"value": null, "note": "…"} = 改回文件里的值
  审核人不能改（这是改研究数据）

存的地方：source_file.profile["derivation"]（app/derivation.py 导入时写）；重新导入同一个文件会回到文件里的值。
"""

from datetime import UTC, datetime
from typing import Any

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm.attributes import flag_modified

from app.api.errors import api_error
from app.audit import DEFAULT_ACTOR, record
from app.auth import require_editor
from app.db import SessionDep
from app.derivation import FormulaError, describe, evaluate
from app.models import Activity, SourceFile
from app.units import standardize

router = APIRouter(prefix="/api/v1", tags=["derivation"])


class StepOut(BaseModel):
    cell: str  # 格子，如 "H23"
    label: str
    value: float | None
    original: float | None  # 文件里的值
    text: str | None = None  # 格子里是文字（如 “Daily”）
    unit: str
    kind: (
        str  # company / assumption / reference / calculated / not_stated / other_sheet
    )
    source: str
    note: str
    formula: str | None
    expression: str | None  # 人能看懂的公式
    editable: bool
    changed: bool
    # 最近一次修改：说明、谁、什么时候（改回文件里的值后清空）
    change_note: str | None = None
    changed_by: str | None = None
    changed_at: str | None = None


class DerivationOut(BaseModel):
    activity_id: int
    available: bool
    reason: str | None = None  # 不可用时的原因
    sheet: str | None = None
    cell: str | None = None  # 数量所在的格子
    formula: str | None = None
    expression: str | None = None
    quantity: float | None = None  # 现在的数量（文件里的值，或改参数后重算的）
    original_quantity: float | None = None
    unit: str | None = None
    steps: list[StepOut] = []


def _derivation(session, activity: Activity) -> tuple[SourceFile | None, dict | None]:
    source = (
        session.get(SourceFile, activity.source_file_id)
        if activity.source_file_id
        else None
    )
    d = (source.profile or {}).get("derivation") if source else None
    return source, d


def _row(key: str) -> int:
    digits = "".join(ch for ch in key.split("!")[-1] if ch.isdigit())
    return int(digits) if digits else 0


def _closure(cells: dict[str, dict[str, Any]], key: str, sheet: str) -> list[str]:
    """这一格用到的所有格子（含自己），按表里的行号排。"""
    from app.derivation import key_of
    from app.excel_formula import Formula

    seen: list[str] = []
    stack = [key]
    while stack:
        k = stack.pop()
        if k in seen or k not in cells:
            continue
        seen.append(k)
        formula = cells[k].get("formula")
        if (
            formula
            and cells[k].get("kind") != "other_sheet"
            and not cells[k].get("broken")
        ):
            try:
                refs = Formula.parse(formula).refs
            except FormulaError:
                continue
            for ref in refs:
                for s, c, r in ref.cells:
                    stack.append(key_of(s, c, r, sheet))
    return sorted(seen, key=lambda k: ("!" in k, _row(k), k))


def derivation_out(session, activity: Activity) -> DerivationOut:
    _, d = _derivation(session, activity)
    if d is None or activity.source_row is None:
        return DerivationOut(
            activity_id=activity.id,
            available=False,
            reason="Only activities imported from a calculation sheet keep how their quantity was worked out.",
        )
    cells, sheet = d["cells"], d["sheet"]
    key = f"{d['quantity_column']}{activity.source_row}"
    if key not in cells:
        return DerivationOut(
            activity_id=activity.id,
            available=False,
            reason="This quantity was not found in the calculation sheet.",
        )
    q = cells[key]
    try:
        quantity = evaluate(cells, key, sheet)
    except FormulaError:
        quantity = q.get("value")
    steps = []
    for k in _closure(cells, key, sheet):
        if k == key:
            continue
        c = cells[k]
        try:
            value = evaluate(cells, k, sheet) if c.get("formula") else c.get("value")
        except FormulaError:
            value = c.get("value")
        steps.append(
            StepOut(
                cell=k,
                label=c["label"],
                value=value,
                original=c.get("original"),
                text=c.get("text"),
                unit=c.get("unit") or "",
                kind=c["kind"],
                source=c.get("source") or "",
                note=c.get("note") or "",
                formula=c.get("formula"),
                expression=describe(c["formula"], cells, sheet)
                if c.get("formula")
                else None,
                editable=_editable(c),
                changed=c.get("value") != c.get("original") and not c.get("formula"),
                change_note=(c.get("change") or {}).get("note"),
                changed_by=(c.get("change") or {}).get("by"),
                changed_at=(c.get("change") or {}).get("at"),
            )
        )
    return DerivationOut(
        activity_id=activity.id,
        available=True,
        sheet=sheet,
        cell=key,
        formula=q.get("formula"),
        expression=describe(q["formula"], cells, sheet) if q.get("formula") else None,
        quantity=quantity,
        original_quantity=q.get("original"),
        unit=q.get("unit") or activity.unit,
        steps=steps,
    )


def _editable(cell: dict[str, Any]) -> bool:
    return (
        not cell.get("formula")
        and cell.get("kind") != "other_sheet"
        and cell.get("text") is None
    )


@router.get("/activities/{activity_id}/derivation", response_model=DerivationOut)
def get_derivation(activity_id: int, session: SessionDep):
    activity = session.get(Activity, activity_id)
    if activity is None:
        return api_error(
            404, "activity_not_found", f"Activity {activity_id} not found."
        )
    return derivation_out(session, activity)


class ParameterIn(BaseModel):
    value: float | None  # None = 改回文件里的值
    note: str = Field(min_length=1, max_length=500)


class ChangedOut(BaseModel):
    activity_id: int
    name: str
    before: float | None
    after: float


class ParameterOut(BaseModel):
    derivation: DerivationOut
    changed: list[
        ChangedOut
    ]  # 因为这次修改数量变了的活动（同一个文件里所有用到这个参数的）


@router.put(
    "/activities/{activity_id}/derivation/{cell}",
    response_model=ParameterOut,
    dependencies=[Depends(require_editor)],
)
def change_parameter(
    activity_id: int, cell: str, body: ParameterIn, session: SessionDep
):
    activity = session.get(Activity, activity_id)
    if activity is None:
        return api_error(
            404, "activity_not_found", f"Activity {activity_id} not found."
        )
    source, d = _derivation(session, activity)
    if source is None or d is None:
        return api_error(
            422,
            "no_derivation",
            "This activity was not imported from a calculation sheet.",
        )
    cells, sheet = d["cells"], d["sheet"]
    target = cells.get(cell)
    if target is None or not _editable(target):
        return api_error(
            422,
            "not_editable",
            "Only a value typed into the file can be changed, not a formula or another sheet.",
        )
    note = body.note.strip()
    if not note:
        return api_error(
            422, "note_required", "Say in a few words why the value changes."
        )
    old_value = target.get("value")
    new_value = target.get("original") if body.value is None else body.value
    if new_value == old_value:
        return ParameterOut(derivation=derivation_out(session, activity), changed=[])

    # 先在副本上改、全部重算；算不出来（如除以 0）就不改
    q_col = d["quantity_column"]
    activities = list(
        session.scalars(select(Activity).where(Activity.source_file_id == source.id))
    )
    before = {}
    for a in activities:
        k = f"{q_col}{a.source_row}"
        if k in cells:
            try:
                before[a.id] = evaluate(cells, k, sheet)
            except FormulaError:
                pass
    trial = {**cells, cell: {**target, "value": new_value}}
    after: dict[int, float] = {}
    for a in activities:
        k = f"{q_col}{a.source_row}"
        if a.id not in before:
            continue
        try:
            after[a.id] = evaluate(trial, k, sheet)
        except FormulaError as e:
            return api_error(422, "cannot_recalculate", f"{a.raw_name}: {e}")

    target["value"] = new_value
    if new_value == target.get("original"):
        target.pop("change", None)
    else:
        target["change"] = {
            "note": note,
            "by": session.info.get("actor", DEFAULT_ACTOR),
            "at": datetime.now(UTC)
            .isoformat(timespec="seconds")
            .replace("+00:00", "Z"),
        }
    flag_modified(source, "profile")
    changed = []
    for a in activities:
        if a.id not in after or after[a.id] == before[a.id]:
            continue
        old_quantity = a.quantity
        a.quantity = abs(after[a.id])
        a.std_quantity, std_unit = standardize(a.quantity, a.unit)
        a.std_unit = std_unit
        changed.append(
            ChangedOut(
                activity_id=a.id, name=a.raw_name, before=old_quantity, after=a.quantity
            )
        )
        record(
            session,
            "activity",
            a.id,
            "change_parameter",
            {
                "cell": cell,
                "parameter": target["label"],
                "value": old_value,
                "quantity": old_quantity,
            },
            {
                "cell": cell,
                "parameter": target["label"],
                "value": new_value,
                "quantity": a.quantity,
                "note": note,
            },
        )
    session.commit()
    session.refresh(activity)
    return ParameterOut(derivation=derivation_out(session, activity), changed=changed)
