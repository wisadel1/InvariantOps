from typing import Any, Literal

from pydantic import BaseModel, Field


ProposalStatus = Literal[
    "PENDING_REVIEW",
    "REJECTED",
    "EXPIRED",
    "APPROVED_AWAITING_EXECUTION",
    "ABORTED",
    "EXECUTION_REPORTED_FAILED",
    "EXECUTION_REPORTED_SUCCESS",
    "VERIFIED_RECOVERED",
    "VERIFIED_STILL_FAILING",
    "VERIFIED_INCONCLUSIVE",
]
ActionType = Literal[
    "ALIGN_REDIS_STOCK",
    "FIX_DB_ISSUED_COUNTER",
    "INVESTIGATE_ORDER_COUPON",
    "NO_ACTION",
]
RiskLevel = Literal["LOW", "MEDIUM", "HIGH", "CRITICAL"]


class RepairProposalView(BaseModel):
    """Domain mirror of Java authoritative RepairProposal (data-model.md §2.3)."""

    proposal_id: str
    diagnosis_id: str
    trace_id: str
    template_no: str
    invariant_id: str
    action_type: ActionType
    status: ProposalStatus
    proposal_version: int = Field(default=1, ge=1)
    proposal_hash: str
    observed_redis_remaining: int | None = None
    observed_db_counter_remaining: int | None = None
    observed_actual_remaining: int | None = None
    recommended_target_value: int | None = None
    root_cause_codes: list[str] = Field(default_factory=list)
    evidence_ids: list[str] = Field(default_factory=list)
    risk_level: RiskLevel
    risk_summary: str
    prohibited_actions: list[str] = Field(default_factory=list)
    precheck_checklist: list[str] = Field(default_factory=list)
    expires_at: str
    created_at: str | None = None
    updated_at: str | None = None
    approval_record: dict[str, Any] | None = None
    execution_record: dict[str, Any] | None = None
    latest_reverification: dict[str, Any] | None = None
    reverification_history: list[dict[str, Any]] = Field(default_factory=list)
