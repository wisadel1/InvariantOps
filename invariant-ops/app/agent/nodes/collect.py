import time
from typing import Any
from uuid import uuid4

from app.agent.plan_guard import fingerprint
from app.agent.state import DiagnosisState
from app.clients.campus_coupon import CampusCouponError
from app.harness.context import (
    HarnessContext,
    ToolCallBudgetExceededError,
    ToolNotAllowedError,
)
from app.harness.exceptions import ToolArgumentsError, ToolExecutionError
from app.harness.policy import HarnessPolicy
from app.harness.registry import ToolNotFoundError
from app.harness.runner import HarnessRunner
from app.schemas.evidence import Evidence
from app.schemas.harness import HarnessTask
from app.services.evidence_service import EvidenceService
from app.tools.http_register import READ_ONLY_TOOL_NAMES


def make_collect_evidence_node(
    harness_runner: HarnessRunner,
    *,
    max_tool_calls: int = 12,
    timeout_seconds: float = 60.0,
):
    """Collect read-only evidence strictly through HarnessRunner (READ_ONLY policy)."""

    async def collect_evidence_node(state: DiagnosisState) -> dict[str, Any]:
        plan = state.get("diagnosis_plan") or {}
        planned_tools = plan.get("next_tools") or []
        successes = dict(plan.get("successful_calls", {}))

        existing_raw = list(state.get("evidence") or [])
        existing_models = [
            Evidence.model_validate(item) for item in existing_raw if isinstance(item, dict)
        ]
        new_items: list[Evidence] = []
        execution_trace = list(state.get("execution_trace") or [])
        diagnosis_result = state.get("diagnosis_result")
        budget_exhausted = bool(state.get("budget_exhausted", False))
        error_message = state.get("error_message")

        # Enforce strict READ_ONLY minimal privilege policy (no propose_repair / no reverify_invariants).
        policy = HarnessPolicy(
            allowed_tools=set(READ_ONLY_TOOL_NAMES),
            max_tool_calls=max_tool_calls,
            timeout_seconds=timeout_seconds,
        )
        task = HarnessTask(
            task_id=uuid4(),
            trace_id=state.get("trace_id"),
            tool_call_count=len(execution_trace),
        )
        context = HarnessContext(task, policy)

        for spec in planned_tools:
            tool_name = spec.get("name", "")
            arguments = spec.get("args") or {}
            try:
                result = await harness_runner.execute_tool(context, tool_name, arguments)
            except ToolCallBudgetExceededError as exc:
                budget_exhausted = True
                error_message = str(exc)
                break
            except (
                ToolNotFoundError,
                ToolNotAllowedError,
                ToolArgumentsError,
                ToolExecutionError,
            ) as exc:
                if isinstance(exc.__cause__, CampusCouponError):
                    error_message = f"{exc}: {exc.__cause__}"
                else:
                    error_message = str(exc)
                continue

            successes[fingerprint(spec)] = time.time()
            if isinstance(result, dict):
                if tool_name == "verify_invariants":
                    diagnosis_result = result
                if tool_name != "list_invariants":
                    ev, is_new = EvidenceService.create_from_tool_output(
                        diagnosis_id=state["diagnosis_id"],
                        trace_id=state["trace_id"],
                        tool_name=tool_name,
                        template_no=state.get("template_no"),
                        content=result,
                        existing_evidence=existing_models + new_items,
                        phase="DIAGNOSIS",
                    )
                    if is_new and ev is not None:
                        new_items.append(ev)

        execution_trace.extend(t.model_dump(mode="json") for t in task.traces)
        merged_evidence = EvidenceService.merge_deduplicated(existing_raw, new_items)

        return {
            "diagnosis_plan": {**plan, "successful_calls": successes},
            "evidence": merged_evidence,
            "diagnosis_result": diagnosis_result,
            "execution_trace": execution_trace,
            "budget_exhausted": budget_exhausted,
            "error_message": error_message,
        }

    return collect_evidence_node
