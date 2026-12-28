from datetime import datetime, timezone
import re
from typing import Any, get_args

from app.schemas.evidence import Evidence
from app.schemas.hypothesis import Hypothesis
from app.schemas.report import (
    DiagnosisReport,
    DiagnosisReportMetadata,
    ExecutionRecordReportView,
    FinalStatus,
)


_VALID_FINAL_STATUSES: set[str] = set(get_args(FinalStatus))
_SENSITIVE_KEY_PATTERN = re.compile(
    r"(api[_-]?key|authorization|secret|token|password|cookie|x-agent-api-key|x-admin-api-key|x-api-key)",
    re.IGNORECASE,
)


def _redact_value(value: Any, secrets: tuple[str, ...]) -> Any:
    if isinstance(value, str):
        sanitized = value
        for secret in secrets:
            if secret:
                sanitized = sanitized.replace(secret, "***")
        return sanitized
    if isinstance(value, dict):
        out: dict[str, Any] = {}
        for k, v in value.items():
            if isinstance(k, str) and _SENSITIVE_KEY_PATTERN.search(k):
                out[k] = "***"
            else:
                out[k] = _redact_value(v, secrets)
        return out
    if isinstance(value, list):
        return [_redact_value(item, secrets) for item in value]
    return value


def _resolve_final_status(state: dict[str, Any]) -> FinalStatus:
    raw = state.get("final_status")
    if isinstance(raw, str) and raw in _VALID_FINAL_STATUSES:
        return raw  # type: ignore[return-value]
    result = state.get("diagnosis_result") or {}
    overall = result.get("overall_status")
    if overall == "PASS":
        return "HEALTHY"
    if overall == "FAIL" and not state.get("proposal_id"):
        return "NO_ACTION"
    return "INCONCLUSIVE"


def _resolve_created_at(state: dict[str, Any], finished_at: datetime) -> datetime:
    candidates: list[datetime] = []
    for ev in (state.get("evidence") or []):
        if isinstance(ev, dict) and isinstance(ev.get("collected_at"), str):
            try:
                dt = datetime.fromisoformat(ev["collected_at"].replace("Z", "+00:00"))
                candidates.append(dt.astimezone(timezone.utc) if dt.tzinfo else dt.replace(tzinfo=timezone.utc))
            except ValueError:
                pass
    for tr in (state.get("execution_trace") or []):
        if isinstance(tr, dict) and isinstance(tr.get("started_at"), str):
            try:
                dt = datetime.fromisoformat(tr["started_at"].replace("Z", "+00:00"))
                candidates.append(dt.astimezone(timezone.utc) if dt.tzinfo else dt.replace(tzinfo=timezone.utc))
            except ValueError:
                pass
    return min(candidates) if candidates else finished_at


def _extract_confirmed_root_causes(diagnosis_result: dict[str, Any] | None) -> list[str]:
    """M5-REV-004 / REQ-701: ONLY Java deterministic FAIL outputs qualify as confirmed root causes."""
    if not isinstance(diagnosis_result, dict):
        return []
    if diagnosis_result.get("overall_status") != "FAIL":
        return []
    raw_codes = diagnosis_result.get("root_cause_codes") or []
    confirmed: list[str] = []
    seen: set[str] = set()
    for code in raw_codes:
        if (
            isinstance(code, str)
            and code
            and code != "SAMPLING_INCONCLUSIVE"
            and code not in seen
        ):
            seen.add(code)
            confirmed.append(code)
    return confirmed


def _collect_unresolved_questions(
    state: dict[str, Any],
    final_status: FinalStatus,
    hypotheses: list[Hypothesis],
) -> list[str]:
    questions: list[str] = []
    error_message = state.get("error_message")
    if isinstance(error_message, str) and error_message.strip():
        questions.append(error_message.strip())
    if state.get("budget_exhausted"):
        questions.append("调查预算已耗尽，部分排查步骤未完成")
    result = state.get("diagnosis_result") or {}
    if isinstance(result, dict):
        overall = result.get("overall_status")
        if overall == "INCONCLUSIVE":
            questions.append("确定性验证结果为 INCONCLUSIVE，需补充采样或排查基础设施状态")
        elif overall is None and final_status == "INCONCLUSIVE":
            questions.append("未获得确定性不变量验证结果")
    if final_status == "PROPOSAL_HASH_MISMATCH":
        questions.append("提案 proposal_hash 校验不一致，需人工审计提案变更来源")
    elif final_status == "VERIFIED_STILL_FAILING":
        questions.append("人工已报告执行成功，但独立复验仍失败，需重新排查根因")
    elif final_status == "VERIFIED_INCONCLUSIVE":
        questions.append("独立复验结果波动或失败，需二次复验确认系统是否恢复")
    for hyp in hypotheses:
        if hyp.verification_status in ("UNVERIFIED", "PROPOSED"):
            questions.append(f"假设 {hyp.hypothesis_id} 尚未获得确定性证据确认")
    # Deduplicate preserving order
    return list(dict.fromkeys(questions))


