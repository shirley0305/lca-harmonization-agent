"""减排情景接口（11 的 ⑦）。计算在 app/scenarios.py；情景存在 scenario 表，结果每次现算。

- GET    /api/v1/datapoints/{id}/scenarios           指标、可选类别、全部情景和它们的结果
- POST   /api/v1/datapoints/{id}/scenarios/preview   不保存，只算（“Add measure” 抽屉的预览；审核人也能用）
- POST   /api/v1/datapoints/{id}/scenarios           新建（研究员 / 管理员）
- PUT    /api/v1/scenarios/{scenario_id}             改名字或措施
- DELETE /api/v1/scenarios/{scenario_id}
新建、修改、删除都写审计日志。
"""

from datetime import datetime

from fastapi import APIRouter, Depends, Response
from pydantic import BaseModel, Field
from sqlalchemy import select

from app import audit
from app.api.errors import api_error
from app.api.mappings import FactorOut, _utc, factor_out
from app.api.sensitivity import CategoryRef, _calculate, _categories
from app.auth import require_editor
from app.db import SessionDep
from app.lcia import LciaResult
from app.models import Activity, EmissionFactor, Scenario
from app.scenarios import (
    MAX_MEASURES,
    CategoryScenario,
    Measure,
    ScenarioError,
    evaluate,
    targets,
)

router = APIRouter(prefix="/api/v1", tags=["scenarios"])
EDITOR = [Depends(require_editor)]


class MeasuresIn(BaseModel):
    measures: list[Measure] = Field(max_length=MAX_MEASURES)


class ScenarioIn(MeasuresIn):
    name: str = Field(min_length=1, max_length=100)


class ScenarioUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=100)
    measures: list[Measure] | None = Field(default=None, max_length=MAX_MEASURES)


class MeasureResultOut(BaseModel):
    delta: float  # 每功能单位，负数 = 减少
    flows: int
    skipped: dict[str, int]


class CategoryScenarioOut(BaseModel):
    code: str
    name: str
    unit: str
    baseline: float
    scenario: float
    change: float
    share: float | None  # −0.126 = −12.6%
    measures: list[MeasureResultOut]


class EvaluationOut(BaseModel):
    results: list[CategoryScenarioOut]
    factors: dict[int, FactorOut]  # 措施里换成的因子（显示名字用）
    activities: dict[int, str]  # 措施里指定的活动 id → 名字


class ScenarioOut(EvaluationOut):
    id: int
    name: str
    measures: list[Measure]
    created_by: str
    updated_at: datetime | None


class TargetOut(BaseModel):
    category: str
    flows: int  # 算进了结果的 flow 条数


class ScenarioListOut(BaseModel):
    datapoint_id: int
    categories: list[CategoryRef]
    targets: list[TargetOut]
    scenarios: list[ScenarioOut]


def _results(rows: list[CategoryScenario]) -> list[CategoryScenarioOut]:
    return [
        CategoryScenarioOut(
            code=r.code,
            name=r.name,
            unit=r.unit,
            baseline=r.baseline,
            scenario=r.scenario,
            change=r.change,
            share=r.share,
            measures=[
                MeasureResultOut(delta=m.delta, flows=m.flows, skipped=m.skipped)
                for m in r.measures
            ],
        )
        for r in rows
    ]


def _evaluation(session, result: LciaResult, measures: list[Measure]) -> EvaluationOut:
    rows = evaluate(session, result, measures)
    factor_ids = {m.change.factor_id for m in measures if m.change.factor_id}
    activity_ids = {i for m in measures for i in m.target.activity_ids}
    return EvaluationOut(
        results=_results(rows),
        factors={
            f.id: factor_out(f)
            for f in session.scalars(
                select(EmissionFactor).where(EmissionFactor.id.in_(factor_ids))
            )
        },
        activities=dict(
            session.execute(
                select(Activity.id, Activity.raw_name).where(
                    Activity.id.in_(activity_ids)
                )
            ).all()
        ),
    )


