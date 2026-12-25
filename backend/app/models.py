"""数据库表（ORM 模型）：一个类 = 一张表，一个属性 = 一列。

与 Detailed Design 的 ER 图一一对应（第 1–3 节 + 第 7 节 v0.2 的改动），目前 26 张表，分 3 组：
- 输入数据：project、datapoint、life_cycle_stage、datapoint_impact_category、source_file、process、
  process_link、activity、quality_flag
- 匹配与审核：app_user、ef_mapping、mapping_suggestion、unit_conversion、agent_run、audit_log、
  llm_call（12/7 加：每次调用 LLM 的记录，见 app/agent/tracing.py）
- 因子库：factor_source、emission_factor、impact_category、factor_impact、correction_memory（Should S2）
"""

import enum
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import (
    JSON,
    CheckConstraint,
    DateTime,
    Enum,
    Float,
    ForeignKey,
    String,
    Text,
    TypeDecorator,
    UniqueConstraint,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db import Base


def utc_now() -> datetime:
    return datetime.now(UTC)


def str_enum(enum_cls: type[enum.Enum]) -> Enum:
    """枚举列存成普通字符串（配合 enum_check 检查约束），SQLite 和 PostgreSQL 行为一致。"""
    return Enum(
        enum_cls,
        native_enum=False,
        length=20,
        values_callable=lambda e: [m.value for m in e],
        validate_strings=True,
    )


def enum_check(column: str, enum_cls: type[enum.Enum]) -> CheckConstraint:
    """数据库层面的检查约束：这一列只能存枚举里的值（写成别的值，数据库直接拒绝）。"""
    values = ", ".join(f"'{m.value}'" for m in enum_cls)
    return CheckConstraint(f"{column} IN ({values})", name=f"{column}_valid")


# ---------- 枚举：只能取这几个值的列 ----------


class SourceKind(enum.StrEnum):
    MATRIX = "matrix"
    QUESTIONNAIRE = "questionnaire"
    REPORT = "report"
    BILL = "bill"


class UserRole(enum.StrEnum):
    RESEARCHER = "researcher"  # LCA 四步全部能做
    REVIEWER = (
        "reviewer"  # 看全部、审核因子、导出；不能导入、运行 Agent、改 Goal & Scope
    )
    ADMIN = "admin"  # 研究员能做的全部 + 管理用户（10/31 加）


class MappingStatus(enum.StrEnum):
    SUGGESTED = "suggested"
    APPROVED = "approved"
    REJECTED = "rejected"


class RunStatus(enum.StrEnum):
    QUEUED = "queued"
    RUNNING = "running"
    SUCCEEDED = "succeeded"
    FAILED = "failed"


class CallStatus(enum.StrEnum):
    OK = "ok"  # 拿到了合格的 JSON
    BAD_FORMAT = "bad_format"  # 有回答，但不是合格的 JSON
    ERROR = "error"  # 请求本身失败（网络、key、限流等）


# ---------- 第 1 组：输入数据 ----------


class Project(Base):
    """一个研究项目，例如一个客户。"""

    __tablename__ = "project"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(200))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now
    )

    # 一对多：一个项目有多个 datapoint（不是表里的列，是方便在代码里访问的“关系”）
    datapoints: Mapped[list["Datapoint"]] = relationship(back_populates="project")


class Datapoint(Base):
    """一个合同或产品系统 = 一份 LCA。下面的 Goal & Scope 字段对应 LCA 第 ① 步（FR-25）。"""

    __tablename__ = "datapoint"

    id: Mapped[int] = mapped_column(primary_key=True)
    project_id: Mapped[int] = mapped_column(ForeignKey("project.id"), index=True)
    name: Mapped[str] = mapped_column(String(200))
    notes: Mapped[str | None] = mapped_column(Text)

    # ---- ① Goal & Scope（M0）：都可以先空着，研究员在 Goal & Scope 页填写 ----
    goal: Mapped[str | None] = mapped_column(Text)  # 研究目的
    # 功能单位，如 "1 m2 of site secured for one man-day"
    functional_unit: Mapped[str | None] = mapped_column(String(200))
    # 参考流：数量 + 单位，如 1,000,000 m2*man-day（所有结果都除以它）
    reference_amount: Mapped[float | None] = mapped_column(Float)
    reference_unit: Mapped[str | None] = mapped_column(String(50))
    cut_off_rule: Mapped[str | None] = mapped_column(Text)  # 截断规则
    time_period: Mapped[str | None] = mapped_column(
        String(100)
    )  # 如 "2025-01 to 2025-12"
    geography: Mapped[str | None] = mapped_column(String(100))  # 如 "Singapore"

    project: Mapped[Project] = relationship(back_populates="datapoints")
    activities: Mapped[list["Activity"]] = relationship(back_populates="datapoint")
    # 系统边界 = 有顺序的生命周期阶段；改阶段时整组替换（delete-orphan：移出列表就删除）
    stages: Mapped[list["LifeCycleStage"]] = relationship(
        back_populates="datapoint",
        order_by="LifeCycleStage.seq",
        cascade="all, delete-orphan",
    )
    impact_categories: Mapped[list["ImpactCategory"]] = relationship(
        secondary="datapoint_impact_category"
    )


