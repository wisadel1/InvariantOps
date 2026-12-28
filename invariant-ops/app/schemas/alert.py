from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, Field

from app.schemas.invariant import InvariantVerificationReport

AlertSource = Literal["RECONCILE_TASK", "CLAIM_DLQ", "ORDER_SERVICE", "MANUAL"]
AlertAnomalyType = Literal[
    "STOCK_DRIFT",
    "REDIS_STOCK_INVALID",
    "REDIS_STOCK_MISSING",
    "CLAIM_DLQ",
    "ORDER_REFUND_REQUIRED",
    "ORDER_ROLLBACK_FAILED",
    "ORDER_REDEEM_FAILED",
]
AlertSeverity = Literal["CRITICAL", "HIGH", "MEDIUM"]
SEVERITY_RANK = {"MEDIUM": 1, "HIGH": 2, "CRITICAL": 3}
IncidentStatus = Literal["DIAGNOSING", "VERIFIED", "VERIFY_FAILED"]


class AlertWebhookRequest(BaseModel):
    """Java 业务系统推送到 InvariantOps 的异常告警负载"""

    source: AlertSource
    anomaly_type: AlertAnomalyType
    template_no: str = Field(min_length=1)
    severity: AlertSeverity = "HIGH"
    message: str = Field(min_length=1)
    metadata: dict[str, Any] = Field(default_factory=dict)
    occurred_at: datetime | None = None


class IncidentRecord(BaseModel):
    """由告警自动触发不变量诊断后留存的事件工单"""

    incident_id: str
    status: IncidentStatus
    deduplicated: bool = False
    trace_id: str | None = None
    diagnosis_id: str | None = None
    proposal_id: str | None = None
    alert: AlertWebhookRequest
    verification: InvariantVerificationReport | None = None
    error_message: str | None = None
    created_at: datetime


class IncidentListResponse(BaseModel):
    """工单查询列表响应"""

    total: int
    items: list[IncidentRecord] = Field(default_factory=list)
