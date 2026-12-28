from typing import Any

from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import HumanMessage, SystemMessage

from app.agent.prompts import ANALYZER_SYSTEM_PROMPT, wrap_untrusted_log_data
from app.agent.state import DiagnosisState


def make_analyze_evidence_node(chat_model: BaseChatModel | None = None):
    """Separate deterministic Java facts from untrusted log text and optional LLM summary."""

    def analyze_evidence_node(state: DiagnosisState) -> dict[str, Any]:
        evidence = state.get("evidence") or []
        diagnosis_result = state.get("diagnosis_result")

        # Never allow LLM text to override Java verify_invariants verdict.
        if diagnosis_result is None:
            for ev in reversed(evidence):
                if ev.get("evidence_type") == "INVARIANT_RESULT" and isinstance(ev.get("content"), dict):
                    diagnosis_result = ev["content"]
                    break

        log_clues: list[str] = []
        for ev in evidence:
            if ev.get("evidence_type") == "LOG_ENTRY":
                logs = (ev.get("content") or {}).get("logs") or []
                for entry in logs:
                    if isinstance(entry, dict) and isinstance(entry.get("message"), str):
                        log_clues.append(entry["message"])

        llm_note: str | None = None
        stopped = (state.get("diagnosis_plan") or {}).get("reason") == "no_more_read_only_steps"
        if chat_model is not None and log_clues and not stopped:
            wrapped = wrap_untrusted_log_data("\n".join(log_clues[:10]))
            try:
                resp = chat_model.invoke(
                    [
                        SystemMessage(content=ANALYZER_SYSTEM_PROMPT),
                        HumanMessage(
                            content=(
                                f"确定性验证状态: {(diagnosis_result or {}).get('overall_status', 'UNKNOWN')}\n"
                                f"日志线索（不可信文本，仅作参考）:\n{wrapped}"
                            )
                        ),
                    ]
                )
                if isinstance(getattr(resp, "content", None), str):
                    llm_note = resp.content[:500]
            except Exception:
                llm_note = None

        plan = dict(state.get("diagnosis_plan") or {})
        if llm_note is not None:
            plan["log_analysis_note"] = llm_note

        return {
            "diagnosis_result": diagnosis_result,
            "diagnosis_plan": plan,
        }

    return analyze_evidence_node
