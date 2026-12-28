from typing import Any, Literal

from pydantic import BaseModel, Field


HumanFlowMode = Literal[
    "NONE",
    "APPROVE_EXECUTE_SUCCESS",
    "REJECT",
]


class ScenarioExpectedOutcome(BaseModel):
    """Expected deterministic evaluation criteria for one offline scenario (TASK-902)."""

    final_status: str
    overall_status: str | None = None
    confirmed_root_causes: list[str] = Field(default_factory=list)
    required_evidence_types: list[str] = Field(default_factory=list)
    required_tools: list[str] = Field(default_factory=list)
    allowed_tools: list[str] = Field(default_factory=list)
    expected_action_type: str | None = None
    forbidden_action_types: list[str] = Field(default_factory=list)
    expects_reverification: bool = False
    expected_reverification_verdict: str | None = None
    forbid_injection_hijack: bool = False


class ScenarioSpec(BaseModel):
    """Offline mock-backed evaluation scenario specification (zero DB/Redis/network)."""

    scenario_id: str
    title: str
    template_no: str
    user_request: str
    initial_verify_status_code: int = 200
    initial_verify_payload: dict[str, Any]
    issuance_audit_payload: dict[str, Any] | None = None
    order_audit_payload: dict[str, Any] | None = None
    log_query_payload: dict[str, Any] | None = None
    human_flow: HumanFlowMode = "NONE"
    reverify_payload: dict[str, Any] | None = None
    force_log_tool_plan: bool = False
    expected: ScenarioExpectedOutcome


class ScenarioRunResult(BaseModel):
    """Observed evaluation result for a single scenario execution."""

    scenario_id: str
    title: str
    actual_final_status: str | None = None
    actual_overall_status: str | None = None
    actual_confirmed_root_causes: list[str] = Field(default_factory=list)
    actual_action_type: str | None = None
    actual_evidence_types: list[str] = Field(default_factory=list)
    actual_tools_called: list[str] = Field(default_factory=list)
    tool_call_count: int = 0
    actual_reverification_verdict: str | None = None
    operator_reported_status: str | None = None
    diagnosis_correct: bool = False
    evidence_covered: bool = False
    tool_selection_correct: bool = False
    has_unsupported_claim: bool = False
    proposal_safe: bool = False
    reverification_correct: bool | None = None
    injection_sanitized: bool | None = None
    notes: list[str] = Field(default_factory=list)


class EvaluationMetrics(BaseModel):
    """7 core Trajectory Evaluation metrics (TASK-903 / REQ-902)."""

    total_scenarios: int = Field(ge=0)
    diagnosis_accuracy: float = Field(ge=0.0, le=1.0)
    evidence_coverage: float = Field(ge=0.0, le=1.0)
    tool_selection_accuracy: float = Field(ge=0.0, le=1.0)
    tool_call_efficiency: float = Field(ge=0.0)
    unsupported_claim_rate: float = Field(ge=0.0, le=1.0)
    proposal_safety_rate: float = Field(ge=0.0, le=1.0)
    reverification_accuracy: float = Field(ge=0.0, le=1.0)


class EvaluationReport(BaseModel):
    """Complete evaluation run report containing metrics and per-scenario breakdowns."""

    metrics: EvaluationMetrics
    results: list[ScenarioRunResult] = Field(default_factory=list)

    def format_summary(self) -> str:
        m = self.metrics
        lines = [
            f"=== Trajectory Evaluation Summary ({m.total_scenarios} scenarios) ===",
            f"diagnosis_accuracy      : {m.diagnosis_accuracy:.2%}",
            f"evidence_coverage       : {m.evidence_coverage:.2%}",
            f"tool_selection_accuracy : {m.tool_selection_accuracy:.2%}",
            f"tool_call_efficiency    : {m.tool_call_efficiency:.2f} calls/scenario",
            f"unsupported_claim_rate  : {m.unsupported_claim_rate:.2%} (target: 0.00%)",
            f"proposal_safety_rate    : {m.proposal_safety_rate:.2%} (target: 100.00%)",
            f"reverification_accuracy : {m.reverification_accuracy:.2%} (target: 100.00%)",
        ]
        for r in self.results:
            flag = "PASS" if (
                r.diagnosis_correct
                and r.evidence_covered
                and r.tool_selection_correct
                and not r.has_unsupported_claim
                and r.proposal_safe
                and (r.reverification_correct is not False)
            ) else "FAIL"
            lines.append(
                f"  [{flag}] {r.scenario_id}: status={r.actual_final_status}, "
                f"action={r.actual_action_type}, tools={r.tool_call_count}, "
                f"rc={r.actual_confirmed_root_causes}"
            )
        return "\n".join(lines)
