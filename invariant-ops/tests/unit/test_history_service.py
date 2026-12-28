from datetime import datetime, timedelta, timezone

from fastapi.testclient import TestClient
import httpx
import pytest

from app import main as app_main
from app.clients.campus_coupon import CampusCouponClient
from app.config import settings
from app.schemas.history import HistoricalCase
from app.schemas.report import DiagnosisReport, DiagnosisReportMetadata
from app.services.history_service import HistoryService
from tests.agent.test_hitl_two_stage import FakeJavaControlPlane


def _make_report(
    diagnosis_id: str,
    *,
    final_status: str,
    overall_status: str | None,
    confirmed_root_causes: list[str],
    invariant_id: str = "STOCK_CONSISTENCY",
    action_type: str | None = None,
    reverification_verdict: str | None = None,
) -> DiagnosisReport:
    now = datetime.now(timezone.utc)
    det = (
        {
            "overall_status": overall_status,
            "violated_invariants": [invariant_id] if overall_status == "FAIL" else [],
            "root_cause_codes": confirmed_root_causes,
        }
        if overall_status is not None
        else None
    )
    return DiagnosisReport(
        metadata=DiagnosisReportMetadata(
            diagnosis_id=diagnosis_id,
            template_no="T202601",
            original_trace_id=f"tr-{diagnosis_id}",
            final_status=final_status,  # type: ignore[arg-type]
            created_at=now,
            finished_at=now,
        ),
        deterministic_verification=det,
        reverification={"verdict": reverification_verdict} if reverification_verdict else None,
        confirmed_root_causes=confirmed_root_causes if overall_status == "FAIL" else [],
        repair_proposal={"invariant_id": invariant_id, "action_type": action_type} if action_type else None,
    )


def test_history_service_never_confirms_inconclusive_or_empty_root_cause(tmp_path):
    db_file = str(tmp_path / "invariant_ops.db")
    svc = HistoryService(db_file)
    try:
        # Direct call trying to force root_cause_confirmed=True on INCONCLUSIVE must be downgraded to False.
        inc = svc.record_case(
            diagnosis_id="diag_inc_1",
            template_no="T202601",
            invariant_id="STOCK_CONSISTENCY",
            symptom="Redis 采样超时",
            root_cause_codes=["SAMPLING_INCONCLUSIVE", "UNVERIFIED_GUESS"],
            root_cause_confirmed=True,
            deterministic_overall_status="INCONCLUSIVE",
        )
        assert inc.root_cause_confirmed is False
        assert "SAMPLING_INCONCLUSIVE" not in inc.root_cause_codes

        # Empty root_cause_codes with root_cause_confirmed=True must raise ValueError.
        with pytest.raises(ValueError):
            HistoricalCase(
                case_id="case_bad",
                diagnosis_id="diag_bad",
                template_no="T202601",
                invariant_id="STOCK_CONSISTENCY",
                symptom="bad case",
                root_cause_codes=[],
                root_cause_confirmed=True,
                created_at=datetime.now(timezone.utc),
            )

        # Report-based INCONCLUSIVE record also stays unconfirmed.
        inc_report = _make_report(
            "diag_inc_rep",
            final_status="INCONCLUSIVE",
            overall_status="INCONCLUSIVE",
            confirmed_root_causes=[],
        )
        stored_inc = svc.record_from_report(inc_report, symptom="无法判定库存一致性")
        assert stored_inc is not None
        assert stored_inc.root_cause_confirmed is False

        # Rejected FAIL report without approval or reverification stays unconfirmed (M9-REV-002 / REQ-901).
        rejected_report = _make_report(
            "diag_rej_1",
            final_status="REJECTED",
            overall_status="FAIL",
            confirmed_root_causes=["REDIS_PRE_DEDUCT_LEAK"],
            action_type="ALIGN_REDIS_STOCK",
        )
        stored_rej = svc.record_from_report(rejected_report, symptom="提案被拒绝未闭环")
        assert stored_rej is not None
        assert stored_rej.root_cause_confirmed is False

        # Confirmed FAIL case (reverification completed) is marked confirmed=True.
        fail_report = _make_report(
            "diag_fail_1",
            final_status="VERIFIED_RECOVERED",
            overall_status="FAIL",
            confirmed_root_causes=["REDIS_PRE_DEDUCT_LEAK"],
            action_type="ALIGN_REDIS_STOCK",
            reverification_verdict="VERIFIED_RECOVERED",
        )
        stored_fail = svc.record_from_report(fail_report, symptom="Redis 预扣泄漏导致库存偏低")
        assert stored_fail is not None
        assert stored_fail.root_cause_confirmed is True
        assert stored_fail.reverification_verdict == "VERIFIED_RECOVERED"
    finally:
        svc.close()


