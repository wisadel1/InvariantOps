from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, Field

from app.schemas.coupon_audit import (
    CouponIssuanceAuditResult,
    OrderCouponAuditResult,
)
from app.schemas.stock_diagnosis import StockDiagnosisResult

InvariantSeverity = Literal["CRITICAL", "HIGH", "MEDIUM"]
InvariantCheckStatus = Literal["PASS", "FAIL", "INCONCLUSIVE"]
VerificationOverallStatus = Literal[
    "PASS",
    "FAIL",
    "INCONCLUSIVE",
    "TEMPLATE_NOT_FOUND",
]


class InvariantDefinition(BaseModel):
    """业务不变量定义"""

    invariant_id: str = Field(min_length=1)
    name: str = Field(min_length=1)
    domain: str = Field(min_length=1)
    description: str = Field(min_length=1)
    expression: str = Field(min_length=1)
    convergence_window_seconds: float = Field(default=0.0, ge=0.0)
    severity: InvariantSeverity
    related_tools: list[str] = Field(default_factory=list)


class InvariantCheckResult(BaseModel):
    """单条业务不变量的确定性验证结果"""

    invariant_id: str
    name: str
    status: InvariantCheckStatus
    severity: InvariantSeverity
    root_causes: list[str] = Field(default_factory=list)
    summary: str
    evidence: dict[str, Any] = Field(default_factory=dict)


class InvariantVerificationReport(BaseModel):
    """针对单张优惠券模板的确定性不变量验证总报告"""

    template_no: str
    status: VerificationOverallStatus
    checks: list[InvariantCheckResult] = Field(default_factory=list)
    violated_invariants: list[str] = Field(default_factory=list)
    root_causes: list[str] = Field(default_factory=list)
    suggested_actions: list[str] = Field(default_factory=list)
    stock_diagnosis: StockDiagnosisResult | None = None
    issuance_audit: CouponIssuanceAuditResult | None = None
    order_audit: OrderCouponAuditResult | None = None
    verified_at: datetime
