from typing import Any

from pydantic import BaseModel, Field

from app.schemas.harness import ToolExecutionTrace
from app.schemas.invariant import InvariantVerificationReport


class ToolOutputRecord(BaseModel):
    """单次成功工具调用的结构化输出记录"""

    tool_name: str
    output: dict[str, Any]


class DiagnosisChatResponse(BaseModel):
    """对外 /chat 结构化诊断报告响应模型"""

    user_id: int
    session_id: str
    task_id: str
    status: str
    answer: str
    stop_reason: str | None = None
    turns: int | None = None
    tool_call_count: int = Field(ge=0)
    verification: InvariantVerificationReport | None = None
    tool_outputs: list[ToolOutputRecord] = Field(default_factory=list)
    traces: list[ToolExecutionTrace] = Field(default_factory=list)
