"""数据问题接口（FR-16）：自动发现的数据问题，研究员可以确认“没问题”。

- GET /api/v1/datapoints/{id}/data-checks
  每条问题：哪条活动（名字、阶段、过程、文件里的行号）、类型和短标题、原因、是否已确认；
  未确认的在前。规则见 app/data_checks.py
- PUT /api/v1/activities/{id}/data-checks/{type}  {"dismissed": true, "note": "…"}
  确认这条活动的这类问题没问题（必须写一句说明；审计日志记在这条活动名下，导出也带上），或撤销确认（dismissed = false）。
  修数据不在这里：改单位、换因子、删掉重复的导入，现算的检查会自己消失

和审核因子一样，审核人也能确认（这只是“看过了”，不改研究数据）。
"""

from fastapi import APIRouter
from pydantic import BaseModel, Field
from sqlalchemy import select

from app.api.errors import api_error
from app.audit import record
from app.data_checks import CHECKS, STORED, find_issues
from app.db import SessionDep
from app.models import Activity, Datapoint, QualityFlag

router = APIRouter(prefix="/api/v1", tags=["data checks"])


class IssueOut(BaseModel):
    activity_id: int
    activity: str
    stage: str | None
    process: str | None
    source_row: int | None
    type: str
    title: str  # 短标题（CHECKS）
    message: str
    dismissed: bool


class DataChecksOut(BaseModel):
    open: int  # 未确认的条数
    dismissed: int
    issues: list[IssueOut]


@router.get("/datapoints/{datapoint_id}/data-checks", response_model=DataChecksOut)
def data_checks(datapoint_id: int, session: SessionDep):
    if session.get(Datapoint, datapoint_id) is None:
        return api_error(
            404, "datapoint_not_found", f"Datapoint {datapoint_id} not found."
        )
    findings = find_issues(session, datapoint_id)
    activities = {
        a.id: a
        for a in session.scalars(
            select(Activity).where(Activity.datapoint_id == datapoint_id)
        )
    }
    issues = []
    for f in findings:
        a = activities[f.activity_id]
        issues.append(
            IssueOut(
                activity_id=a.id,
                activity=a.raw_name,
                stage=a.stage,
                process=a.process,
                source_row=a.source_row,
                type=f.type,
                title=CHECKS[f.type],
                message=f.message,
                dismissed=f.dismissed,
            )
        )
    shut = sum(i.dismissed for i in issues)
    return DataChecksOut(open=len(issues) - shut, dismissed=shut, issues=issues)


class DismissIn(BaseModel):
    dismissed: bool
    note: str | None = Field(default=None, max_length=500)


@router.put(
    "/activities/{activity_id}/data-checks/{check_type}", response_model=DataChecksOut
)
def dismiss_issue(
    activity_id: int, check_type: str, body: DismissIn, session: SessionDep
):
    activity = session.get(Activity, activity_id)
    if activity is None:
        return api_error(
            404, "activity_not_found", f"Activity {activity_id} not found."
        )
    if check_type not in CHECKS:
        return api_error(422, "unknown_check", f"Unknown check '{check_type}'.")
    open_now = {
        f.type
        for f in find_issues(session, activity.datapoint_id)
        if f.activity_id == activity_id and not f.dismissed
    }
    note = (body.note or "").strip()
    if body.dismissed and check_type not in open_now:
        return api_error(
            409, "no_open_issue", "This activity has no open issue of this kind."
        )
    if body.dismissed and not note:
        return api_error(
            422, "note_required", "Say in a few words why this is not a problem."
        )

    flag = session.scalars(
        select(QualityFlag).where(
            QualityFlag.activity_id == activity_id, QualityFlag.type == check_type
        )
    ).first()
    if body.dismissed:
        if flag is None:  # 现算的检查：记一行“已确认”
            flag = QualityFlag(
                activity_id=activity_id, type=check_type, message=note, resolved=True
            )
            session.add(flag)
        flag.resolved = True
        session.flush()
        # 记在活动名下：研究的审计日志和导出都会带上（quality_flag 的行撤销时可能被删）
        record(
            session,
            "activity",
            activity_id,
            "dismiss_data_check",
            {"check": check_type},
            {"check": check_type, "note": note},
        )
    elif flag is not None and flag.resolved:
        record(
            session,
            "activity",
            activity_id,
            "reopen_data_check",
            {
                "check": check_type,
                "note": flag.message if check_type not in STORED else None,
            },
            {"check": check_type},
        )
        if check_type in STORED:
            flag.resolved = False  # 导入时存的问题：重新打开
        else:
            session.delete(flag)  # 现算的：删掉“已确认”，下次照常提示
    session.commit()
    return data_checks(activity.datapoint_id, session)
