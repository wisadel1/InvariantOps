from fastapi.testclient import TestClient
import httpx

from app import main as app_main
from app.clients.campus_coupon import CampusCouponClient
from app.config import settings
from tests.agent.test_hitl_two_stage import FakeJavaControlPlane


def _configure_app(monkeypatch, tmp_path, fake: FakeJavaControlPlane):
    monkeypatch.setattr(settings, "incident_db_path", str(tmp_path / "invariant_ops.db"))
    monkeypatch.setattr(settings, "checkpoint_db_path", str(tmp_path / "checkpoints.db"))
    monkeypatch.setattr(settings, "gemini_api_key", None)
    monkeypatch.setattr(settings, "java_agent_api_key", "java-agent-key-only")
    monkeypatch.setattr(settings, "alert_webhook_token", "java-agent-key-only")
    monkeypatch.setattr(settings, "invariantops_api_key", "external-api-key-distinct")
    monkeypatch.setattr(
        app_main,
        "_build_campus_coupon_client",
        lambda: CampusCouponClient(
            "http://java.test:8080",
            "java-agent-key-only",
            transport=httpx.MockTransport(fake.handler),
            retry_delays=(0.0,),
        ),
    )


def test_investigations_auth_isolation_and_trace_id_validation(monkeypatch, tmp_path):
    fake = FakeJavaControlPlane()
    _configure_app(monkeypatch, tmp_path, fake)

    with TestClient(app_main.app) as client:
        # Missing X-Api-Key -> 401
        assert client.post("/investigations", json={"userRequest": "check", "templateNo": "T202601"}).status_code == 401
        # Using Java Agent key as X-Api-Key -> 401
        assert (
            client.post(
                "/investigations",
                json={"userRequest": "check", "templateNo": "T202601"},
                headers={"X-Api-Key": "java-agent-key-only"},
            ).status_code
            == 401
        )
        # Same key config (misconfigured server) -> fail-closed 401
        monkeypatch.setattr(settings, "invariantops_api_key", "java-agent-key-only")
        assert (
            client.get(
                "/investigations/diag_none",
                headers={"X-Api-Key": "java-agent-key-only"},
            ).status_code
            == 401
        )
        # Empty INVARIANTOPS_API_KEY -> fail-closed 401
        monkeypatch.setattr(settings, "invariantops_api_key", "")
        assert client.get("/investigations/diag_none").status_code == 401

        # Restore valid key and verify invalid X-Trace-Id -> 400 (M5-REV-005)
        monkeypatch.setattr(settings, "invariantops_api_key", "external-api-key-distinct")
        bad_trace = client.post(
            "/investigations",
            json={"userRequest": "check", "templateNo": "T202601"},
            headers={"X-Api-Key": "external-api-key-distinct", "X-Trace-Id": "bad trace!@#"},
        )
        assert bad_trace.status_code == 400
        assert client.get(
            "/investigations/diag_missing",
            headers={"X-Api-Key": "external-api-key-distinct"},
        ).status_code == 404


def test_investigations_full_e2e_lifecycle_and_idempotency(monkeypatch, tmp_path):
    fake = FakeJavaControlPlane(reverify_status="PASS")
    _configure_app(monkeypatch, tmp_path, fake)
    headers = {"X-Api-Key": "external-api-key-distinct", "X-Trace-Id": "tr-e2e-inv-01"}

    with TestClient(app_main.app) as client:
        # 1. Initiate -> pauses at stage 1 approval
        created = client.post(
            "/investigations",
            json={"userRequest": "排查 T202601 库存异常", "templateNo": "T202601"},
            headers=headers,
        )
        assert created.status_code == 200
        body = created.json()
        diag_id = body["diagnosisId"]
        prop_id = body["proposalId"]
        assert body["status"] == "WAITING_FOR_HUMAN_REVIEW"
        assert body["traceId"] == "tr-e2e-inv-01"
        assert prop_id == "prop_001"

        # Report not ready yet -> 409
        assert client.get(f"/investigations/{diag_id}/report", headers=headers).status_code == 409

        # 2. Resume before Java approval -> 409
        early1 = client.post(f"/investigations/{diag_id}/resume", json={}, headers=headers)
        assert early1.status_code == 409

        # 3. Java approves -> resume pauses at stage 2 execution
        fake.set_decision(prop_id, "APPROVED_AWAITING_EXECUTION", decision="APPROVE")
        after_approve = client.post(f"/investigations/{diag_id}/resume", json={}, headers=headers)
        assert after_approve.status_code == 200
        assert after_approve.json()["status"] == "WAITING_FOR_HUMAN_EXECUTION"

        # 4. Resume before Java execution report -> 409
        early2 = client.post(f"/investigations/{diag_id}/resume", json={}, headers=headers)
        assert early2.status_code == 409

        # 5. Java execution reported SUCCESS -> resume runs independent reverify -> COMPLETED
        fake.set_execution(prop_id, "EXECUTION_REPORTED_SUCCESS", "SUCCESS")
        done = client.post(f"/investigations/{diag_id}/resume", json={}, headers=headers)
        assert done.status_code == 200
        done_body = done.json()
        assert done_body["status"] == "COMPLETED"
        assert done_body["finalStatus"] == "VERIFIED_RECOVERED"
        assert done_body["reverifyTraceId"] != "tr-e2e-inv-01"

        # 6. Repeated resume on terminal state is idempotent (200) and does NOT re-run verify
        verify_count_before = fake.verify_call_count
        repeat = client.post(f"/investigations/{diag_id}/resume", json={}, headers=headers)
        assert repeat.status_code == 200
        assert repeat.json()["finalStatus"] == "VERIFIED_RECOVERED"
        assert fake.verify_call_count == verify_count_before

        # 7. Fetch GET /investigations/{id}/report
        report_resp = client.get(f"/investigations/{diag_id}/report", headers=headers)
        assert report_resp.status_code == 200
        report = report_resp.json()
        assert report["metadata"]["diagnosis_id"] == diag_id
        assert report["metadata"]["final_status"] == "VERIFIED_RECOVERED"
        assert report["confirmed_root_causes"] == ["REDIS_PRE_DEDUCT_LEAK"]
        assert report["execution_record"]["source_nature"] == "OPERATOR_CLAIM"
        assert len(report["execution_trace"]) >= 2
