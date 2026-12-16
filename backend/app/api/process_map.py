"""Process Map 接口（M8）：把一个 datapoint 的清单整理成“图”的数据，前端画成 ADVISE 那样的过程图。

为什么单独一个接口：活动清单是一张表（一行一条活动），图需要的是“节点 + 连线”——
过程（节点）按阶段排队，每个过程左边是输入、右边是输出，过程之间由中间流串成链。
这里只整理数据，不算坐标；布局由前端做（只是显示的事）。只读：编辑仍在清单里做。
"""

from fastapi import APIRouter
from pydantic import BaseModel
from sqlalchemy import select

from app.api.errors import api_error
from app.db import SessionDep
from app.models import (
    Activity,
    Datapoint,
    EfMapping,
    Process,
    ProcessLink,
)
from app.units import standardize

router = APIRouter(prefix="/api/v1", tags=["process map"])


class StageOut(BaseModel):
    id: int
    name: str
    seq: int
    # 12/15：这个阶段在结果里只算一部分（如合同人日 ÷ 全公司年人日）；图上仍是文件里的原始量
    allocation_share: float | None = None


class ProcessOut(BaseModel):
    id: int
    name: str
    stage_id: int | None  # 对不上 Goal & Scope 的阶段时为空
    seq: int


class FlowOut(BaseModel):
    id: int  # 活动 id
    process_id: int | None
    name: str
    flow_type: str | None  # input / output；活动清单版式为空
    quantity: float | None
    unit: str | None  # 标准化后的单位（认不出时用原单位）
    # 因子匹配状态（#8 之后才会有）：not_matched / suggested / approved / rejected
    mapping_status: str


class LinkOut(BaseModel):
    id: int
    from_process_id: int
    to_process_id: int
    flow_name: str
    amount: float
    unit: str | None


class ProcessMap(BaseModel):
    datapoint_id: int
    stages: list[StageOut]
    processes: list[ProcessOut]
    flows: list[FlowOut]
    links: list[LinkOut]


@router.get("/datapoints/{datapoint_id}/process-map", response_model=ProcessMap)
def get_process_map(datapoint_id: int, session: SessionDep):
    dp = session.get(Datapoint, datapoint_id)
    if dp is None:
        return api_error(
            404, "datapoint_not_found", f"Datapoint {datapoint_id} not found."
        )

    stages = list(dp.stages)  # 已按 seq 排好
    stage_seq = {s.id: s.seq for s in stages}
    processes = sorted(
        session.scalars(select(Process).where(Process.datapoint_id == datapoint_id)),
        # 按阶段顺序排；对不上阶段的过程放最后
        key=lambda p: (stage_seq.get(p.stage_id, len(stages) + 1), p.seq),
    )
    rows = session.execute(
        select(Activity, EfMapping.status)
        .outerjoin(EfMapping, EfMapping.activity_id == Activity.id)
        .where(Activity.datapoint_id == datapoint_id)
        .order_by(Activity.source_file_id, Activity.source_row, Activity.id)
    )
    flows = []
    for activity, status in rows:
        quantity, unit = activity.std_quantity, activity.std_unit
        if unit is None:  # 单位标准化之前导入的记录
            quantity, unit = standardize(activity.quantity, activity.unit)
        if unit is None:  # 认不出的单位：显示原样
            quantity, unit = activity.quantity, activity.unit
        flows.append(
            FlowOut(
                id=activity.id,
                process_id=activity.process_id,
                name=activity.raw_name,
                flow_type=activity.flow_type,
                quantity=quantity,
                unit=unit,
                mapping_status=status or "not_matched",
            )
        )
    links = session.scalars(
        select(ProcessLink)
        .where(ProcessLink.datapoint_id == datapoint_id)
        .order_by(ProcessLink.id)
    )
    return ProcessMap(
        datapoint_id=datapoint_id,
        stages=[
            StageOut(
                id=s.id,
                name=s.name,
                seq=s.seq,
                allocation_share=(
                    s.allocation_share
                    if s.allocation_amount is not None and s.allocation_total
                    else None
                ),
            )
            for s in stages
        ],
        processes=[
            ProcessOut(id=p.id, name=p.name, stage_id=p.stage_id, seq=p.seq)
            for p in processes
        ],
        flows=flows,
        links=[
            LinkOut(
                id=x.id,
                from_process_id=x.from_process_id,
                to_process_id=x.to_process_id,
                flow_name=x.flow_name,
                amount=x.amount,
                unit=x.unit,
            )
            for x in links
        ],
    )
