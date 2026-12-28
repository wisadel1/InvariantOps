from app.agent.nodes.inconclusive import mark_inconclusive_node
from app.agent.routing import (
    route_after_analyze,
    route_after_approval,
    route_after_attribute,
    route_after_execution,
    route_after_proposal,
    route_after_understand,
)


def test_route_after_understand():
    assert route_after_understand({"template_no": "T202601"}) == "plan_investigation"
    assert route_after_understand({"template_no": ""}) == "mark_inconclusive"


def test_route_after_analyze_all_branches():
    assert route_after_analyze({"diagnosis_result": {"overall_status": "PASS"}}) == "attribute_root_cause"
    assert route_after_analyze({"diagnosis_result": {"overall_status": "FAIL"}}) == "attribute_root_cause"
    assert (
        route_after_analyze(
            {"diagnosis_result": {"overall_status": "INCONCLUSIVE"}, "step_count": 2, "max_steps": 8, "budget_exhausted": False}
        )
        == "plan_investigation"
    )
    # max_steps reached -> forced termination
    assert (
        route_after_analyze(
            {"diagnosis_result": {"overall_status": "INCONCLUSIVE"}, "step_count": 8, "max_steps": 8, "budget_exhausted": False}
        )
        == "mark_inconclusive"
    )
    # budget exhausted -> forced termination
    assert (
        route_after_analyze(
            {"diagnosis_result": None, "step_count": 1, "max_steps": 8, "budget_exhausted": True}
        )
        == "mark_inconclusive"
    )
    # M5-REV-001: no_more_read_only_steps stops immediately without looping to max_steps
    assert (
        route_after_analyze(
            {
                "diagnosis_result": {"overall_status": "INCONCLUSIVE"},
                "diagnosis_plan": {"reason": "no_more_read_only_steps"},
                "step_count": 3,
                "max_steps": 8,
                "budget_exhausted": False,
            }
        )
        == "mark_inconclusive"
    )


def test_route_after_hitl_stages():
    assert route_after_proposal({"proposal_id": "p1", "proposal_status": "PENDING_REVIEW"}) == "await_approval"
    assert route_after_proposal({"proposal_id": None, "proposal_status": None}) == "generate_report"
    assert route_after_approval({"proposal_status": "APPROVED_AWAITING_EXECUTION"}) == "await_human_execution"
    assert route_after_approval({"proposal_status": "APPROVED_AWAITING_EXECUTION", "final_status": "PROPOSAL_HASH_MISMATCH"}) == "generate_report"
    assert route_after_approval({"proposal_status": "REJECTED"}) == "generate_report"
    assert route_after_execution({"proposal_status": "EXECUTION_REPORTED_SUCCESS"}) == "independent_reverify"
    assert route_after_execution({"proposal_status": "EXECUTION_REPORTED_SUCCESS", "final_status": "PROPOSAL_HASH_MISMATCH"}) == "generate_report"
    assert route_after_execution({"proposal_status": "ABORTED"}) == "generate_report"


def test_route_after_attribute():
    assert route_after_attribute({"diagnosis_plan": {"needs_proposal": False}}) == "generate_report"
    assert route_after_attribute({"diagnosis_plan": {"needs_proposal": True}}) == "create_repair_proposal"


def test_mark_inconclusive_records_specific_reason():
    assert "预算" in mark_inconclusive_node({"budget_exhausted": True, "template_no": "T1"})["error_message"]
    assert "max_steps" in mark_inconclusive_node({"step_count": 8, "max_steps": 8, "template_no": "T1"})["error_message"]
    assert "PERSISTENT_REDIS_ERROR" in mark_inconclusive_node(
        {"template_no": "T1", "diagnosis_result": {"stability": {"status": "PERSISTENT_REDIS_ERROR"}}}
    )["error_message"]
