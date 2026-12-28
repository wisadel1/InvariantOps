from datetime import datetime, timedelta, timezone
from typing import Any
from uuid import uuid4

from app.agent.state import DiagnosisState
from app.harness.context import HarnessContext
from app.harness.exceptions import ToolArgumentsError, ToolExecutionError
from app.harness.policy import HarnessPolicy
from app.harness.runner import HarnessRunner
from app.schemas.harness import HarnessTask


def _latest_sample(result: dict[str, Any]) -> dict[str, Any]:
    samples = result.get("samples_detail") or []
    return samples[-1] if samples and isinstance(samples[-1], dict) else {}


def _select_safe_proposal_spec(
    result: dict[str, Any],
    plan: dict[str, Any],
) -> dict[str, Any]:
    """Deterministically enforce anti-wrong-direction rules (security-and-repair-safety.md §4)."""
    root_causes = list(result.get("root_cause_codes") or [])
    sample = _latest_sample(result)
    redis_rem = sample.get("redis_remaining")
    db_counter_rem = sample.get("db_counter_remaining")
    actual_rem = sample.get("actual_remaining")

    prohibited: list[str] = [
        "严禁在领券高峰期执行人工库存修改",
        "严禁未检查 RabbitMQ 积压直接覆盖 Redis",
    ]
    precheck: list[str] = [
        "确认权威余量口径为 total_quantity - COUNT(user_coupon)",
        "查看 RabbitMQ coupon.claim.queue ready=0 且 unacked=0",
        "确认避开领券流量高峰（Java coupon_deduct.lua 暂无维修态锁，回滚使用裸 INCR）",
        "完成后回填 Admin API 并触发 Agent 独立复验",
    ]

    recommended_target: int | None = None
    invariant_id = (
        (result.get("violated_invariants") or ["STOCK_CONSISTENCY"])[0]
    )

    if "COUPON_OVERSOLD" in root_causes or "REDIS_OVER_ALLOCATED_RISK" in root_causes:
        action_type = "NO_ACTION"
        risk_level = "CRITICAL"
        risk_summary = "检出超发/超卖高危风险，严禁调高 Redis，须立即人工排查止血"
        prohibited.append("严禁调高 Redis 库存")
    elif "DB_ISSUED_COUNTER_DRIFT" in root_causes and actual_rem is not None and redis_rem == actual_rem:
        action_type = "FIX_DB_ISSUED_COUNTER"
        risk_level = "HIGH"
        risk_summary = "模板计数漂移但 Redis 与真实余量一致，仅需核查校准数据库计数"
        prohibited.append("严禁调高或覆盖 Redis 库存（Redis 与 COUNT(user_coupon) 已一致）")
    elif (
        "REDIS_PRE_DEDUCT_LEAK" in root_causes
        and actual_rem is not None
        and db_counter_rem is not None
        and db_counter_rem == actual_rem
        and (redis_rem is None or redis_rem < actual_rem)
    ):
        action_type = "ALIGN_REDIS_STOCK"
        risk_level = "HIGH"
        recommended_target = actual_rem
        risk_summary = f"确认无 MQ 积压与低峰窗口后，按 Runbook 将 Redis 对齐至权威余量 {actual_rem}"
        prohibited.append("严禁直接依据 issued_quantity 覆盖 Redis")
    else:
        planned = plan.get("recommended_action")
        if planned == "INVESTIGATE_ORDER_COUPON":
            action_type = "INVESTIGATE_ORDER_COUPON"
            risk_level = "HIGH"
            risk_summary = "检出订单与优惠券三态绑定异常，需人工核查订单与券记录"
        else:
            action_type = "NO_ACTION"
            risk_level = "CRITICAL" if plan.get("recommended_risk_level") == "CRITICAL" else "HIGH"
            risk_summary = "多因子漂移或前提不满足，严禁自动对齐 Redis，须人工排查"
            prohibited.append("严禁未经人工核算直接调高 Redis")

    return {
        "invariant_id": invariant_id,
        "action_type": action_type,
        "risk_level": risk_level,
        "risk_summary": risk_summary,
        "observed_redis_remaining": redis_rem,
        "observed_db_counter_remaining": db_counter_rem,
        "observed_actual_remaining": actual_rem,
        "recommended_target_value": recommended_target,
        "root_cause_codes": root_causes,
        "prohibited_actions": prohibited,
        "precheck_checklist": precheck,
    }


def make_create_repair_proposal_node(
    harness_runner: HarnessRunner,
    *,
    ttl_seconds: int = 3600,
):
    """Create immutable repair proposal strictly through HarnessRunner (propose_repair only, max 1 call)."""

    async def create_repair_proposal_node(state: DiagnosisState) -> dict[str, Any]:
        result = state.get("diagnosis_result") or {}
        plan = state.get("diagnosis_plan") or {}
        evidence = state.get("evidence") or []
        evidence_ids = [
            e["evidence_id"] for e in evidence if isinstance(e, dict) and e.get("evidence_id")
        ]

        spec = _select_safe_proposal_spec(result, plan)
        expires_at = (
            datetime.now(timezone.utc) + timedelta(seconds=max(120, min(ttl_seconds, 86_400)))
        ).strftime("%Y-%m-%dT%H:%M:%SZ")

        args = {
            "idempotency_key": f"prop-{state['diagnosis_id']}-v1",
            "diagnosis_id": state["diagnosis_id"],
            "template_no": state["template_no"],
            "invariant_id": spec["invariant_id"],
            "action_type": spec["action_type"],
            "observed_redis_remaining": spec["observed_redis_remaining"],
            "observed_db_counter_remaining": spec["observed_db_counter_remaining"],
            "observed_actual_remaining": spec["observed_actual_remaining"],
            "recommended_target_value": spec["recommended_target_value"],
            "root_cause_codes": spec["root_cause_codes"],
            "evidence_ids": evidence_ids,
            "risk_level": spec["risk_level"],
            "risk_summary": spec["risk_summary"],
            "prohibited_actions": spec["prohibited_actions"],
            "precheck_checklist": spec["precheck_checklist"],
            "expires_at": expires_at,
        }

        policy = HarnessPolicy(
            allowed_tools={"propose_repair"},
            max_tool_calls=1,
            timeout_seconds=10.0,
        )
        task = HarnessTask(task_id=uuid4(), trace_id=state.get("trace_id"))
        context = HarnessContext(task, policy)
        execution_trace = list(state.get("execution_trace") or [])

        try:
            proposal = await harness_runner.execute_tool(context, "propose_repair", args)
        except (ToolArgumentsError, ToolExecutionError, Exception) as exc:
            execution_trace.extend(t.model_dump(mode="json") for t in task.traces)
            return {
                "execution_trace": execution_trace,
                "proposal_status": None,
                "final_status": "INCONCLUSIVE",
                "error_message": f"创建修复提案失败：{exc}",
            }

        execution_trace.extend(t.model_dump(mode="json") for t in task.traces)
        return {
            "execution_trace": execution_trace,
            "proposal_id": proposal.get("proposal_id"),
            "proposal_hash": proposal.get("proposal_hash"),
            "proposal_status": proposal.get("status"),
            "diagnosis_plan": {**plan, "recommended_action": spec["action_type"]},
        }

    return create_repair_proposal_node
