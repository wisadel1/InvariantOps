"""Bounded, transient planner input. No log text, entity lists or raw arguments."""
from collections import Counter
from datetime import datetime

from pydantic import BaseModel, Field, ValidationError

from app.agent.state import DiagnosisState
from app.agent.stock_context import named_facts
from app.clients.campus_coupon.schemas import (
    AnomalyBucketDTO, InvariantVerificationDTO, IssuanceAuditDTO, LogQueryResponseDTO,
    OrderAuditDTO, StockSnapshotDTO,
)
from app.schemas.evidence import Evidence, EvidenceReliability, EvidenceType
from app.schemas.harness import ToolExecutionStatus, ToolExecutionTrace
from app.tools.http_register import READ_ONLY_TOOL_NAMES

MAX_BYTES = 4096
_SOURCES = {
    "STOCK_SNAPSHOT": (StockSnapshotDTO, "OBSERVATIONAL"),
    "INVARIANT_RESULT": (InvariantVerificationDTO, "DETERMINISTIC"),
    "ISSUANCE_AUDIT": (IssuanceAuditDTO, "DETERMINISTIC"),
    "ORDER_AUDIT": (OrderAuditDTO, "DETERMINISTIC"),
    "LOG_ENTRY": (LogQueryResponseDTO, "UNTRUSTED_TEXT"),
}


class Observation(BaseModel):
    evidence_id: str = Field(pattern=r"^E[0-9]{3,10}$")
    evidence_type: EvidenceType
    reliability: EvidenceReliability
    collected_at: datetime
    facts: dict[str, int | str | bool | None]


class Call(BaseModel):
    tool: str
    status: ToolExecutionStatus
    started_at: datetime


class PlannerMemory(BaseModel):
    remaining_calls: int
    omitted_calls: int
    omitted_evidence: int
    calls: list[Call] = Field(default_factory=list)
    evidence: list[Observation] = Field(default_factory=list)


def _facts(dto):
    if isinstance(dto, StockSnapshotDTO):
        qty = dto.redis.remaining_quantity if dto.redis.status == "PRESENT" else None
        return dict(redis_status=dto.redis.status, redis_stock=qty,
                    actual_remaining=dto.mysql.actual_remaining, issued=dto.mysql.issued_quantity,
                    actual_issued=dto.mysql.actual_issued_count,
                    difference=None if qty is None else qty - dto.mysql.actual_remaining)
    if isinstance(dto, InvariantVerificationDTO):
        return dict(overall=dto.overall_status, stability=dto.stability.status,
                    reported_samples=dto.stability.sample_count, available_samples=len(dto.samples_detail),
                    mismatches=dto.stability.mismatch_count, actual_remaining=dto.issuance_summary.actual_remaining,
                    **{name: True for name in dto.violated_invariants})
    if isinstance(dto, IssuanceAuditDTO):
        return dict(status=dto.status, actual_issued=dto.actual_issued_count, difference=dto.issuance_diff,
                    oversold=dto.is_oversold, anomalies=dto.total_anomalies, has_more=dto.has_more)
    if isinstance(dto, OrderAuditDTO):
        buckets = {key: value for key, value in dto if isinstance(value, AnomalyBucketDTO)}
        return dict(status=dto.status, has_more=any(b.has_more for b in buckets.values()),
                    **{key: b.count for key, b in buckets.items()})
    if isinstance(dto, LogQueryResponseDTO):
        return dict(total=dto.total, returned=len(dto.logs), truncated=dto.truncated, has_more=dto.has_more,
                    errors=sum(entry.level == "ERROR" for entry in dto.logs),
                    warnings=sum(entry.level == "WARN" for entry in dto.logs))
    raise ValueError("Unsupported evidence")


def _observation(raw, state):
    item = Evidence.model_validate(raw)
    if (item.phase != "DIAGNOSIS" or item.diagnosis_id != state.get("diagnosis_id")
            or item.trace_id != state.get("trace_id") or item.evidence_type not in _SOURCES):
        return None
    schema, reliability = _SOURCES[item.evidence_type]
    if item.reliability != reliability:
        return None
    dto = schema.model_validate(item.content, strict=True)
    if getattr(dto, "template_no", state.get("template_no")) != state.get("template_no"):
        return None
    return Observation(evidence_id=item.evidence_id, evidence_type=item.evidence_type,
                       reliability=item.reliability, collected_at=item.collected_at, facts=_facts(dto))


def build_memory(state: DiagnosisState, max_tool_calls: int, *, named=False) -> PlannerMemory:
    traces = state.get("execution_trace") or []
    evidence = state.get("evidence") or []
    view = PlannerMemory(remaining_calls=max(0, max_tool_calls - len(traces)),
                         omitted_calls=len(traces), omitted_evidence=len(evidence))
    for raw in traces[-8:]:
        try:
            trace = ToolExecutionTrace.model_validate(raw)
        except ValidationError:
            continue
        if trace.tool_name in READ_ONLY_TOOL_NAMES and trace.trace_id == state.get("trace_id"):
            view.calls.append(Call(tool=trace.tool_name, status=trace.status, started_at=trace.started_at))
            view.omitted_calls -= 1
    # Prioritize the latest observation of each type, then fill with older snapshots.
    candidates = []
    seen = set()
    ids = Counter(row["evidence_id"] for row in evidence
                  if isinstance(row, dict) and isinstance(row.get("evidence_id"), str))
    for index, raw in reversed(list(enumerate(evidence))):
        try:
            item = _observation(raw, state)
        except ValidationError:
            continue
        if item and ids[item.evidence_id] == 1:
            if named:
                item.facts = named_facts(item.evidence_type, item.facts)
            candidates.append((item.evidence_type in seen, index, item))
            seen.add(item.evidence_type)
    selected = []
    for _, index, item in sorted(candidates, key=lambda row: row[0]):
        view.evidence.append(item)
        if len(view.model_dump_json().encode()) > MAX_BYTES:
            view.evidence.pop()
            continue
        selected.append((index, item))
        view.omitted_evidence -= 1
    view.evidence = [item for _, item in sorted(selected)]
    return view
