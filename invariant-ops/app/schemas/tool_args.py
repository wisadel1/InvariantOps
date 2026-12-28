from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class EmptyToolArgs(BaseModel):
    """空参数工具"""

    model_config = ConfigDict(extra="forbid")


class TemplateNoArgs(BaseModel):
    """按优惠券模板编号查询的通用入参"""

    template_no: str = Field(min_length=1, description="优惠券模板编号")
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class DiagnoseStockArgs(TemplateNoArgs):
    """诊断库存工具（legacy）"""


class InspectCouponIssuanceArgs(TemplateNoArgs):
    """核对发券明细工具（legacy）"""


class InspectOrderCouponArgs(TemplateNoArgs):
    """核对订单与优惠券关联一致性工具（legacy）"""


class VerifyCouponInvariantsArgs(TemplateNoArgs):
    """确定性不变量全量验证工具（legacy）"""


# --- V1 HTTP Tools (TASK-402) ---


class ListInvariantsArgs(EmptyToolArgs):
    """列出不变量定义"""


class GetStockSnapshotArgs(TemplateNoArgs):
    """获取单次库存快照"""


class VerifyInvariantsArgs(TemplateNoArgs):
    """确定性不变量验证"""

    samples: int = Field(default=3, ge=1, le=5)
    interval_ms: int = Field(default=1000, ge=0, le=3000)


class AuditIssuanceArgs(TemplateNoArgs):
    """发券明细审计"""

    page: int = Field(default=1, ge=1)
    page_size: int = Field(default=20, ge=1, le=100)


class AuditOrdersArgs(TemplateNoArgs):
    """订单与优惠券三态绑定审计"""

    sample_limit: int = Field(default=20, ge=1, le=50)


class SearchLogsArgs(BaseModel):
    """受控结构化日志查询"""

    filter_trace_id: str | None = Field(
        default=None, pattern=r"^[A-Za-z0-9_-]{1,64}$"
    )
    from_time: str | None = None
    to_time: str | None = None
    level: Literal["INFO", "WARN", "ERROR"] | None = None
    keyword: str | None = Field(default=None, max_length=100)
    limit: int = Field(default=50, ge=1, le=200)
    model_config = ConfigDict(extra="forbid")


class ProposeRepairArgs(BaseModel):
    """创建修复提案（仅写控制面 PENDING_REVIEW，禁止业务写操作）"""

    idempotency_key: str = Field(min_length=1, max_length=128)
    diagnosis_id: str = Field(min_length=1, max_length=64)
    trace_id_ref: str | None = Field(
        default=None, pattern=r"^[A-Za-z0-9_-]{1,64}$"
    )
    template_no: str = Field(min_length=1, max_length=64)
    invariant_id: str = Field(min_length=1, max_length=64)
    action_type: Literal[
        "ALIGN_REDIS_STOCK",
        "FIX_DB_ISSUED_COUNTER",
        "INVESTIGATE_ORDER_COUPON",
        "NO_ACTION",
    ]
    observed_redis_remaining: int | None = None
    observed_db_counter_remaining: int | None = None
    observed_actual_remaining: int | None = None
    recommended_target_value: int | None = None
    root_cause_codes: list[str]
    evidence_ids: list[str]
    risk_level: Literal["LOW", "MEDIUM", "HIGH", "CRITICAL"]
    risk_summary: str = Field(min_length=1, max_length=512)
    prohibited_actions: list[str]
    precheck_checklist: list[str]
    expires_at: str = Field(min_length=1)
    model_config = ConfigDict(extra="forbid")


class ReverifyInvariantsArgs(TemplateNoArgs):
    """独立复验不变量"""

    samples: int = Field(default=3, ge=1, le=5)
    interval_ms: int = Field(default=1000, ge=0, le=3000)