class LifeCycleStage(Base):
    """系统边界里的一个生命周期阶段（如 Pre-engagement、Operations）；seq = 第几个。

    #7 抽取活动时，阶段只能从这里选（FR-25 的验收标准）。

    分摊（allocation，10/26）：有的阶段记的是整个组织一段时间的总量（如专业服务 Matrix 的
    “Organization Level (Overhead)” = 全公司一年），要按比例分给这份研究：
    份额 = allocation_amount ÷ allocation_total（如 合同人日 ÷ 全公司年人日）。
    两个都没填 = 不分摊（份额 1）。
    """

    __tablename__ = "life_cycle_stage"
    __table_args__ = (
        UniqueConstraint(
            "datapoint_id", "seq", name="uq_life_cycle_stage_datapoint_seq"
        ),
        UniqueConstraint(
            "datapoint_id", "name", name="uq_life_cycle_stage_datapoint_name"
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    datapoint_id: Mapped[int] = mapped_column(ForeignKey("datapoint.id"), index=True)
    name: Mapped[str] = mapped_column(String(100))
    seq: Mapped[int]
    # 分摊：这份研究的量（如合同人日）、整个组织的量（如全公司年人日）、按什么分（如 "man-days"）
    allocation_amount: Mapped[float | None] = mapped_column(Float)
    allocation_total: Mapped[float | None] = mapped_column(Float)
    allocation_basis: Mapped[str | None] = mapped_column(String(50))

    datapoint: Mapped[Datapoint] = relationship(back_populates="stages")

    @property
    def allocation_share(self) -> float:
        """这个阶段的活动算进结果时乘的份额；没设分摊 = 1。"""
        if self.allocation_amount is None or not self.allocation_total:
            return 1.0
        return self.allocation_amount / self.allocation_total


class Process(Base):
    """阶段里的一个过程（Process Map 的节点）。Matrix 的 ISO 表一个阶段就是一个过程。

    stage_id 可以为空：文件里的阶段不在 Goal & Scope 里时，先不挂到任何阶段，等研究员处理。
    """

    __tablename__ = "process"
    __table_args__ = (
        UniqueConstraint("datapoint_id", "name", name="uq_process_datapoint_name"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    datapoint_id: Mapped[int] = mapped_column(ForeignKey("datapoint.id"), index=True)
    stage_id: Mapped[int | None] = mapped_column(
        ForeignKey("life_cycle_stage.id"), index=True
    )
    name: Mapped[str] = mapped_column(String(200))
    seq: Mapped[int]


class ProcessLink(Base):
    """中间流把两个过程串起来：from 产出 → to 消耗（Matrix 里相邻两列的 +1 / −1）。"""

    __tablename__ = "process_link"

    id: Mapped[int] = mapped_column(primary_key=True)
    datapoint_id: Mapped[int] = mapped_column(ForeignKey("datapoint.id"), index=True)
    source_file_id: Mapped[int | None] = mapped_column(
        ForeignKey("source_file.id"), index=True
    )
    from_process_id: Mapped[int] = mapped_column(ForeignKey("process.id"), index=True)
    to_process_id: Mapped[int] = mapped_column(ForeignKey("process.id"), index=True)
    flow_name: Mapped[str] = mapped_column(String(500))
    amount: Mapped[float] = mapped_column(Float)
    unit: Mapped[str | None] = mapped_column(String(50))


class DatapointImpactCategory(Base):
    """这个 datapoint 要报告哪些影响指标（多对多的“连接表”：datapoint × 指标，每对一行）。"""

    __tablename__ = "datapoint_impact_category"

    datapoint_id: Mapped[int] = mapped_column(
        ForeignKey("datapoint.id"), primary_key=True
    )
    impact_category_id: Mapped[int] = mapped_column(
        ForeignKey("impact_category.id"), primary_key=True
    )


class SourceFile(Base):
    """一个上传的文件，以及它是怎么被读取的。"""

    __tablename__ = "source_file"
    __table_args__ = (enum_check("kind", SourceKind),)

    id: Mapped[int] = mapped_column(primary_key=True)
    datapoint_id: Mapped[int] = mapped_column(ForeignKey("datapoint.id"), index=True)
    filename: Mapped[str] = mapped_column(String(255))
    kind: Mapped[SourceKind] = mapped_column(str_enum(SourceKind))
    # 读取方式：表头在第几行、每一列的含义（JSON）
    profile: Mapped[dict[str, Any] | None] = mapped_column(JSON)
    uploaded_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now
    )


class Activity(Base):
    """一条整合后的活动（flow）。"""

    __tablename__ = "activity"

    id: Mapped[int] = mapped_column(primary_key=True)
    datapoint_id: Mapped[int] = mapped_column(ForeignKey("datapoint.id"), index=True)
    source_file_id: Mapped[int | None] = mapped_column(
        ForeignKey("source_file.id"), index=True
    )
    source_row: Mapped[int | None]
    raw_name: Mapped[str] = mapped_column(String(500))
    name_scrubbed: Mapped[str] = mapped_column(String(500))
    quantity: Mapped[float | None] = mapped_column(Float)
    unit: Mapped[str | None] = mapped_column(String(50))
    std_quantity: Mapped[float | None] = mapped_column(Float)
    std_unit: Mapped[str | None] = mapped_column(String(50))
    # 文件里写的阶段 / 过程名（原样保留，可追溯）
    stage: Mapped[str | None] = mapped_column(String(100))
    process: Mapped[str | None] = mapped_column(String(200))
    # 对应到 Goal & Scope 的阶段和 Process Map 的过程；对应不上时为空（会有警告）
    stage_id: Mapped[int | None] = mapped_column(
        ForeignKey("life_cycle_stage.id"), index=True
    )
    process_id: Mapped[int | None] = mapped_column(ForeignKey("process.id"), index=True)
    flow_type: Mapped[str | None] = mapped_column(String(50))
    category: Mapped[str | None] = mapped_column(String(100))
    # 研究员改过的数据质量分（S1，见 app/dqr.py）：维度 → {"score": 1–5, "reason": "…"}；
    # 没改的维度不存，按规则现算。10/26 起替换原来没用过的 data_quality 文字列
    dqr: Mapped[dict[str, Any] | None] = mapped_column(JSON)
    # 研究员改过的 GHG scope（FR-35，见 app/ghg_scope.py）："1"、"2"、"3.7"…；没改为空，按规则现算
    ghg_scope: Mapped[str | None] = mapped_column(String(8))

    datapoint: Mapped[Datapoint] = relationship(back_populates="activities")
    # 一对一：每条活动最多一个最终映射
    mapping: Mapped["EfMapping | None"] = relationship(back_populates="activity")


class QualityFlag(Base):
    """数据中发现的一个问题。"""

    __tablename__ = "quality_flag"

    id: Mapped[int] = mapped_column(primary_key=True)
    activity_id: Mapped[int] = mapped_column(ForeignKey("activity.id"), index=True)
    type: Mapped[str] = mapped_column(String(50))
    message: Mapped[str] = mapped_column(Text)
    resolved: Mapped[bool] = mapped_column(default=False)


# ---------- 第 2 组：匹配与审核 ----------


class AppUser(Base):
    """一个登录用户（NFR-09；表 10/1 建好，登录功能 10/31 做）。"""

    __tablename__ = "app_user"
    __table_args__ = (enum_check("role", UserRole),)

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(100))
    email: Mapped[str] = mapped_column(
        String(255), unique=True
    )  # 存小写，登录时也转小写再比
    role: Mapped[UserRole] = mapped_column(str_enum(UserRole))
    password_hash: Mapped[str | None] = mapped_column(
        String(255)
    )  # Argon2 哈希，不存原文
    is_active: Mapped[bool] = mapped_column(
        default=True
    )  # 停用后不能登录（不删人，审计记录还指向他）
    must_change_password: Mapped[bool] = mapped_column(
        default=False
    )  # 管理员给的临时密码，第一次登录必须改
    last_login_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    failed_logins: Mapped[int] = mapped_column(default=0)  # 连续输错次数，到 5 次锁定
    locked_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # 改密码、重置、停用时加 1：浏览器里旧的登录 token 带的是旧版本号，马上失效
    session_version: Mapped[int] = mapped_column(default=0)


class UnitConversion(Base):
    """计算中用到的一次单位换算，以及它的来源或假设。"""

    __tablename__ = "unit_conversion"

    id: Mapped[int] = mapped_column(primary_key=True)
    from_unit: Mapped[str] = mapped_column(String(50))
    to_unit: Mapped[str] = mapped_column(String(50))
    factor: Mapped[float] = mapped_column(Float)
    source_or_assumption: Mapped[str] = mapped_column(Text)


class EfMapping(Base):
    """一条活动的最终决定（每条活动一行）。"""

    __tablename__ = "ef_mapping"
    __table_args__ = (enum_check("status", MappingStatus),)

    id: Mapped[int] = mapped_column(primary_key=True)
    # unique=True：一条活动只能有一个最终映射
    activity_id: Mapped[int] = mapped_column(ForeignKey("activity.id"), unique=True)
    chosen_factor_id: Mapped[int | None] = mapped_column(
        ForeignKey("emission_factor.id"), index=True
    )
    unit_conversion_id: Mapped[int | None] = mapped_column(
        ForeignKey("unit_conversion.id")
    )
    reviewer_id: Mapped[int | None] = mapped_column(ForeignKey("app_user.id"))
    status: Mapped[MappingStatus] = mapped_column(
        str_enum(MappingStatus), default=MappingStatus.SUGGESTED
    )
    no_suitable_factor: Mapped[bool] = mapped_column(default=False)
    changed_from_agent: Mapped[bool] = mapped_column(default=False)
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    activity: Mapped[Activity] = relationship(back_populates="mapping")
    suggestions: Mapped[list["MappingSuggestion"]] = relationship(
        back_populates="mapping", order_by="MappingSuggestion.rank"
    )


class AgentRun(Base):
    """流水线的一次运行。"""

    __tablename__ = "agent_run"
    __table_args__ = (enum_check("status", RunStatus),)

    id: Mapped[int] = mapped_column(primary_key=True)
    datapoint_id: Mapped[int] = mapped_column(ForeignKey("datapoint.id"), index=True)
    status: Mapped[RunStatus] = mapped_column(
        str_enum(RunStatus), default=RunStatus.QUEUED
    )
    # 运行的是哪一段流水线：classify（分类）或 match（因子匹配）
    # server_default：表里已有的旧记录也有值（加必填列时不会失败，见 Week 5 学习日志）
    kind: Mapped[str] = mapped_column(
        String(30), default="classify", server_default="classify"
    )
    model: Mapped[str | None] = mapped_column(String(100))
    tokens: Mapped[int] = mapped_column(default=0)
    # 进度：要处理几条、已处理几条（前端轮询显示）
    total: Mapped[int] = mapped_column(default=0, server_default="0")
    processed: Mapped[int] = mapped_column(default=0, server_default="0")
    error: Mapped[str | None] = mapped_column(Text)  # 失败原因 / 部分请求失败的说明
    started_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now
    )
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class MappingSuggestion(Base):
    """Agent 给出的 Top-3 建议之一（每个名次一行）。"""

    __tablename__ = "mapping_suggestion"
    __table_args__ = (
        CheckConstraint("rank BETWEEN 1 AND 3", name="rank_1_to_3"),
        CheckConstraint(
            "confidence >= 0 AND confidence <= 1", name="confidence_0_to_1"
        ),
        # 同一次运行里，同一个映射的同一个名次只能有一条
        UniqueConstraint("mapping_id", "agent_run_id", "rank"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    mapping_id: Mapped[int] = mapped_column(ForeignKey("ef_mapping.id"), index=True)
    factor_id: Mapped[int] = mapped_column(ForeignKey("emission_factor.id"), index=True)
    agent_run_id: Mapped[int] = mapped_column(ForeignKey("agent_run.id"), index=True)
    rank: Mapped[int]
    reason: Mapped[str] = mapped_column(Text)
    confidence: Mapped[float] = mapped_column(Float)

    mapping: Mapped[EfMapping] = relationship(back_populates="suggestions")


class LlmCall(Base):
    """一次 LLM 调用的记录（追踪）：哪一步、哪个模型、花了多少 token 和时间、问了什么、答了什么。

    为什么要：出错时能查“当时模型看到了什么、怎么回答的”；能统计哪一步最慢 / 最贵；换模型、改 prompt 前后可对比。
    只记脱敏后的内容（发给 LLM 的本来就是脱敏后的）；system prompt 是代码里的常量，只存它的指纹（prompt_hash），
    指纹变了 = prompt 改过。datapoint_id、agent_run_id 故意不设外键（同 audit_log）：记录不能挡住删除。
    """

    __tablename__ = "llm_call"
    __table_args__ = (enum_check("status", CallStatus),)

    id: Mapped[int] = mapped_column(primary_key=True)
    # 哪一步：classify / expand / rank / ask / columns
    step: Mapped[str] = mapped_column(String(30), index=True)
    datapoint_id: Mapped[int | None] = mapped_column(index=True)
    agent_run_id: Mapped[int | None] = mapped_column(index=True)
    model: Mapped[str] = mapped_column(String(100))
    status: Mapped[CallStatus] = mapped_column(str_enum(CallStatus))
    input_tokens: Mapped[int] = mapped_column(default=0)
    output_tokens: Mapped[int] = mapped_column(default=0)
    latency_ms: Mapped[int] = mapped_column(default=0)
    prompt_hash: Mapped[str] = mapped_column(String(12))
    request: Mapped[str] = mapped_column(Text)  # user prompt（脱敏后）
    response: Mapped[str | None] = mapped_column(Text)  # 模型原样的回答；请求失败时为空
    error: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, index=True
    )


class AuditLog(Base):
    """每一次改动，用于追溯。entity + entity_id 指明改的是哪张表的哪一行（故意不设外键）。"""

    __tablename__ = "audit_log"

    id: Mapped[int] = mapped_column(primary_key=True)
    entity: Mapped[str] = mapped_column(String(50))
    entity_id: Mapped[int]
    action: Mapped[str] = mapped_column(String(50))
    before: Mapped[dict[str, Any] | None] = mapped_column(JSON)
    after: Mapped[dict[str, Any] | None] = mapped_column(JSON)
    actor: Mapped[str] = mapped_column(String(100))
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)


# ---------- 第 3 组：因子库 ----------


class FactorSource(Base):
    """因子来源：ecoinvent / SEFR / 文献。public_ok = 能否在对外演示中加载。"""

    __tablename__ = "factor_source"
    __table_args__ = (UniqueConstraint("name", "version"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(100))
    version: Mapped[str] = mapped_column(String(50))
    licence_note: Mapped[str | None] = mapped_column(Text)
    public_ok: Mapped[bool] = mapped_column(default=False)

    factors: Mapped[list["EmissionFactor"]] = relationship(back_populates="source")


class EmissionFactor(Base):
    """一个候选排放因子。组合 / 加权因子也按普通因子存，在 derivation_note 里说明。

    数值不存在这张表里：一个因子在每个影响指标下各有一个值，存在 factor_impact。
    """

    __tablename__ = "emission_factor"

    id: Mapped[int] = mapped_column(primary_key=True)
    # 稳定编号（如 E00001），来自干净数据集；评估脚本靠它对上专家答案
    code: Mapped[str] = mapped_column(String(20), unique=True)
    factor_source_id: Mapped[int] = mapped_column(
        ForeignKey("factor_source.id"), index=True
    )
    name: Mapped[str] = mapped_column(String(500))
    reference_product: Mapped[str | None] = mapped_column(String(500))
    unit: Mapped[str] = mapped_column(String(50))
    geography: Mapped[str | None] = mapped_column(String(50))
    year: Mapped[int | None]
    derivation_note: Mapped[str | None] = mapped_column(Text)

    source: Mapped[FactorSource] = relationship(back_populates="factors")
    impacts: Mapped[list["FactorImpact"]] = relationship(back_populates="factor")


class ImpactCategory(Base):
    """一个影响指标，例如 IPCC 2021 GWP100（kg CO2-eq）、CED（MJ-eq）、ReCiPe 水耗（m3）。"""

    __tablename__ = "impact_category"

    id: Mapped[int] = mapped_column(primary_key=True)
    # 程序里用的短代码，如 "gwp100"、"ced_total"、"recipe_h_water"
    code: Mapped[str] = mapped_column(String(80), unique=True)
    method: Mapped[str] = mapped_column(String(100))  # 如 "IPCC 2021"
    name: Mapped[str] = mapped_column(String(200))  # 如 "climate change"
    unit: Mapped[str] = mapped_column(String(30))  # 如 "kg CO2-eq"


class FactorImpact(Base):
    """一个因子在一个影响指标下的值（因子 × 指标，每对一行）。"""

    __tablename__ = "factor_impact"
    __table_args__ = (UniqueConstraint("factor_id", "impact_category_id"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    factor_id: Mapped[int] = mapped_column(ForeignKey("emission_factor.id"), index=True)
    impact_category_id: Mapped[int] = mapped_column(
        ForeignKey("impact_category.id"), index=True
    )
    value: Mapped[float] = mapped_column(Float)

    factor: Mapped[EmissionFactor] = relationship(back_populates="impacts")
    category: Mapped[ImpactCategory] = relationship()


class CorrectionMemory(Base):
    """研究员的一次纠正，以后匹配时复用（Should S2，FR-18；见 app/agent/memory.py）。

    一行 = “这种活动（规范化的名字 + 单位）→ 研究员选的因子”。全局通用，不属于某个研究：
    在一份研究里改过，下一份研究遇到同样的活动就用上。同一活动再被改成别的因子时，以最新一次为准。
    """

    __tablename__ = "correction_memory"
    # 同一活动（名字 + 单位）只记一条；单位为空时存 ""（NULL 在唯一约束里互不相等，会重复）
    __table_args__ = (UniqueConstraint("activity_name_norm", "unit"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    factor_id: Mapped[int] = mapped_column(ForeignKey("emission_factor.id"), index=True)
    activity_name_norm: Mapped[str] = mapped_column(String(500))
    # 显示用：脱敏后的活动名（最近一次纠正时的写法）
    activity_name: Mapped[str] = mapped_column(String(500), server_default="")
    unit: Mapped[str] = mapped_column(String(50), server_default="")
    # 研究员选过这个因子几次（纠正 1 次，之后每次接受同样的因子 +1）
    times_used: Mapped[int] = mapped_column(default=1)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=utc_now,
        onupdate=utc_now,
        server_default=func.now(),  # 迁移时表里已有的行也要有值
    )
    updated_by: Mapped[str] = mapped_column(String(100), server_default="")

    factor: Mapped["EmissionFactor"] = relationship()


# ---------- 减排情景（11 的 ⑦，12/25） ----------


class Scenario(Base):
    """一个“如果……会怎样”的情景：几条措施（少用多少、换成哪个因子），存着方便以后比较（见 app/scenarios.py）。

    措施存成 JSON（[{target, change}]，格式见 app.scenarios.Measure）：结构小、整条一起读写，不用再拆表。
    结果不存，每次按当前的研究数据现算，所以研究员改了数据后情景结果自动跟着变。
    """

    __tablename__ = "scenario"

    id: Mapped[int] = mapped_column(primary_key=True)
    datapoint_id: Mapped[int] = mapped_column(ForeignKey("datapoint.id"), index=True)
    name: Mapped[str] = mapped_column(String(100))
    measures: Mapped[list[dict[str, Any]]] = mapped_column(JSON)
    created_by: Mapped[str] = mapped_column(String(100))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, onupdate=utc_now
    )


# ---------- 问答回答的 👍 / 👎（11 的加项，12/25） ----------


class AskFeedback(Base):
    """研究员对一条问答回答的评价；研究员确认后变成问答评估的一道题（见 app/api/ask_feedback.py）。

    为什么存问题和回答原文：评价的是“当时的回答”，以后回答会变（换模型、改提示词）。
    status：new（待审核）→ added（进了测试集，scripts/evaluate_ask.py 会跑它）或 dismissed（忽略）。
    这些题只在本机数据库里，不进公开仓库（真实研究的问题可能带真实数据）。
    """

    __tablename__ = "ask_feedback"

    id: Mapped[int] = mapped_column(primary_key=True)
    datapoint_id: Mapped[int] = mapped_column(ForeignKey("datapoint.id"), index=True)
    question: Mapped[str] = mapped_column(Text)
    answer: Mapped[str] = mapped_column(Text)
    tools: Mapped[list[str]] = mapped_column(JSON)  # 回答时用过的工具（按顺序，不去重）
    activity_ids: Mapped[list[int]] = mapped_column(JSON)  # 回答依据的活动
    rating: Mapped[str] = mapped_column(String(10))  # up / down
    reason: Mapped[str | None] = mapped_column(String(30))  # 👎 时：哪里错了
    comment: Mapped[str | None] = mapped_column(Text)  # 正确答案应该说什么（可选）
    status: Mapped[str] = mapped_column(String(20), default="new", index=True)
    expected_tools: Mapped[list[str] | None] = mapped_column(
        JSON
    )  # 进测试集时：应该用的工具（任一个）
    expected_numbers: Mapped[list[float] | None] = mapped_column(
        JSON
    )  # 回答里必须有的数
    created_by: Mapped[str] = mapped_column(String(100))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now
    )
    reviewed_by: Mapped[str | None] = mapped_column(String(100))
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


# ---------- 问答对话存到服务器（11 的加项，12/25） ----------


class AskConversation(Base):
    """一次问答对话（一个研究员在一份研究上）：刷新页面后能接着问，也能翻以前的对话。

    长对话的“上下文工程”：最近几轮原样带给模型，更早的压缩成一段摘要（summary，不含数字——数字每次重新用工具查）；
    summary_turns = 摘要已经概括了最早的几轮。见 app/agent/conversation.py。
    """

    __tablename__ = "ask_conversation"

    id: Mapped[int] = mapped_column(primary_key=True)
    datapoint_id: Mapped[int] = mapped_column(ForeignKey("datapoint.id"), index=True)
    user_id: Mapped[int | None] = mapped_column(
        index=True
    )  # 登录用户（只能看自己的）；脚本里为空
    created_by: Mapped[str] = mapped_column(String(100))
    title: Mapped[str] = mapped_column(String(200))  # 第一个问题
    summary: Mapped[str | None] = mapped_column(Text)
    summary_turns: Mapped[int] = mapped_column(default=0)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, index=True
    )


class AskTurn(Base):
    """对话里的一问一答。payload = 页面显示这条回答要的全部内容（依据的活动、查了什么、小图、出处），
    重新打开对话时照原样显示；提议的动作不存（确认凭证 30 分钟就过期）。"""

    __tablename__ = "ask_turn"

    id: Mapped[int] = mapped_column(primary_key=True)
    conversation_id: Mapped[int] = mapped_column(
        ForeignKey("ask_conversation.id"), index=True
    )
    seq: Mapped[int]
    question: Mapped[str] = mapped_column(Text)
    answer: Mapped[str] = mapped_column(Text)
    payload: Mapped[dict[str, Any]] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now
    )


# 12/25 方法知识库的向量（pgvector）：bge-small 是 384 维
EMBED_DIM = 384


class EmbeddingType(TypeDecorator):
    """PostgreSQL 上是 pgvector 的 vector(384)（数据库里算距离、可建 HNSW 索引）；SQLite 上存成 JSON 列表。

    类比：同一本书，图书馆（PostgreSQL）有按内容排好的索引卡片，家里（SQLite）只是放在书架上自己翻。
    """

    impl = JSON
    cache_ok = True

    def load_dialect_impl(self, dialect):
        if dialect.name == "postgresql":
            from pgvector.sqlalchemy import Vector  # 只有 PostgreSQL 才用到

            return dialect.type_descriptor(Vector(EMBED_DIM))
        return dialect.type_descriptor(JSON())

    def process_result_value(self, value, dialect):
        if value is None:
            return None
        return [float(x) for x in value]  # pgvector 返回 numpy 数组 → 普通列表


class KbEmbedding(Base):
    """方法说明每一小节的向量（app/agent/vector_store.py）。按 (模型, 内容指纹) 存：
    文档没改就不用重算；改了哪一节只重算那一节；所有进程（后端、worker、重启后）共用。"""

    __tablename__ = "kb_embedding"
    __table_args__ = (UniqueConstraint("model", "content_hash"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    model: Mapped[str] = mapped_column(String(100))
    content_hash: Mapped[str] = mapped_column(String(64))  # 这一节文字的 sha256
    source: Mapped[str] = mapped_column(String(300))  # 文档 › 小节（给人看）
    embedding: Mapped[list[float]] = mapped_column(EmbeddingType())
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now
    )