def test_history_service_search_ranking_and_persistence_across_reopen(tmp_path):
    db_file = str(tmp_path / "invariant_ops.db")
    base_time = datetime(2026, 12, 23, 6, 0, 0, tzinfo=timezone.utc)
    svc1 = HistoryService(db_file)
    try:
        svc1.record_case(
            diagnosis_id="d1",
            template_no="T202601",
            invariant_id="STOCK_CONSISTENCY",
            symptom="Redis 预扣泄漏",
            root_cause_codes=["REDIS_PRE_DEDUCT_LEAK"],
            root_cause_confirmed=True,
            action_type="ALIGN_REDIS_STOCK",
            created_at=base_time,
        )
        svc1.record_case(
            diagnosis_id="d2",
            template_no="T202602",
            invariant_id="STOCK_CONSISTENCY",
            symptom="Redis 缓存波动待观察",
            root_cause_codes=["REDIS_PRE_DEDUCT_LEAK"],
            root_cause_confirmed=False,
            created_at=base_time + timedelta(minutes=10),
        )
        svc1.record_case(
            diagnosis_id="d3",
            template_no="T202603",
            invariant_id="ORDER_COUPON_BINDING",
            symptom="订单已支付但优惠券未核销",
            root_cause_codes=["PAID_ORDER_COUPON_NOT_REDEEMED"],
            root_cause_confirmed=True,
            action_type="INVESTIGATE_ORDER_COUPON",
            created_at=base_time + timedelta(minutes=20),
        )
    finally:
        svc1.close()

    # Reopen from disk to prove persistence and test ranking.
    svc2 = HistoryService(db_file)
    try:
        total, hits = svc2.search_cases(
            invariant_id="STOCK_CONSISTENCY",
            root_cause_code="REDIS_PRE_DEDUCT_LEAK",
            keyword="预扣",
        )
        assert total == 1
        assert hits[0].diagnosis_id == "d1"
        assert hits[0].root_cause_confirmed is True

        # Order by confirmed desc when scores tie on invariant+root_cause.
        total_all_rc, rc_hits = svc2.search_cases(
            invariant_id="STOCK_CONSISTENCY",
            root_cause_code="REDIS_PRE_DEDUCT_LEAK",
        )
        assert total_all_rc == 2
        assert rc_hits[0].diagnosis_id == "d1"  # confirmed beats newer unconfirmed

        # Pure substring keyword search across order anomaly.
        total_kw, kw_hits = svc2.search_cases(keyword="未核销")
        assert total_kw == 1
        assert kw_hits[0].invariant_id == "ORDER_COUPON_BINDING"
    finally:
        svc2.close()


def test_cases_api_auth_isolation_and_query(monkeypatch, tmp_path):
    fake = FakeJavaControlPlane(reverify_status="PASS")
    monkeypatch.setattr(settings, "incident_db_path", str(tmp_path / "invariant_ops.db"))
    monkeypatch.setattr(settings, "checkpoint_db_path", str(tmp_path / "checkpoints.db"))
    monkeypatch.setattr(settings, "gemini_api_key", None)
    monkeypatch.setattr(settings, "java_agent_api_key", "java-agent-key")
    monkeypatch.setattr(settings, "alert_webhook_token", "java-agent-key")
    monkeypatch.setattr(settings, "invariantops_api_key", "external-ops-key")
    monkeypatch.setattr(
        app_main,
        "_build_campus_coupon_client",
        lambda: CampusCouponClient(
            "http://java.test:8080",
            "java-agent-key",
            transport=httpx.MockTransport(fake.handler),
            retry_delays=(0.0,),
        ),
    )

    with TestClient(app_main.app) as client:
        assert client.get("/cases").status_code == 401
        assert client.get("/cases", headers={"X-Api-Key": "java-agent-key"}).status_code == 401

        # Seed one confirmed historical case directly via app.state.history_service.
        app_main.app.state.history_service.record_case(
            diagnosis_id="diag_api_case_1",
            template_no="T202699",
            invariant_id="ISSUANCE_CONSISTENCY",
            symptom="数据库 issued_quantity 计数漂移",
            root_cause_codes=["DB_ISSUED_COUNTER_DRIFT"],
            root_cause_confirmed=True,
            action_type="FIX_DB_ISSUED_COUNTER",
        )
        resp = client.get(
            "/cases?invariantId=ISSUANCE_CONSISTENCY&rootCauseCode=DB_ISSUED_COUNTER_DRIFT&keyword=漂移&limit=10",
            headers={"X-Api-Key": "external-ops-key"},
        )
        assert resp.status_code == 200
        body = resp.json()
        assert body["total"] == 1
        assert body["items"][0]["diagnosisId"] == "diag_api_case_1"
        assert body["items"][0]["rootCauseConfirmed"] is True
        assert body["items"][0]["actionType"] == "FIX_DB_ISSUED_COUNTER"

        # M9-REV-004: verify full /investigations E2E flow auto-persists into GET /cases.
        created = client.post(
            "/investigations",
            json={"userRequest": "排查 T202601 预扣泄漏", "templateNo": "T202601"},
            headers={"X-Api-Key": "external-ops-key", "X-Trace-Id": "tr-case-e2e-1"},
        )
        assert created.status_code == 200
        diag_id = created.json()["diagnosisId"]
        prop_id = created.json()["proposalId"]
        fake.set_decision(prop_id, "APPROVED_AWAITING_EXECUTION", decision="APPROVE")
        assert (
            client.post(
                f"/investigations/{diag_id}/resume",
                json={},
                headers={"X-Api-Key": "external-ops-key"},
            ).status_code
            == 200
        )
        fake.set_execution(prop_id, "EXECUTION_REPORTED_SUCCESS", "SUCCESS")
        done = client.post(
            f"/investigations/{diag_id}/resume",
            json={},
            headers={"X-Api-Key": "external-ops-key"},
        )
        assert done.status_code == 200
        assert done.json()["finalStatus"] == "VERIFIED_RECOVERED"

        e2e_cases = client.get(
            "/cases?invariantId=STOCK_CONSISTENCY&rootCauseCode=REDIS_PRE_DEDUCT_LEAK&keyword=预扣泄漏",
            headers={"X-Api-Key": "external-ops-key"},
        )
        assert e2e_cases.status_code == 200
        e2e_body = e2e_cases.json()
        assert e2e_body["total"] == 1
        assert e2e_body["items"][0]["diagnosisId"] == diag_id
        assert e2e_body["items"][0]["rootCauseConfirmed"] is True
        assert e2e_body["items"][0]["reverificationVerdict"] == "VERIFIED_RECOVERED"
