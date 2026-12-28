from typing import Any, TypedDict


class DiagnosisState(TypedDict, total=False):
    # Identifiers & tracing
    diagnosis_id: str                # Also serves as LangGraph thread_id
    trace_id: str                    # Original diagnosis trace_id
    reverify_trace_id: str | None    # Dedicated independent reverify trace_id
    template_no: str
    trigger_source: str              # MANUAL / ALERT_WEBHOOK
    user_request: str

    # Planning & budget
    diagnosis_plan: dict[str, Any] | None
    step_count: int
    max_steps: int                   # Default 8 to prevent infinite loops
    budget_exhausted: bool

    # Evidence & reasoning (strictly separated by phase)
    evidence: list[dict[str, Any]]           # DIAGNOSIS phase only
    reverify_evidence: list[dict[str, Any]]  # REVERIFICATION phase only
    hypotheses: list[dict[str, Any]]
    diagnosis_result: dict[str, Any] | None  # Deterministic Java verify output

    # Proposal & two-stage human interaction (mirror of Java authoritative source)
    proposal_id: str | None
    proposal_hash: str | None
    proposal_status: str | None
    approval_record: dict[str, Any] | None
    execution_record: dict[str, Any] | None

    # Independent reverification & terminal state
    reverification_result: dict[str, Any] | None
    final_status: str | None
    final_report: dict[str, Any] | None

    # Sanitized audit trace & errors
    execution_trace: list[dict[str, Any]]
    error_message: str | None
