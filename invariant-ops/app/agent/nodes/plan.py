import json
import time
from typing import Any

from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import HumanMessage, SystemMessage
from pydantic import ValidationError

from app.agent.plan_guard import HYPOTHESES, MAX_REPLANS, select_tools
from app.agent.planner_memory import build_memory
from app.agent.prompts import PLANNER_SYSTEM_PROMPT, STRUCTURED_PLANNER_PROMPT
from app.agent.state import DiagnosisState
from app.agent.structured import plan_format, supports_schema
from app.agent.stock_context import stock_context
from app.schemas.hypothesis import OpenCandidate
from app.tools.http_register import READ_ONLY_TOOL_NAMES


def _deterministic_plan(state: DiagnosisState, template_no: str) -> dict[str, Any]:
    evidence = state.get("evidence") or []
    seen_types = {e.get("evidence_type") for e in evidence if isinstance(e, dict)}

    if "INVARIANT_RESULT" not in seen_types:
        tools = [
            {"name": "verify_invariants", "args": {"template_no": template_no, "samples": 3, "interval_ms": 0}}
        ]
        # A definitive verdict ends the graph, so collect explicitly requested logs now.
        if "日志" in (state.get("user_request") or "") and state.get("trace_id"):
            tools.append({"name": "search_logs", "args": {"filter_trace_id": state["trace_id"], "limit": 20}})
        return {
            "next_tools": tools,
            "reason": "deterministic_initial_verify",
        }
    if "ISSUANCE_AUDIT" not in seen_types and "ORDER_AUDIT" not in seen_types:
        return {
            "next_tools": [
                {"name": "audit_issuance", "args": {"template_no": template_no}},
                {"name": "audit_orders", "args": {"template_no": template_no}},
            ],
            "reason": "deterministic_audit_followup",
        }
    if "LOG_ENTRY" not in seen_types:
        return {
            "next_tools": [
                {"name": "search_logs", "args": {"filter_trace_id": state.get("trace_id"), "limit": 50}}
            ],
            "reason": "deterministic_log_lookup",
        }
    return {"next_tools": [], "reason": "no_more_read_only_steps"}


def eligible_refs(memory, state):
    visible = {
        item.evidence_id for item in memory.evidence
        if not item.facts.get("truncated") and not item.facts.get("has_more")
        and item.facts.get("reported_samples") == item.facts.get("available_samples")
    }
    expected = f"template:{state.get('template_no')}"
    return {
        row["evidence_id"] for row in state.get("evidence", [])
        if isinstance(row, dict) and isinstance(row.get("evidence_id"), str)
        and row["evidence_id"] in visible
        and {e for e in row.get("related_entities", []) if e.startswith("template:")} == {expected}
    }


def _checked_hypothesis(raw, memory, state):
    if isinstance(raw, str):
        return raw if raw in HYPOTHESES else None
    try:
        candidate = OpenCandidate.model_validate(raw)
    except ValidationError:
        return None
    refs = candidate.supporting_evidence_ids + candidate.opposing_evidence_ids
    return candidate.model_dump() if set(refs) <= eligible_refs(memory, state) else None


def parse_json_response(response):
    raw = response.content
    if isinstance(raw, list):
        raw = response.text
    if not isinstance(raw, str):
        raise ValueError("Missing planner text")
    raw = raw.strip()
    if raw.startswith("```json") and raw.endswith("```"):
        raw = raw[7:-3].strip()
    return json.loads(raw)


def parse_plan_response(response):
    parsed = parse_json_response(response)
    if not isinstance(parsed, dict) or not isinstance(parsed.get("next_tools"), list):
        raise ValueError("Invalid planner JSON")
    return parsed


