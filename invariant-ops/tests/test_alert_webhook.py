import json
import tempfile

from fastapi.testclient import TestClient
import httpx
import pytest

from app import main as app_main
from app.agent.client.java_api_client import JavaApiClient
from app.clients.campus_coupon import CampusCouponClient
from app.config import settings


def _sample_alert(template_no: str = "T202601", anomaly_type: str = "STOCK_DRIFT") -> dict:
    return {
        "source": "RECONCILE_TASK",
        "anomaly_type": anomaly_type,
        "template_no": template_no,
        "severity": "HIGH",
        "message": f"模板[{template_no}] Redis与DB库存差异",
        "metadata": {"redisStock": 65, "dbRemaining": 70, "diff": -5},
    }


def _make_verify_payload(template_no: str = "T202601", *, fail_drift: bool = False) -> dict:
    if fail_drift:
        return {
            "verificationId": "ver_drift",
            "templateNo": template_no,
            "traceId": "tr-alert",
            "overallStatus": "FAIL",
            "violatedInvariants": ["STOCK_CONSISTENCY"],
            "rootCauseCodes": ["REDIS_PRE_DEDUCT_LEAK"],
            "stability": {
                "status": "PERSISTENT_MISMATCH",
                "requestedSamples": 3,
                "sampleCount": 3,
                "mismatchCount": 3,
                "missingKeyCount": 0,
                "invalidCount": 0,
                "negativeCount": 0,
                "errorCount": 0,
            },
            "samplesDetail": [],
            "issuanceSummary": {
                "templateTotalQuantity": 100,
                "templateIssuedQuantity": 30,
                "actualIssuedCount": 30,
                "actualRemaining": 70,
                "issuanceDiff": 0,
                "isOversold": False,
            },
            "orderSummary": {
                "status": "CONSISTENT",
                "zombieLockedCount": 0,
                "unlockedActiveCount": 0,
                "paidNotRedeemedCount": 0,
                "redeemedWithoutPaidOrderCount": 0,
                "duplicateBoundCount": 0,
                "userMismatchCount": 0,
                "expiredCreatedCount": 0,
            },
            "checks": [
                {
                    "invariantId": "STOCK_CONSISTENCY",
                    "name": "缓存与数据库库存一致性",
                    "status": "FAIL",
                    "severity": "CRITICAL",
                    "rootCauseCodes": ["REDIS_PRE_DEDUCT_LEAK"],
                    "summary": "Redis 持续偏低",
                    "expected": 70,
                    "actual": 65,
                    "difference": -5,
                    "evidence": {},
                }
            ],
            "suggestedActions": [],
            "verifiedAt": "2026-12-23T06:30:00Z",
        }
    return {
        "verificationId": "ver_ok",
        "templateNo": template_no,
        "traceId": "tr-alert",
        "overallStatus": "PASS",
        "violatedInvariants": [],
        "rootCauseCodes": [],
        "stability": {
            "status": "CONSISTENT",
            "requestedSamples": 3,
            "sampleCount": 3,
            "mismatchCount": 0,
            "missingKeyCount": 0,
            "invalidCount": 0,
            "negativeCount": 0,
            "errorCount": 0,
        },
        "samplesDetail": [],
        "issuanceSummary": {
            "templateTotalQuantity": 100,
            "templateIssuedQuantity": 30,
            "actualIssuedCount": 30,
            "actualRemaining": 70,
            "issuanceDiff": 0,
            "isOversold": False,
        },
        "orderSummary": {
            "status": "CONSISTENT",
            "zombieLockedCount": 0,
            "unlockedActiveCount": 0,
            "paidNotRedeemedCount": 0,
            "redeemedWithoutPaidOrderCount": 0,
            "duplicateBoundCount": 0,
            "userMismatchCount": 0,
            "expiredCreatedCount": 0,
        },
        "checks": [],
        "suggestedActions": [],
        "verifiedAt": "2026-12-23T06:30:00Z",
    }


def _patch_app_dependencies(monkeypatch, handler=None):
    tmp_db = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
    tmp_db.close()
    tmp_ckpt = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
    tmp_ckpt.close()
    monkeypatch.setattr(settings, "incident_db_path", tmp_db.name)
    monkeypatch.setattr(settings, "checkpoint_db_path", tmp_ckpt.name)
    monkeypatch.setattr(settings, "gemini_api_key", None)
    monkeypatch.setattr(settings, "java_agent_api_key", "shared-secret-key")
    monkeypatch.setattr(settings, "invariantops_api_key", "external-ops-key")

    def default_handler(request: httpx.Request) -> httpx.Response:
        template_no = request.url.path.rsplit("/", 1)[-1]
        return httpx.Response(200, json=_make_verify_payload(template_no))

    transport = httpx.MockTransport(handler or default_handler)
    monkeypatch.setattr(
        app_main,
        "_build_campus_coupon_client",
        lambda: CampusCouponClient(
            "http://java.test:8080",
            "shared-secret-key",
            transport=transport,
            retry_delays=(0.0,),
        ),
    )


def test_alert_webhook_rejects_missing_or_wrong_api_key(monkeypatch):
    _patch_app_dependencies(monkeypatch)
    monkeypatch.setattr(settings, "alert_webhook_token", "shared-secret-key")

    with TestClient(app_main.app) as client:
        missing = client.post("/alerts/webhook", json=_sample_alert())
        wrong = client.post(
            "/alerts/webhook",
            json=_sample_alert(),
            headers={"X-Agent-Api-Key": "wrong-key"},
        )
        list_missing = client.get("/alerts/incidents")
        list_agent_key = client.get(
            "/alerts/incidents",
            headers={"X-Agent-Api-Key": "shared-secret-key"},
        )

    assert missing.status_code == 401
    assert wrong.status_code == 401
    assert list_missing.status_code == 401
    assert list_agent_key.status_code == 401


