from typing import Any

from app.agent.state import DiagnosisState
from app.schemas.hypothesis import Hypothesis


_ORDER_ROOT_CAUSES = {
    "ZOMBIE_COUPON_LOCK",
    "UNLOCKED_ACTIVE_ORDER_COUPON",
    "PAID_ORDER_COUPON_NOT_REDEEMED",
    "REDEEMED_COUPON_INVALID_ORDER",
    "DUPLICATE_COUPON_ORDER_BINDING",
    "ORDER_COUPON_USER_MISMATCH",
    "EXPIRED_CREATED_ORDER_STUCK",
}


def attribute_root_cause_node(state: DiagnosisState) -> dict[str, Any]:
    """Build evidence-backed Hypothesis items and enforce anti-wrong-direction action selection."""
    evidence = state.get("evidence") or []
    result = state.get("diagnosis_result") or {}
    overall_status = result.get("overall_status")
    root_causes = list(result.get("root_cause_codes") or [])
    det_ids = [
        e["evidence_id"]
        for e in evidence
        if isinstance(e, dict) and e.get("reliability") == "DETERMINISTIC" and e.get("evidence_id")
    ]

    hypotheses: list[dict[str, Any]] = []
    for idx, code in enumerate(root_causes, start=1):
        status = "SUPPORTED" if det_ids else "UNVERIFIED"
        hyp = Hypothesis(
            hypothesis_id=f"H{idx:03d}",
            description=f"确定性校验检出根因: {code}",
            root_cause_code=code,
            supporting_evidence_ids=det_ids,
            verification_status=status,
        )
        hypotheses.append(hyp.model_dump(mode="json"))

    plan = dict(state.get("diagnosis_plan") or {})
    if overall_status == "PASS":
        plan["needs_proposal"] = False
        plan["recommended_action"] = "NO_ACTION"
        return {
            "hypotheses": hypotheses,
            "diagnosis_plan": plan,
            "final_status": "HEALTHY",
        }

    if overall_status != "FAIL":
        plan["needs_proposal"] = False
        plan["recommended_action"] = "NO_ACTION"
        return {
            "hypotheses": hypotheses,
            "diagnosis_plan": plan,
            "final_status": "INCONCLUSIVE",
        }

    # Anti-wrong-direction action mapping (ADR-003 / security-and-repair-safety.md §4)
    latest_sample = ((result.get("samples_detail") or [{}])[-1]) if result.get("samples_detail") else {}
    redis_rem = latest_sample.get("redis_remaining")
    actual_rem = latest_sample.get("actual_remaining")
    db_counter_rem = latest_sample.get("db_counter_remaining")

    if "COUPON_OVERSOLD" in root_causes or "REDIS_OVER_ALLOCATED_RISK" in root_causes:
        action = "NO_ACTION"
        risk_level = "CRITICAL"
    elif "DB_ISSUED_COUNTER_DRIFT" in root_causes and actual_rem is not None and redis_rem == actual_rem:
        # Strictly forbid ALIGN_REDIS_STOCK when Redis already matches authoritative COUNT(user_coupon).
        action = "FIX_DB_ISSUED_COUNTER"
        risk_level = "HIGH"
    elif (
        "REDIS_PRE_DEDUCT_LEAK" in root_causes
        and db_counter_rem is not None
        and db_counter_rem == actual_rem
        and (redis_rem is None or redis_rem < actual_rem)
    ):
        action = "ALIGN_REDIS_STOCK"
        risk_level = "HIGH"
    elif any(code in _ORDER_ROOT_CAUSES for code in root_causes):
        action = "INVESTIGATE_ORDER_COUPON"
        risk_level = "HIGH"
    else:
        action = "NO_ACTION"
        risk_level = "HIGH"

    plan["needs_proposal"] = True
    plan["recommended_action"] = action
    plan["recommended_risk_level"] = risk_level
    return {
        "hypotheses": hypotheses,
        "diagnosis_plan": plan,
    }