def _scenario_out(session, result: LciaResult, s: Scenario) -> ScenarioOut:
    measures = [Measure.model_validate(m) for m in s.measures]
    try:
        ev = _evaluation(session, result, measures)
    except ScenarioError:
        # 存下来以后，措施引用的活动可能已经随重新导入被删掉：只算还在的部分
        ids = {f.activity.id for f in result.flows}
        kept = [
            m
            for m in measures
            if m.target.kind == "category" or set(m.target.activity_ids) <= ids
        ]
        ev = _evaluation(session, result, kept)
    return ScenarioOut(
        **ev.model_dump(),
        id=s.id,
        name=s.name,
        measures=measures,
        created_by=s.created_by,
        updated_at=_utc(s.updated_at),
    )


def _invalid(e: ScenarioError):
    return api_error(422, "invalid_scenario", str(e))


def _dump(measures: list[Measure]) -> list[dict]:
    return [m.model_dump(exclude_none=True) for m in measures]


@router.get("/datapoints/{datapoint_id}/scenarios", response_model=ScenarioListOut)
def list_scenarios(datapoint_id: int, session: SessionDep):
    result = _calculate(datapoint_id, session)
    if not isinstance(result, LciaResult):
        return result
    saved = session.scalars(
        select(Scenario)
        .where(Scenario.datapoint_id == datapoint_id)
        .order_by(Scenario.id)
    )
    return ScenarioListOut(
        datapoint_id=datapoint_id,
        categories=_categories(result),
        targets=[TargetOut(**t) for t in targets(result)],
        scenarios=[_scenario_out(session, result, s) for s in saved],
    )


@router.post(
    "/datapoints/{datapoint_id}/scenarios/preview", response_model=EvaluationOut
)
def preview_scenario(datapoint_id: int, body: MeasuresIn, session: SessionDep):
    result = _calculate(datapoint_id, session)
    if not isinstance(result, LciaResult):
        return result
    try:
        return _evaluation(session, result, body.measures)
    except ScenarioError as e:
        return _invalid(e)


@router.post(
    "/datapoints/{datapoint_id}/scenarios",
    response_model=ScenarioOut,
    status_code=201,
    dependencies=EDITOR,
)
def create_scenario(datapoint_id: int, body: ScenarioIn, session: SessionDep):
    result = _calculate(datapoint_id, session)
    if not isinstance(result, LciaResult):
        return result
    try:
        evaluate(session, result, body.measures)
    except ScenarioError as e:
        return _invalid(e)
    s = Scenario(
        datapoint_id=datapoint_id,
        name=body.name.strip(),
        measures=_dump(body.measures),
        created_by=session.info.get("actor", audit.DEFAULT_ACTOR),
    )
    session.add(s)
    session.flush()
    audit.record(
        session,
        "scenario",
        s.id,
        "create",
        None,
        {"name": s.name, "measures": s.measures},
    )
    session.commit()
    return _scenario_out(session, result, s)


def _get(session, scenario_id: int) -> Scenario | None:
    return session.get(Scenario, scenario_id)


@router.put("/scenarios/{scenario_id}", response_model=ScenarioOut, dependencies=EDITOR)
def update_scenario(scenario_id: int, body: ScenarioUpdate, session: SessionDep):
    s = _get(session, scenario_id)
    if s is None:
        return api_error(
            404, "scenario_not_found", f"Scenario {scenario_id} not found."
        )
    result = _calculate(s.datapoint_id, session)
    if not isinstance(result, LciaResult):
        return result
    before = {"name": s.name, "measures": s.measures}
    if body.measures is not None:
        try:
            evaluate(session, result, body.measures)
        except ScenarioError as e:
            return _invalid(e)
        s.measures = _dump(body.measures)
    if body.name is not None:
        s.name = body.name.strip()
    audit.record(
        session,
        "scenario",
        s.id,
        "update",
        before,
        {"name": s.name, "measures": s.measures},
    )
    session.commit()
    return _scenario_out(session, result, s)


@router.delete("/scenarios/{scenario_id}", status_code=204, dependencies=EDITOR)
def delete_scenario(scenario_id: int, session: SessionDep):
    s = _get(session, scenario_id)
    if s is None:
        return api_error(
            404, "scenario_not_found", f"Scenario {scenario_id} not found."
        )
    audit.record(
        session,
        "scenario",
        s.id,
        "delete",
        {"name": s.name, "measures": s.measures},
        None,
    )
    session.delete(s)
    session.commit()
    return Response(status_code=204)