def test_alert_webhook_triggers_verification_and_stores_incident(monkeypatch):
    def drift_handler(request: httpx.Request) -> httpx.Response:
        template_no = request.url.path.rsplit("/", 1)[-1]
        return httpx.Response(200, json=_make_verify_payload(template_no, fail_drift=True))

    _patch_app_dependencies(monkeypatch, handler=drift_handler)
    monkeypatch.setattr(settings, "alert_webhook_token", "shared-secret-key")
    monkeypatch.setattr(settings, "alert_cooldown_seconds", 30.0)

    with TestClient(app_main.app) as client:
        resp = client.post(
            "/alerts/webhook",
            json=_sample_alert(),
            headers={"X-Agent-Api-Key": "shared-secret-key"},
        )
        assert resp.status_code == 200
        body = resp.json()
        assert body["status"] == "VERIFIED"
        assert body["deduplicated"] is False
        assert body["verification"]["status"] == "FAIL"
        assert "STOCK_CONSISTENCY" in body["verification"]["violated_invariants"]

        incident_id = body["incident_id"]
        list_resp = client.get(
            "/alerts/incidents?template_no=T202601",
            headers={"X-Api-Key": "external-ops-key"},
        )
        assert list_resp.status_code == 200
        assert list_resp.json()["total"] == 1
        assert list_resp.json()["items"][0]["incident_id"] == incident_id

        detail_resp = client.get(
            f"/alerts/incidents/{incident_id}",
            headers={"X-Api-Key": "external-ops-key"},
        )
        assert detail_resp.status_code == 200
        assert detail_resp.json()["incident_id"] == incident_id

        missing_detail = client.get(
            "/alerts/incidents/inc_nonexistent",
            headers={"X-Api-Key": "external-ops-key"},
        )
        assert missing_detail.status_code == 404


def test_alert_webhook_cooldown_deduplicates_without_resampling(monkeypatch):
    call_count = 0

    def counted_handler(request: httpx.Request) -> httpx.Response:
        nonlocal call_count
        call_count += 1
        template_no = request.url.path.rsplit("/", 1)[-1]
        return httpx.Response(200, json=_make_verify_payload(template_no))

    _patch_app_dependencies(monkeypatch, handler=counted_handler)
    monkeypatch.setattr(settings, "alert_webhook_token", "shared-secret-key")
    monkeypatch.setattr(settings, "alert_cooldown_seconds", 60.0)

    headers = {"X-Agent-Api-Key": "shared-secret-key"}
    with TestClient(app_main.app) as client:
        first = client.post("/alerts/webhook", json=_sample_alert(), headers=headers)
        second = client.post("/alerts/webhook", json=_sample_alert(), headers=headers)
        other_type = client.post(
            "/alerts/webhook",
            json=_sample_alert(anomaly_type="CLAIM_DLQ"),
            headers=headers,
        )
        list_resp = client.get("/alerts/incidents", headers={"X-Api-Key": "external-ops-key"})

    assert first.status_code == 200
    assert first.json()["deduplicated"] is False
    assert second.status_code == 200
    assert second.json()["deduplicated"] is True
    assert second.json()["incident_id"] == first.json()["incident_id"]
    assert other_type.status_code == 200
    assert other_type.json()["deduplicated"] is False
    assert call_count == 2
    assert list_resp.json()["total"] == 2
    stored = {item["incident_id"]: item for item in list_resp.json()["items"]}
    assert stored[first.json()["incident_id"]]["deduplicated"] is False


def test_alert_webhook_verification_exception_records_verify_failed(monkeypatch):
    def failing_handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            503,
            json={"code": "MYSQL_UNAVAILABLE", "message": "mysql connection lost", "traceId": "t1"},
        )

    _patch_app_dependencies(monkeypatch, handler=failing_handler)
    monkeypatch.setattr(settings, "alert_webhook_token", "shared-secret-key")

    with TestClient(app_main.app) as client:
        resp = client.post(
            "/alerts/webhook",
            json=_sample_alert(),
            headers={"X-Agent-Api-Key": "shared-secret-key"},
        )

    assert resp.status_code == 200
    body = resp.json()
    assert body["status"] == "VERIFY_FAILED"
    assert body["verification"] is None
    assert "mysql connection lost" in body["error_message"]


@pytest.mark.asyncio
async def test_java_api_client_sends_agent_api_key_header():
    captured_headers = {}
    captured_path = ""

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal captured_path
        captured_headers.update(dict(request.headers))
        captured_path = request.url.path
        return httpx.Response(200, json={"code": 0, "data": {"templateNo": "T202601"}})

    client = JavaApiClient("http://localhost:8080", api_key="secret-agent-key")
    await client._client.aclose()
    client._client = httpx.AsyncClient(
        base_url="http://localhost:8080",
        headers={"X-Agent-Api-Key": "secret-agent-key"},
        transport=httpx.MockTransport(handler),
    )
    try:
        result = await client.get_stock("T202601")
    finally:
        await client.close()

    assert captured_path == "/api/agent/stock/T202601"
    assert captured_headers.get("x-agent-api-key") == "secret-agent-key"
    assert result["data"]["templateNo"] == "T202601"
