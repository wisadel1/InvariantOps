from typing import Literal

from app.agent.state import DiagnosisState


def route_after_understand(
    state: DiagnosisState,
) -> Literal["plan_investigation", "mark_inconclusive"]:
    if (state.get("template_no") or "").strip():
        return "plan_investigation"
    return "mark_inconclusive"


def route_after_analyze(
    state: DiagnosisState,
) -> Literal["attribute_root_cause", "plan_investigation", "mark_inconclusive"]:
    result = state.get("diagnosis_result") or {}
    overall_status = result.get("overall_status")

    # Sufficient deterministic evidence obtained -> move to attribution.
    if overall_status in ("PASS", "FAIL"):
        return "attribute_root_cause"

    # M5-REV-001: stop immediately when deterministic planner has no more read-only steps.
    plan = state.get("diagnosis_plan") or {}
    if plan.get("reason") == "no_more_read_only_steps":
        return "mark_inconclusive"

    # Continue planning if budget and steps remain.
    if (
        not state.get("budget_exhausted", False)
        and int(state.get("step_count", 0)) < int(state.get("max_steps", 8))
    ):
        return "plan_investigation"

    return "mark_inconclusive"


def route_after_attribute(
    state: DiagnosisState,
) -> Literal["create_repair_proposal", "generate_report"]:
    plan = state.get("diagnosis_plan") or {}
    if plan.get("needs_proposal"):
        return "create_repair_proposal"
    return "generate_report"


def route_after_proposal(
    state: DiagnosisState,
) -> Literal["await_approval", "generate_report"]:
    if state.get("proposal_id") and state.get("proposal_status") == "PENDING_REVIEW":
        return "await_approval"
    return "generate_report"


def route_after_approval(
    state: DiagnosisState,
) -> Literal["await_human_execution", "generate_report"]:
    if state.get("final_status") == "PROPOSAL_HASH_MISMATCH":
        return "generate_report"
    if state.get("proposal_status") == "APPROVED_AWAITING_EXECUTION":
        return "await_human_execution"
    return "generate_report"


def route_after_execution(
    state: DiagnosisState,
) -> Literal["independent_reverify", "generate_report"]:
    if state.get("final_status") == "PROPOSAL_HASH_MISMATCH":
        return "generate_report"
    if state.get("proposal_status") == "EXECUTION_REPORTED_SUCCESS":
        return "independent_reverify"
    return "generate_report"