class ReportService:
    """Assembles strictly layered 6-section DiagnosisReport (TASK-702 / data-model.md §2.4)."""

    def __init__(self, *, redact_secrets: tuple[str, ...] = ()) -> None:
        self._redact_secrets = tuple(s for s in redact_secrets if s)

    def build_report(
        self,
        state: dict[str, Any],
        *,
        proposal: dict[str, Any] | None = None,
        finished_at: datetime | None = None,
    ) -> DiagnosisReport:
        resolved_finished = (finished_at or datetime.now(timezone.utc)).astimezone(timezone.utc)
        resolved_created = _resolve_created_at(state, resolved_finished)
        final_status = _resolve_final_status(state)

        # Layer 1: Metadata
        metadata = DiagnosisReportMetadata(
            diagnosis_id=str(state.get("diagnosis_id") or "unknown"),
            template_no=str(state.get("template_no") or ""),
            original_trace_id=str(state.get("trace_id") or ""),
            reverify_trace_id=state.get("reverify_trace_id"),
            final_status=final_status,
            created_at=resolved_created,
            finished_at=resolved_finished,
        )

        # Layer 2: Deterministic checks & independent reverification
        raw_det = state.get("diagnosis_result")
        deterministic_verification = (
            _redact_value(raw_det, self._redact_secrets)
            if isinstance(raw_det, dict)
            else None
        )
        raw_rev = state.get("reverification_result")
        reverification = (
            _redact_value(raw_rev, self._redact_secrets)
            if isinstance(raw_rev, dict)
            else None
        )

        # Layer 3: Raw evidence (DIAGNOSIS + REVERIFICATION, phase & reliability preserved)
        evidence_items: list[Evidence] = []
        for raw_ev in (state.get("evidence") or []) + (state.get("reverify_evidence") or []):
            if isinstance(raw_ev, Evidence):
                evidence_items.append(raw_ev)
            elif isinstance(raw_ev, dict):
                sanitized_ev = _redact_value(raw_ev, self._redact_secrets)
                evidence_items.append(Evidence.model_validate(sanitized_ev))

        # Layer 4: Hypotheses & strictly deterministic confirmed_root_causes
        hypotheses: list[Hypothesis] = []
        for raw_hyp in state.get("hypotheses") or []:
            if isinstance(raw_hyp, Hypothesis):
                raw_hyp = raw_hyp.model_dump()
            if isinstance(raw_hyp, dict):
                item = Hypothesis.model_validate(raw_hyp)
                hypotheses.append(item.model_copy(update={
                    "description": _redact_value(item.description, self._redact_secrets),
                    "missing_evidence": _redact_value(item.missing_evidence, self._redact_secrets),
                }))

        confirmed_root_causes = _extract_confirmed_root_causes(raw_det if isinstance(raw_det, dict) else None)
        unresolved_questions = _collect_unresolved_questions(state, final_status, hypotheses)

        # Layer 5: Proposal & human interaction records (OPERATOR_CLAIM explicitly labeled)
        repair_proposal: dict[str, Any] | None = None
        if isinstance(proposal, dict):
            repair_proposal = _redact_value(proposal, self._redact_secrets)
        elif state.get("proposal_id"):
            plan = state.get("diagnosis_plan") or {}
            repair_proposal = {
                "proposal_id": state.get("proposal_id"),
                "proposal_hash": state.get("proposal_hash"),
                "status": state.get("proposal_status"),
                "action_type": plan.get("recommended_action"),
                "risk_level": plan.get("recommended_risk_level"),
            }

        raw_approval = state.get("approval_record")
        if raw_approval is None and isinstance(proposal, dict):
            raw_approval = proposal.get("approval_record")
        approval_record = (
            _redact_value(raw_approval, self._redact_secrets)
            if isinstance(raw_approval, dict)
            else None
        )

        raw_execution = state.get("execution_record")
        if raw_execution is None and isinstance(proposal, dict):
            raw_execution = proposal.get("execution_record")
        execution_record = (
            ExecutionRecordReportView(
                source_nature="OPERATOR_CLAIM",
                record=_redact_value(raw_execution, self._redact_secrets),
            )
            if isinstance(raw_execution, dict)
            else None
        )

        # Layer 6: Sanitized execution trace
        execution_trace = [
            _redact_value(item, self._redact_secrets)
            for item in (state.get("execution_trace") or [])
            if isinstance(item, dict)
        ]

        return DiagnosisReport(
            metadata=metadata,
            deterministic_verification=deterministic_verification,
            reverification=reverification,
            evidence=evidence_items,
            hypotheses=hypotheses,
            confirmed_root_causes=confirmed_root_causes,
            unresolved_questions=unresolved_questions,
            repair_proposal=repair_proposal,
            approval_record=approval_record,
            execution_record=execution_record,
            execution_trace=execution_trace,
        )
