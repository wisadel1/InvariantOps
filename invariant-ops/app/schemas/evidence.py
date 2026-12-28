from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, Field


EvidenceType = Literal[
    "STOCK_SNAPSHOT",
    "INVARIANT_RESULT",
    "ISSUANCE_AUDIT",
    "ORDER_AUDIT",
    "LOG_ENTRY",
    "HISTORICAL_CASE",
    "REVERIFICATION_RESULT",
]
EvidenceReliability = Literal["DETERMINISTIC", "OBSERVATIONAL", "UNTRUSTED_TEXT"]
EvidencePhase = Literal["DIAGNOSIS", "REVERIFICATION"]


class Evidence(BaseModel):
    """Structured evidence record strictly separated by phase and reliability (data-model.md §2.1)."""

    evidence_id: str = Field(min_length=1)
    diagnosis_id: str = Field(min_length=1)
    trace_id: str = Field(min_length=1)
    phase: EvidencePhase = "DIAGNOSIS"
    source: str = Field(min_length=1)
    evidence_type: EvidenceType
    collected_at: datetime
    content: dict[str, Any] = Field(default_factory=dict)
    reliability: EvidenceReliability
    related_entities: list[str] = Field(default_factory=list)
    source_reference: str | None = None
    dedupe_key: str = Field(min_length=1)
