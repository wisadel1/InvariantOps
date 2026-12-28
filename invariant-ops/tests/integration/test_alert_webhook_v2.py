import sqlite3

from fastapi.testclient import TestClient
import httpx
import pytest

from app import main as app_main
from app.clients.campus_coupon import CampusCouponClient
from app.config import settings
from app.schemas.alert import AlertWebhookRequest
from app.services.alert_incident_service import AlertIncidentService
from app.services.incident_store import SQLiteIncidentStore
from tests.agent.test_hitl_two_stage import FakeJavaControlPlane
from tests.test_alert_webhook import _make_verify_payload


def test_alert_cooldown_persists_across_service_restart(tmp_path):
    db_file = str(tmp_path / "invariant_ops.db")

    class StubVerifyService:
        def __init__(self) -> None:
            self.calls = 0

        async def verify_template(self, template_no: str):
            self.calls += 1
            from app.clients.campus_coupon.schemas import InvariantVerificationDTO
            from app.services.java_verification_adapter import dto_to_verification_report

            return dto_to_verification_report(
                InvariantVerificationDTO.model_validate(_make_verify_payload(template_no))
            )

    import asyncio

    alert = AlertWebhookRequest(
        source="ORDER_SERVICE",
        anomaly_type="ORDER_REDEEM_FAILED",
        template_no="T202601",
        severity="HIGH",
        message="订单核销失败",
    )

    store1 = SQLiteIncidentStore(db_file)
    verify1 = StubVerifyService()
    svc1 = AlertIncidentService(verify1, cooldown_seconds=120.0, store=store1)
    first = asyncio.run(svc1.handle_alert(alert, trace_id="tr-restart-01"))
    store1.close()
    assert first.deduplicated is False
    assert verify1.calls == 1

    # Simulate full process restart: brand new SQLiteIncidentStore & AlertIncidentService!
    store2 = SQLiteIncidentStore(db_file)
    verify2 = StubVerifyService()
    svc2 = AlertIncidentService(verify2, cooldown_seconds=120.0, store=store2)
    second = asyncio.run(svc2.handle_alert(alert, trace_id="tr-restart-02"))
    store2.close()
    assert second.deduplicated is True
    assert second.incident_id == first.incident_id
    assert verify2.calls == 0


def test_legacy_incidents_sqlite_schema_migrates_cleanly(tmp_path):
    db_file = str(tmp_path / "legacy_incidents.db")
    conn = sqlite3.connect(db_file)
    conn.execute(
        """
        CREATE TABLE incidents (
            incident_id TEXT PRIMARY KEY,
            template_no TEXT NOT NULL,
            anomaly_type TEXT NOT NULL,
            source TEXT NOT NULL,
            severity TEXT NOT NULL,
            status TEXT NOT NULL,
            trace_id TEXT,
            alert_json TEXT NOT NULL,
            verification_json TEXT,
            error_message TEXT,
            created_at TEXT NOT NULL
        )
        """
    )
    conn.commit()
    conn.close()

    store = SQLiteIncidentStore(db_file)
    try:
        cols = {
            row["name"]
            for row in store._conn.execute("PRAGMA table_info(incidents)").fetchall()
        }
        assert "diagnosis_id" in cols
        assert "proposal_id" in cols
        tables = {
            row["name"]
            for row in store._conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table'"
            ).fetchall()
        }
        assert {"incidents", "alert_cooldowns", "investigation_runs"}.issubset(tables)
    finally:
        store.close()


