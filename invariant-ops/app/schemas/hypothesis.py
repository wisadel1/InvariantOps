from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator


HypothesisStatus = Literal["PROPOSED", "SUPPORTED", "REFUTED", "UNVERIFIED"]

ShortText = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=240)]
Description = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=480)]
LENGTH_GUIDANCE = "描述尽量在240字内，保留关键限定条件，最多480字。每条待补证据最多240字。"


class OpenCandidate(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    category: Literal["OTHER"]
    description: Description
    supporting_evidence_ids: list[str] = Field(min_length=1, max_length=8)
    opposing_evidence_ids: list[str] = Field(default_factory=list, max_length=8)
    missing_evidence: list[ShortText] = Field(min_length=1, max_length=3)

    @model_validator(mode="before")
    @classmethod
    def discard_display_text(cls, raw):
        if not isinstance(raw, dict):
            return raw
        display = {"title", "summary", "reason", "explanation"}
        return {k: v for k, v in raw.items() if k not in display or not isinstance(v, str)}

    @model_validator(mode="after")
    def distinct_references(self):
        refs = self.supporting_evidence_ids + self.opposing_evidence_ids
        if len(set(refs)) != len(refs):
            raise ValueError("Repeated or conflicting evidence references")
        return self


class Hypothesis(BaseModel):
    """Diagnostic hypothesis linked to evidence IDs (data-model.md §2.2).

    Constraint: verification_status == "SUPPORTED" requires at least one supporting_evidence_id.
    confidence must never replace deterministic verification conclusions.
    """

    hypothesis_id: str = Field(min_length=1)
    category: Literal["OTHER"] | None = None
    missing_evidence: list[str] = Field(default_factory=list)
    description: str = Field(min_length=1)
    root_cause_code: str | None = None
    supporting_evidence_ids: list[str] = Field(default_factory=list)
    opposing_evidence_ids: list[str] = Field(default_factory=list)
    verification_status: HypothesisStatus = "PROPOSED"
    confidence: float | None = Field(default=None, ge=0.0, le=1.0)

    @model_validator(mode="after")
    def require_evidence_for_supported(self) -> "Hypothesis":
        if self.category == "OTHER" and (
            self.verification_status != "UNVERIFIED" or self.root_cause_code is not None
            or self.confidence is not None or not self.supporting_evidence_ids or not self.missing_evidence
        ):
            raise ValueError("Open hypotheses must remain unverified with references and gaps")
        if self.verification_status == "SUPPORTED" and not self.supporting_evidence_ids:
            raise ValueError(
                "SUPPORTED hypothesis must reference at least one supporting_evidence_id"
            )
        return self
