import json

import pytest

from app.agent.nodes.report import make_generate_report_node
from app.schemas.evidence import Evidence
from app.services.evidence_service import EvidenceService
from app.services.incident_store import SQLiteIncidentStore
from app.services.report_service import ReportService


def _ev(eid: str = "E001", phase: str = "DIAGNOSIS", reliability: str = "DETERMINISTIC") -> dict:
    return {
        "evidence_id": eid,
        "diagnosis_id": "diag_rep_01",
        "trace_id": "tr-orig" if phase == "DIAGNOSIS" else "tr-orig-rv-1",
        "phase": phase,
        "source": "java:/api/agent/invariants/verify/T202601",
        "evidence_type": "INVARIANT_RESULT" if phase == "DIAGNOSIS" else "REVERIFICATION_RESULT",
        "collected_at": "2026-12-23T06:30:00Z",
        "content": {"overall_status": "PASS"},
        "reliability": reliability,
        "related_entities": ["template:T202601"],
        "dedupe_key": f"{phase}:k:{eid}",
    }


def test_report_service_healthy_and_excludes_inconclusive_root_causes():
    svc = ReportService()

    healthy = svc.build_report(
        {
            "diagnosis_id": "diag_ok",
            "trace_id": "tr-ok",
            "template_no": "T202601",
            "final_status": "HEALTHY",
            "evidence": [_ev()],
            "diagnosis_result": {"overall_status": "PASS", "root_cause_codes": []},
            "hypotheses": [],
            "execution_trace": [],
        }
    )
    assert healthy.metadata.final_status == "HEALTHY"
    assert healthy.confirmed_root_causes == []
    assert healthy.execution_record is None

    # M5-REV-004: INCONCLUSIVE / SAMPLING_INCONCLUSIVE must NOT appear in confirmed_root_causes!
    inconc = svc.build_report(
        {
            "diagnosis_id": "diag_inc",
            "trace_id": "tr-inc",
            "template_no": "T202601",
            "final_status": "INCONCLUSIVE",
            "budget_exhausted": True,
            "error_message": "工具调用预算耗尽",
            "evidence": [_ev()],
            "diagnosis_result": {
                "overall_status": "INCONCLUSIVE",
                "root_cause_codes": ["SAMPLING_INCONCLUSIVE", "FAKE_LLM_GUESS"],
            },
            "hypotheses": [
                {
                    "hypothesis_id": "H001",
                    "description": "unverified guess",
                    "root_cause_code": "REDIS_PRE_DEDUCT_LEAK",
                    "supporting_evidence_ids": [],
                    "verification_status": "UNVERIFIED",
                }
            ],
            "execution_trace": [],
        }
    )
    assert inconc.metadata.final_status == "INCONCLUSIVE"
    assert inconc.confirmed_root_causes == []
    assert any("预算" in q for q in inconc.unresolved_questions)
    assert any("INCONCLUSIVE" in q for q in inconc.unresolved_questions)


def test_report_service_rejected_and_claimed_success_reverify_fail_and_redaction():
    secret = "TOP_SECRET_API_KEY_999"
    svc = ReportService(redact_secrets=(secret,))

    rejected = svc.build_report(
        {
            "diagnosis_id": "diag_rej",
            "trace_id": "tr-rej",
            "template_no": "T202601",
            "final_status": "REJECTED",
            "proposal_id": "prop_rej",
            "proposal_hash": "sha256:rej",
            "proposal_status": "REJECTED",
            "evidence": [_ev()],
            "diagnosis_result": {
                "overall_status": "FAIL",
                "root_cause_codes": ["DB_ISSUED_COUNTER_DRIFT", "SAMPLING_INCONCLUSIVE"],
            },
            "approval_record": {"decision": "REJECT", "approver": "alice"},
            "execution_trace": [
                {"tool_name": "verify_invariants", "api_key": secret, "note": f"leaked {secret}"}
            ],
        }
    )
    assert rejected.metadata.final_status == "REJECTED"
    assert rejected.confirmed_root_causes == ["DB_ISSUED_COUNTER_DRIFT"]
    assert rejected.approval_record["decision"] == "REJECT"
    assert rejected.execution_record is None
    raw_json = json.dumps(rejected.model_dump(mode="json"), ensure_ascii=False)
    assert secret not in raw_json
    assert rejected.execution_trace[0]["api_key"] == "***"

    still_failing = svc.build_report(
        {
            "diagnosis_id": "diag_sf",
            "trace_id": "tr-sf",
            "reverify_trace_id": "tr-sf-rv-1",
            "template_no": "T202601",
            "final_status": "VERIFIED_STILL_FAILING",
            "proposal_id": "prop_sf",
            "proposal_hash": "sha256:sf",
            "evidence": [_ev("E001", "DIAGNOSIS"), _ev("E002", "DIAGNOSIS", "UNTRUSTED_TEXT")],
            "reverify_evidence": [_ev("E101", "REVERIFICATION")],
            "diagnosis_result": {
                "overall_status": "FAIL",
                "root_cause_codes": ["REDIS_PRE_DEDUCT_LEAK"],
            },
            "execution_record": {"reported_status": "SUCCESS", "executor": "bob"},
            "reverification_result": {"verdict": "VERIFIED_STILL_FAILING"},
            "execution_trace": [],
        }
    )
    assert still_failing.metadata.reverify_trace_id == "tr-sf-rv-1"
    assert still_failing.execution_record is not None
    assert still_failing.execution_record.source_nature == "OPERATOR_CLAIM"
    assert [e.phase for e in still_failing.evidence] == ["DIAGNOSIS", "DIAGNOSIS", "REVERIFICATION"]
    assert any("独立复验仍失败" in q for q in still_failing.unresolved_questions)


@pytest.mark.asyncio
async def test_generate_report_node_persists_investigation_runs(tmp_path):
    store = SQLiteIncidentStore(str(tmp_path / "invariant_ops.db"))
    try:
        node = make_generate_report_node(incident_store=store)
        out = await node(
            {
                "diagnosis_id": "diag_run_01",
                "trace_id": "tr-run-01",
                "template_no": "T202601",
                "proposal_id": "prop_01",
                "final_status": "VERIFIED_RECOVERED",
                "evidence": [_ev()],
                "diagnosis_result": {"overall_status": "FAIL", "root_cause_codes": ["REDIS_PRE_DEDUCT_LEAK"]},
                "execution_trace": [],
            }
        )
        assert out["final_status"] == "VERIFIED_RECOVERED"
        saved = store.get_investigation_run("diag_run_01")
        assert saved is not None
        assert saved["status"] == "COMPLETED"
        assert saved["final_status"] == "VERIFIED_RECOVERED"
        assert saved["proposal_id"] == "prop_01"
        assert saved["report"]["metadata"]["diagnosis_id"] == "diag_run_01"
    finally:
        store.close()


def test_evidence_service_extracts_duplicate_bound_coupons_entities():
    ev, is_new = EvidenceService.create_from_tool_output(
        diagnosis_id="diag_dup",
        trace_id="tr-dup",
        tool_name="audit_orders",
        template_no="T202601",
        content={
            "template_no": "T202601",
            "duplicate_bound_coupons": {
                "count": 1,
                "has_more": False,
                "items": [
                    {
                        "coupon_no": "C900",
                        "order_count": 2,
                        "sample_order_nos": ["O901", "O902"],
                    }
                ],
            },
        },
        existing_evidence=[],
    )
    assert is_new is True
    assert isinstance(ev, Evidence)
    assert "coupon:C900" in ev.related_entities
    assert "order:O901" in ev.related_entities
    assert "order:O902" in ev.related_entities
