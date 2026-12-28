import pytest
from pydantic import ValidationError

from app.schemas.evidence import Evidence
from app.schemas.hypothesis import Hypothesis
from app.services.evidence_service import EvidenceService


def test_hypothesis_supported_requires_supporting_evidence_ids():
    with pytest.raises(ValidationError):
        Hypothesis(
            hypothesis_id="H001",
            description="Unsupported claim",
            root_cause_code="REDIS_PRE_DEDUCT_LEAK",
            verification_status="SUPPORTED",
            supporting_evidence_ids=[],
        )

    valid = Hypothesis(
        hypothesis_id="H001",
        description="Confirmed by deterministic check",
        root_cause_code="REDIS_PRE_DEDUCT_LEAK",
        verification_status="SUPPORTED",
        supporting_evidence_ids=["E001"],
    )
    assert valid.verification_status == "SUPPORTED"

    unverified = Hypothesis(
        hypothesis_id="H002",
        description="Unverified guess",
        verification_status="UNVERIFIED",
        supporting_evidence_ids=[],
    )
    assert unverified.verification_status == "UNVERIFIED"


def test_evidence_service_deduplicates_and_tags_phase_and_reliability():
    existing: list[Evidence] = []

    ev1, is_new1 = EvidenceService.create_from_tool_output(
        diagnosis_id="diag-1",
        trace_id="tr-diag",
        tool_name="verify_invariants",
        template_no="T202601",
        content={
            "verification_id": "ver_1",
            "overall_status": "FAIL",
            "verified_at": "2026-12-23T06:30:00Z",
        },
        existing_evidence=existing,
        phase="DIAGNOSIS",
    )
    assert is_new1 is True
    assert ev1 is not None
    assert ev1.evidence_id == "E001"
    assert ev1.reliability == "DETERMINISTIC"
    assert ev1.phase == "DIAGNOSIS"
    assert "template:T202601" in ev1.related_entities
    existing.append(ev1)

    # Duplicate in same phase is dropped
    dup, is_new_dup = EvidenceService.create_from_tool_output(
        diagnosis_id="diag-1",
        trace_id="tr-diag",
        tool_name="verify_invariants",
        template_no="T202601",
        content={
            "verification_id": "ver_1",
            "overall_status": "FAIL",
            "verified_at": "2026-12-23T06:30:00Z",
        },
        existing_evidence=existing,
        phase="DIAGNOSIS",
    )
    assert is_new_dup is False
    assert dup is None

    # Logs are strictly UNTRUSTED_TEXT
    ev_log, is_new_log = EvidenceService.create_from_tool_output(
        diagnosis_id="diag-1",
        trace_id="tr-diag",
        tool_name="search_logs",
        content={"logs": [{"message": "error clue"}], "to": "2026-12-23T06:30:00Z"},
        existing_evidence=existing,
        phase="DIAGNOSIS",
    )
    assert is_new_log is True
    assert ev_log is not None
    assert ev_log.evidence_id == "E002"
    assert ev_log.reliability == "UNTRUSTED_TEXT"
    existing.append(ev_log)

    # Reverification phase starts at E101 and isolates dedupe from DIAGNOSIS
    ev_rev, is_new_rev = EvidenceService.create_from_tool_output(
        diagnosis_id="diag-1",
        trace_id="tr-rev-1",
        tool_name="reverify_invariants",
        template_no="T202601",
        content={"verification_id": "ver_2", "overall_status": "PASS", "verified_at": "2026-12-23T07:00:00Z"},
        existing_evidence=existing,
        phase="REVERIFICATION",
    )
    assert is_new_rev is True
    assert ev_rev is not None
    assert ev_rev.evidence_id == "E101"
    assert ev_rev.phase == "REVERIFICATION"
    assert ev_rev.reliability == "DETERMINISTIC"
