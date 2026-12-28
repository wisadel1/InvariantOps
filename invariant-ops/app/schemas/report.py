from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, Field

from app.schemas.evidence import Evidence
from app.schemas.harness import ToolExecutionTrace
from app.schemas.hypothesis import Hypothesis
from app.schemas.invariant import InvariantVerificationReport


class ToolOutputRecord(BaseModel):
    """单次成功工具调用的结构化输出记录（legacy /chat）"""

    tool_name: str
    output: dict[str, Any]


class DiagnosisChatResponse(BaseModel):
    """对外 /chat 结构化诊断报告响应模型（legacy /chat）"""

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


FinalStatus = Literal[
    "HEALTHY",
    "NO_ACTION",
    "INCONCLUSIVE",
    "REJECTED",
    "EXPIRED",
    "ABORTED",
    "EXECUTION_FAILED",
    "PROPOSAL_HASH_MISMATCH",
    "VERIFIED_RECOVERED",
    "VERIFIED_STILL_FAILING",
    "VERIFIED_INCONCLUSIVE",
]


class DiagnosisReportMetadata(BaseModel):
    """Layer 1: 基础元数据"""

    diagnosis_id: str
    template_no: str
    original_trace_id: str
    reverify_trace_id: str | None = None
    final_status: FinalStatus
    created_at: datetime
    finished_at: datetime


class ExecutionRecordReportView(BaseModel):
    """Explicitly labels human execution reports as OPERATOR_CLAIM."""

    source_nature: Literal["OPERATOR_CLAIM"] = "OPERATOR_CLAIM"
    record: dict[str, Any] = Field(default_factory=dict)


class DiagnosisReport(BaseModel):
    """6-layer structured diagnosis report (data-model.md §2.4)."""

    # 1. Metadata
    metadata: DiagnosisReportMetadata

    # 2. Deterministic checks & independent reverification
    deterministic_verification: dict[str, Any] | None = None
    reverification: dict[str, Any] | None = None

    # 3. Raw evidence (phase & reliability tagged)
    evidence: list[Evidence] = Field(default_factory=list)

    # 4. Hypotheses & attribution (confirmed_root_causes strictly from deterministic checks)
    hypotheses: list[Hypothesis] = Field(default_factory=list)
    confirmed_root_causes: list[str] = Field(default_factory=list)
    unresolved_questions: list[str] = Field(default_factory=list)

    # 5. Proposal & human interactions
    repair_proposal: dict[str, Any] | None = None
    approval_record: dict[str, Any] | None = None
    execution_record: ExecutionRecordReportView | None = None

    # 6. Sanitized execution trace
    execution_trace: list[dict[str, Any]] = Field(default_factory=list)
