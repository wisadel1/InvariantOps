import re
import time
from typing import Any

from app.agent.state import DiagnosisState


_TEMPLATE_NO_PATTERN = re.compile(r"\b(T[A-Za-z0-9_-]{3,63})\b")


def task_understand_node(state: DiagnosisState) -> dict[str, Any]:
    """Parse template_no and initial scope. Never fabricates a missing template_no."""
    explicit = (state.get("template_no") or "").strip()
    if explicit:
        template_no = explicit
    else:
        match = _TEMPLATE_NO_PATTERN.search(state.get("user_request") or "")
        template_no = match.group(1) if match else ""

    if not template_no:
        return {
            "template_no": "",
            "final_status": "INCONCLUSIVE",
            "error_message": "缺失优惠券模板编号（template_no），无法发起确定性诊断",
            "diagnosis_plan": {"next_tools": [], "needs_proposal": False, "reason": "missing_template_no"},
        }

    return {
        "template_no": template_no,
        "step_count": state.get("step_count", 0),
        "max_steps": state.get("max_steps", 8),
        "budget_exhausted": bool(state.get("budget_exhausted", False)),
        "evidence": list(state.get("evidence") or []),
        "reverify_evidence": list(state.get("reverify_evidence") or []),
        "hypotheses": list(state.get("hypotheses") or []),
        "execution_trace": list(state.get("execution_trace") or []),
        "diagnosis_plan": {
            "started_at": time.time(),
            "target_invariants": [
                "STOCK_CONSISTENCY",
                "ISSUANCE_CONSISTENCY",
                "ORDER_COUPON_BINDING",
            ],
            "next_tools": [],
            "needs_proposal": False,
        },
    }
