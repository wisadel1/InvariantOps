from typing import Any, Callable

from langchain_core.language_models.chat_models import BaseChatModel
from langgraph.graph import END, START, StateGraph

from app.agent.nodes.analyze import make_analyze_evidence_node
from app.agent.nodes.attribute import attribute_root_cause_node
from app.agent.nodes.collect import make_collect_evidence_node
from app.agent.nodes.human_in_the_loop import (
    make_await_approval_node,
    make_await_human_execution_node,
)
from app.agent.nodes.inconclusive import make_inconclusive_node
from app.agent.nodes.plan import make_plan_investigation_node
from app.agent.nodes.repair_proposal import make_create_repair_proposal_node
from app.agent.nodes.report import make_generate_report_node
from app.agent.nodes.reverify import (
    make_independent_reverify_node,
    make_submit_reverification_node,
)
from app.agent.nodes.understand import task_understand_node
from app.agent.routing import (
    route_after_analyze,
    route_after_approval,
    route_after_attribute,
    route_after_execution,
    route_after_proposal,
    route_after_understand,
)
from app.agent.state import DiagnosisState
from app.clients.campus_coupon import CampusCouponClient
from app.harness.runner import HarnessRunner
from app.services.history_service import HistoryService
from app.services.incident_store import SQLiteIncidentStore
from app.services.report_service import ReportService


def _default_proposal_slot_node(state: DiagnosisState) -> dict[str, Any]:
    """Backward-compatible placeholder when campus_coupon_client is omitted (M5 tests)."""
    plan = state.get("diagnosis_plan") or {}
    return {
        "proposal_status": "PROPOSAL_SLOT_PENDING",
        "final_status": state.get("final_status") or plan.get("recommended_action") or "NO_ACTION",
    }


def build_diagnosis_graph(
    *,
    harness_runner: HarnessRunner,
    chat_model: BaseChatModel | None = None,
    checkpointer: Any = None,
    campus_coupon_client: CampusCouponClient | None = None,
    report_service: ReportService | None = None,
    incident_store: SQLiteIncidentStore | None = None,
    history_service: HistoryService | None = None,
    proposal_node: Callable[..., Any] | None = None,
    report_node: Callable[..., Any] | None = None,
    max_tool_calls: int = 12,
    tool_timeout_seconds: float = 60.0,
    proposal_ttl_seconds: int = 3600,
    reverify_samples: int = 3,
    reverify_interval_ms: int = 0,
    claim_facts=None,
):
    """Assemble the LangGraph StateGraph for V1 diagnosis + two-stage HITL + independent reverify."""
    builder = StateGraph(DiagnosisState)

    effective_proposal_node = proposal_node or (
        make_create_repair_proposal_node(
            harness_runner, ttl_seconds=proposal_ttl_seconds
        )
        if campus_coupon_client is not None
        else _default_proposal_slot_node
    )
    effective_report_node = report_node or make_generate_report_node(
        report_service=report_service,
        incident_store=incident_store,
        history_service=history_service,
        campus_coupon_client=campus_coupon_client,
    )

    builder.add_node("task_understand", task_understand_node)
    builder.add_node("plan_investigation", make_plan_investigation_node(
        chat_model, max_tool_calls=max_tool_calls, verify_first=True, claim_facts=claim_facts,
    ))
    builder.add_node(
        "collect_evidence",
        make_collect_evidence_node(
            harness_runner,
            max_tool_calls=max_tool_calls,
            timeout_seconds=tool_timeout_seconds,
        ),
    )
    builder.add_node("analyze_evidence", make_analyze_evidence_node(chat_model))
    builder.add_node("attribute_root_cause", attribute_root_cause_node)
    summary_model = chat_model if incident_store is not None or checkpointer is None else None
    builder.add_node("mark_inconclusive", make_inconclusive_node(
        summary_model, store=incident_store, max_tool_calls=max_tool_calls, claim_facts=claim_facts,
    ))
    builder.add_node("create_repair_proposal", effective_proposal_node)
    builder.add_node("generate_report", effective_report_node)

    builder.add_edge(START, "task_understand")
    builder.add_conditional_edges(
        "task_understand",
        route_after_understand,
        {
            "plan_investigation": "plan_investigation",
            "mark_inconclusive": "mark_inconclusive",
        },
    )
    builder.add_edge("plan_investigation", "collect_evidence")
    builder.add_edge("collect_evidence", "analyze_evidence")
    builder.add_conditional_edges(
        "analyze_evidence",
        route_after_analyze,
        {
            "attribute_root_cause": "attribute_root_cause",
            "plan_investigation": "plan_investigation",
            "mark_inconclusive": "mark_inconclusive",
        },
    )
    builder.add_conditional_edges(
        "attribute_root_cause",
        route_after_attribute,
        {
            "create_repair_proposal": "create_repair_proposal",
            "generate_report": "generate_report",
        },
    )

    if campus_coupon_client is not None:
        builder.add_node("await_approval", make_await_approval_node(campus_coupon_client))
        builder.add_node(
            "await_human_execution",
            make_await_human_execution_node(campus_coupon_client),
        )
        builder.add_node(
            "independent_reverify",
            make_independent_reverify_node(
                harness_runner,
                samples=reverify_samples,
                interval_ms=reverify_interval_ms,
            ),
        )
        builder.add_node(
            "submit_reverification",
            make_submit_reverification_node(campus_coupon_client),
        )

        builder.add_conditional_edges(
            "create_repair_proposal",
            route_after_proposal,
            {
                "await_approval": "await_approval",
                "generate_report": "generate_report",
            },
        )
        builder.add_conditional_edges(
            "await_approval",
            route_after_approval,
            {
                "await_human_execution": "await_human_execution",
                "generate_report": "generate_report",
            },
        )
        builder.add_conditional_edges(
            "await_human_execution",
            route_after_execution,
            {
                "independent_reverify": "independent_reverify",
                "generate_report": "generate_report",
            },
        )
        builder.add_edge("independent_reverify", "submit_reverification")
        builder.add_edge("submit_reverification", "generate_report")
    else:
        builder.add_edge("create_repair_proposal", "generate_report")

    builder.add_edge("mark_inconclusive", "generate_report")
    builder.add_edge("generate_report", END)

    return builder.compile(checkpointer=checkpointer)
