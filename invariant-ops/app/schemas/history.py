from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, model_validator
from pydantic.alias_generators import to_camel


class CamelHistoryModel(BaseModel):
    model_config = ConfigDict(
        alias_generator=to_camel,
        populate_by_name=True,
    )


class HistoricalCase(CamelHistoryModel):
    """Structured historical diagnosis case stored in data/invariant_ops.db (data-model.md §3).

    Invariant: root_cause_confirmed=True is strictly forbidden unless root_cause_codes is non-empty.
    """

    case_id: str = Field(min_length=1)
    diagnosis_id: str = Field(min_length=1)
    template_no: str = Field(min_length=1)
    invariant_id: str = Field(min_length=1)
    symptom: str = Field(min_length=1)
    root_cause_codes: list[str] = Field(default_factory=list)
    root_cause_confirmed: bool = False
    evidence_summary: dict[str, Any] = Field(default_factory=dict)
    action_type: str | None = None
    execution_reported_status: str | None = None
    reverification_verdict: str | None = None
    created_at: datetime

    @model_validator(mode="after")
    def enforce_confirmed_requires_root_cause(self) -> "HistoricalCase":
        if self.root_cause_confirmed and not self.root_cause_codes:
            raise ValueError(
                "root_cause_confirmed=True requires at least one confirmed root_cause_code"
            )
        return self


class HistoricalCaseListResponse(CamelHistoryModel):
    """Response DTO for GET /cases (api-spec.md §5.3)."""

    total: int = Field(ge=0)
    items: list[HistoricalCase] = Field(default_factory=list)