def test_alert_webhook_triggers_workflow_and_links_diagnosis_and_proposal(monkeypatch, tmp_path):
    fake = FakeJavaControlPlane()
    monkeypatch.setattr(settings, "incident_db_path", str(tmp_path / "invariant_ops.db"))
    monkeypatch.setattr(settings, "checkpoint_db_path", str(tmp_path / "checkpoints.db"))
    monkeypatch.setattr(settings, "gemini_api_key", None)
    monkeypatch.setattr(settings, "java_agent_api_key", "java-agent-key")
    monkeypatch.setattr(settings, "alert_webhook_token", "java-agent-key")
    monkeypatch.setattr(settings, "invariantops_api_key", "external-ops-key")
    monkeypatch.setattr(settings, "alert_cooldown_seconds", 60.0)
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

    alert_payload = {
        "source": "RECONCILE_TASK",
        "anomaly_type": "STOCK_DRIFT",
        "template_no": "T202601",
        "severity": "HIGH",
        "message": "库存漂移触发排查",
    }
    with TestClient(app_main.app) as client:
        resp = client.post(
            "/alerts/webhook",
            json=alert_payload,
            headers={"X-Agent-Api-Key": "java-agent-key", "X-Trace-Id": "tr-wh-v2-01"},
        )
        assert resp.status_code == 200
        inc = resp.json()
        assert inc["status"] == "VERIFIED"
        assert inc["trace_id"] == "tr-wh-v2-01"
        assert inc["diagnosis_id"] is not None
        assert inc["proposal_id"] == "prop_001"

        # Linked investigation is paused awaiting human approval
        inv = client.get(
            f"/investigations/{inc['diagnosis_id']}",
            headers={"X-Api-Key": "external-ops-key"},
        )
        assert inv.status_code == 200
        assert inv.json()["status"] == "WAITING_FOR_HUMAN_REVIEW"
        assert inv.json()["traceId"] == "tr-wh-v2-01"
        assert inv.json()["proposalId"] == "prop_001"

    # Simulate app restart -> duplicate webhook still deduplicated via SQLite alert_cooldowns!
    with TestClient(app_main.app) as client2:
        dup = client2.post(
            "/alerts/webhook",
            json=alert_payload,
            headers={"X-Agent-Api-Key": "java-agent-key", "X-Trace-Id": "tr-wh-v2-02"},
        )
        assert dup.status_code == 200
        assert dup.json()["deduplicated"] is True
        assert dup.json()["incident_id"] == inc["incident_id"]
        assert dup.json()["diagnosis_id"] == inc["diagnosis_id"]
        assert fake.verify_call_count == 1


def test_alert_webhook_rejects_invalid_trace_id_and_shared_external_key(monkeypatch, tmp_path):
    fake = FakeJavaControlPlane()
    monkeypatch.setattr(settings, "incident_db_path", str(tmp_path / "invariant_ops.db"))
    monkeypatch.setattr(settings, "checkpoint_db_path", str(tmp_path / "checkpoints.db"))
    monkeypatch.setattr(settings, "gemini_api_key", None)
    monkeypatch.setattr(settings, "java_agent_api_key", "java-agent-key")
    monkeypatch.setattr(settings, "alert_webhook_token", "webhook-key")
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

    alert_payload = {
        "source": "RECONCILE_TASK",
        "anomaly_type": "STOCK_DRIFT",
        "template_no": "T202601",
        "severity": "HIGH",
        "message": "库存漂移触发排查",
    }
    with TestClient(app_main.app) as client:
        # M6-REV-001: invalid X-Trace-Id rejected with 400 before starting workflow.
        bad = client.post(
            "/alerts/webhook",
            json=alert_payload,
            headers={"X-Agent-Api-Key": "webhook-key", "X-Trace-Id": "bad trace!@#"},
        )
        assert bad.status_code == 400
        assert fake.verify_call_count == 0

        # M6-REV-001: alert_webhook_token == invariantops_api_key -> fail-closed 401.
        monkeypatch.setattr(settings, "alert_webhook_token", "external-ops-key")
        same_key = client.post(
            "/alerts/webhook",
            json=alert_payload,
            headers={"X-Agent-Api-Key": "external-ops-key", "X-Trace-Id": "tr-valid-01"},
        )
        assert same_key.status_code == 401
        assert fake.verify_call_count == 0