def _try_llm_plan(
    chat_model: BaseChatModel | None,
    state: DiagnosisState,
    template_no: str,
    max_tool_calls: int,
    feedback: dict,
    claim_facts=None,
) -> dict[str, Any] | None:
    if chat_model is None:
        return None
    try:
        memory = build_memory(state, max_tool_calls, named=True)
        refs = eligible_refs(memory, state)
        options = {}
        prompt = PLANNER_SYSTEM_PROMPT
        if supports_schema(chat_model):
            options["response_format"] = plan_format(template_no, refs, memory.remaining_calls)
            prompt = STRUCTURED_PLANNER_PROMPT
        resp = chat_model.invoke(
            [
                SystemMessage(content=prompt),
                HumanMessage(content=json.dumps({
                    "template_no": template_no,
                    "step": state.get("step_count", 0),
                    "user_request": state.get("user_request", ""),
                    "memory": memory.model_dump(mode="json"),
                    "rejections": feedback,
                    "hypothesis_labels": HYPOTHESES,
                    **stock_context(claim_facts, memory, state, refs),
                }, ensure_ascii=False, separators=(",", ":"))),
            ], **options
        )
        parsed = parse_plan_response(resp)
        filtered = [
            t
            for t in parsed["next_tools"]
            if isinstance(t, dict)
            and t.get("name") in READ_ONLY_TOOL_NAMES
            and isinstance(t.get("args"), dict)
        ]
        return {
            "next_tools": filtered,
            "blocked": bool(parsed["next_tools"]) and not filtered,
            "hypothesis": _checked_hypothesis(parsed.get("hypothesis"), memory, state),
            "reason": "llm_plan",
        }
    except Exception:
        return None


def make_plan_investigation_node(chat_model: BaseChatModel | None = None, *, max_tool_calls: int = 12,
                                 verify_first: bool = False, claim_facts=None):
    def plan_investigation_node(state: DiagnosisState) -> dict[str, Any]:
        step_count = int(state.get("step_count", 0)) + 1
        max_steps = int(state.get("max_steps", 8))
        template_no = state.get("template_no") or ""

        no_calls_left = state.get("budget_exhausted") or len(state.get("execution_trace") or []) >= max_tool_calls
        if step_count > max_steps or no_calls_left:
            return {
                "step_count": step_count,
                "budget_exhausted": True,
                "diagnosis_plan": {
                    **(state.get("diagnosis_plan") or {}),
                    "next_tools": [],
                    "reason": "budget_exhausted" if no_calls_left else "max_steps_reached",
                },
            }

        plan = dict(state.get("diagnosis_plan") or {})
        used = plan.get("replans_used", 0)
        feedback = plan.get("rejections", {})
        labels = list(plan.get("pending_labels", []))
        remaining = max_tool_calls - len(state.get("execution_trace") or [])
        initial = verify_first and not state.get("execution_trace") and not state.get("evidence")
        while True:
            proposal = None if initial else _try_llm_plan(
                chat_model, state, template_no, max_tool_calls, feedback, claim_facts
            )
            candidate = proposal or _deterministic_plan(state, template_no)
            label = candidate.get("hypothesis")
            tools, feedback = select_tools(
                candidate["next_tools"], template_no, plan.get("successful_calls", {}),
                time.time(), remaining,
            )
            if candidate.get("blocked"):
                feedback = {"plan": "invalid_read_only_action"}
            elif (not tools and isinstance(label, dict)
                  and (state.get("diagnosis_result") or {}).get("overall_status") == "INCONCLUSIVE"
                  and not any(e.get("evidence_type") == "STOCK_SNAPSHOT"
                              for e in state.get("evidence") or [] if isinstance(e, dict))):
                feedback = {"plan": "missing_snapshot"}
            if label is not None and label not in labels:
                if not tools and feedback:
                    plan["draft"] = label
                elif len(labels) < 3:
                    labels.append(label)
                    if plan.get("draft") == label:
                        plan.pop("draft")
            if tools or not feedback:
                break
            if proposal is None or used >= MAX_REPLANS:
                break
            used += 1

        plan.update(
            next_tools=tools, replans_used=used, rejections=feedback,
            pending_labels=labels, reason=candidate["reason"] if tools else "no_more_read_only_steps",
        )
        return {"step_count": step_count, "diagnosis_plan": plan}

    return plan_investigation_node
