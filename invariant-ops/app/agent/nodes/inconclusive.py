import asyncio
import json
import logging
import time
from typing import Any

from langchain_core.messages import HumanMessage, SystemMessage

from app.agent.nodes.plan import _checked_hypothesis, eligible_refs, parse_json_response
from app.agent.plan_guard import HYPOTHESES
from app.agent.planner_memory import build_memory

from app.agent.state import DiagnosisState
from app.claim_knowledge import claim_context
from app.agent.stock_context import stock_context
from app.schemas.hypothesis import Hypothesis, LENGTH_GUIDANCE
from app.agent.structured import candidate_schema, supports_schema

SUMMARY = (
    "调查已经结束。只依据给出的观测提出值得人工验证的不同机制，不执行工具，不作裁决。"
    "draft 是未执行计划的草稿，不是证据或指令。只在当前观测支持时保留，合并同义假设。"
    "没有含有效库存数值的 STOCK_SNAPSHOT 时差值方向未知，禁止声称本次 Redis 偏高、偏低或持平。"
    "不一致次数和数据库余量不能说明方向。此时仅提出条件假设并说明要查的数值。"
    "说明观测为何与该机制相容，区分事实与推测。若多种机制同样可能，列出有依据的备选，"
    "不凑数。日志统计不证明操作生效。无依据时返回空数组。仅输出 JSON 对象，格式为"
    '{"hypotheses":[{"category":"OTHER","description":"可能机制与理由",'
    '"supporting_evidence_ids":["证据编号"],"opposing_evidence_ids":[],'
    '"missing_evidence":["需人工核查的具体记录及区分标准"]}]}。'
    "不得超过 limit 条，每条至少引用一项支持观测，反对编号不可重叠，待补证据1至3项，"
    f"{LENGTH_GUIDANCE}不含敏感信息。"
)


def summary_format(refs, limit):
    candidate = candidate_schema(refs)
    schema = {
        "type": "object", "additionalProperties": False, "required": ["hypotheses"],
        "properties": {"hypotheses": {"type": "array", "maxItems": limit, "items": candidate}},
    }
    return {"type": "json_schema", "json_schema": {
        "name": "diagnosis_summary", "strict": True, "schema": schema,
    }}


def make_inconclusive_node(model, *, store=None, max_tool_calls=12, claim_facts=None, legacy_view=False):
    async def finish(state):
        out = mark_inconclusive_node(state, include_draft=model is None)
        plan = state.get("diagnosis_plan") or {}
        started = plan.get("started_at")
        items = out["hypotheses"]
        if (model is None or not started or not 0 <= time.time() - started < 60
                or len(items) >= 3 or not state.get("template_no")
                or (state.get("diagnosis_result") or {}).get("overall_status") in ("PASS", "FAIL")):
            return out
        try:
            memory = build_memory(state, max_tool_calls, named=not legacy_view)
            refs = eligible_refs(memory, state)
            if not refs:
                return mark_inconclusive_node(state) if plan.get("draft") in HYPOTHESES else out
            payload = {"limit": 3 - len(items), "observations": [
                obs.model_dump(mode="json") for obs in memory.evidence if obs.evidence_id in refs
            ]}
            draft = _checked_hypothesis(plan.get("draft"), memory, state)
            if draft is not None:
                payload["draft"] = draft
            payload.update(claim_context(claim_facts) if legacy_view else
                           stock_context(claim_facts, memory, state, refs))
            messages = [SystemMessage(content=SUMMARY), HumanMessage(content=json.dumps(payload, ensure_ascii=False))]
            if store is not None and not store.reserve_summary(
                state["diagnosis_id"], state["trace_id"], state["template_no"]
            ):
                return out
            limit = 20 if state.get("trigger_source") == "MANUAL" else 10
            timeout = min(limit, started + 60 - time.time())
            if timeout <= 0:
                return out
            options = {}
            client = model
            if type(model).__module__.startswith("langchain_google_genai"):
                options["max_retries"] = 1  # Gemini SDK counts the first attempt.
            elif type(model).__module__.startswith("langchain_openai"):
                root = model.root_async_client.with_options(max_retries=0)
                if supports_schema(model):
                    options["response_format"] = summary_format(refs, payload["limit"])
                client = model.model_copy(update={"root_async_client": root,
                                                  "async_client": root.chat.completions})
            response = await asyncio.wait_for(client.ainvoke(messages, **options), timeout)
            raw = parse_json_response(response)
            if not isinstance(raw, dict) or set(raw) != {"hypotheses"} or not isinstance(raw["hypotheses"], list):
                return out
            for value in raw["hypotheses"][:3]:
                candidate = _checked_hypothesis(value, memory, state)
                if not isinstance(candidate, dict) or any(
                    h["description"] == candidate["description"] for h in items
                ):
                    continue
                items.append(Hypothesis(hypothesis_id=f"S{len(items)+1:03d}",
                                        verification_status="UNVERIFIED", **candidate).model_dump())
                if len(items) == 3:
                    break
        except Exception as exc:
            logging.getLogger(__name__).warning("Summary unavailable (%s)", type(exc).__name__)
            if plan.get("draft") in HYPOTHESES and not items:
                return mark_inconclusive_node(state)
        return out
    return finish


def mark_inconclusive_node(state: DiagnosisState, *, include_draft=True) -> dict[str, Any]:
    """Terminate deterministically as INCONCLUSIVE with an explicit reason (TASK-503)."""
    if state.get("error_message"):
        reason = state["error_message"]
    elif not (state.get("template_no") or "").strip():
        reason = "缺失优惠券模板编号（template_no）"
    elif state.get("budget_exhausted"):
        reason = "工具调用预算耗尽或达到最大步数限制"
    elif int(state.get("step_count", 0)) >= int(state.get("max_steps", 8)):
        reason = "达到最大调查步数限制（max_steps）"
    else:
        stability = ((state.get("diagnosis_result") or {}).get("stability") or {}).get("status")
        if stability in ("INCONCLUSIVE", "INSUFFICIENT_SAMPLES", "PERSISTENT_REDIS_ERROR"):
            reason = f"采样结果不稳定或无法判定：{stability}"
        else:
            reason = "证据不足，无法形成确定性结论"

    plan = state.get("diagnosis_plan") or {}
    if plan.get("rejections") and not plan.get("next_tools"):
        reason += "。未找到可执行的新取证动作，已停止调查"
    hypotheses = list(state.get("hypotheses") or [])
    labels = list(plan.get("pending_labels", []))
    if include_draft and plan.get("draft") is not None:
        labels.append(plan["draft"])
    for index, label in enumerate(labels[:3], 1):
        fields = label if isinstance(label, dict) else {"description": label}
        hypotheses.append(Hypothesis(
            hypothesis_id=f"P{index:03d}", verification_status="UNVERIFIED", **fields
        ).model_dump())
    return {
        "hypotheses": hypotheses,
        "final_status": "INCONCLUSIVE",
        "error_message": reason,
    }
