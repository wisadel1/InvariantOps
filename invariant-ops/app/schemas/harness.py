from datetime import datetime, timezone
from enum import Enum
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, Field

ToolRiskLevel = Literal["READ_ONLY", "CONTROL_PLANE_WRITE"]


class HarnessTaskStatus(str, Enum):
    """任务执行状态"""

    PENDING = "PENDING"
    RUNNING = "RUNNING"
    COMPLETED = "COMPLETED"
    FAILED = "FAILED"
    CANCELLED = "CANCELLED"
    TIMEOUT = "TIMEOUT"


class ToolExecutionStatus(str, Enum):
    """单次工具调用执行状态"""

    SUCCESS = "SUCCESS"
    FAILED = "FAILED"
    REJECTED = "REJECTED"
    TIMEOUT = "TIMEOUT"
    CANCELLED = "CANCELLED"


class ToolExecutionTrace(BaseModel):
    """工具调用执行轨迹"""

    task_id: UUID | None = None
    trace_id: str | None = None
    tool_name: str
    risk_level: ToolRiskLevel | None = None
    args_summary: str = ""
    truncated: bool = False

    started_at: datetime
    finished_at: datetime | None = None

    duration_ms: float | None = Field(default=None, ge=0)

    status: ToolExecutionStatus

    error_type: str | None = None
    error_message: str | None = None


class HarnessTask(BaseModel):
    """Harness 任务信息"""

    task_id: UUID
    trace_id: str | None = None
    status: HarnessTaskStatus = HarnessTaskStatus.PENDING

    created_at: datetime = Field(
        default_factory=lambda: datetime.now(timezone.utc)
    )

    started_at: datetime | None = None
    finished_at: datetime | None = None

    tool_call_count: int = Field(default=0, ge=0)

    result: Any | None = None

    error_type: str | None = None
    error_message: str | None = None

    traces: list[ToolExecutionTrace] = Field(default_factory=list)
