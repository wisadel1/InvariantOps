import asyncio
import tempfile
from unittest.mock import AsyncMock

from fastapi.testclient import TestClient
import httpx
import pytest

from app import main as app_main
from app.agent.client.java_api_client import JavaApiClient
from app.config import settings
from tests.test_chat_api import StubLLMClient, StubMySQLClient, StubRedisClient


def _sample_alert(template_no: str = "T202601", anomaly_type: str = "STOCK_DRIFT") -> dict:
    return {
        "source": "RECONCILE_TASK",
        "anomaly_type": anomaly_type,
        "template_no": template_no,
        "severity": "HIGH",
        "message": f"模板[{template_no}] Redis与DB库存差异",
        "metadata": {"redisStock": 65, "dbRemaining": 70, "diff": -5},
    }


def _patch_app_dependencies(monkeypatch, mysql_stub=None, redis_stub=None):
    mysql = mysql_stub or StubMySQLClient()
    redis = redis_stub or StubRedisClient()
    tmp_db = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
    tmp_db.close()
    monkeypatch.setattr(settings, "incident_db_path", tmp_db.name)
    monkeypatch.setattr(app_main, "MySQLReadOnlyClient", lambda *a, **kw: mysql)
    monkeypatch.setattr(app_main, "RedisReadOnlyClient", lambda *a, **kw: redis)
    monkeypatch.setattr(app_main, "LLMClient", lambda: StubLLMClient([]))
    monkeypatch.setattr(asyncio, "sleep", AsyncMock())
    return mysql, redis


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

    assert missing.status_code == 401
    assert wrong.status_code == 401
    assert list_missing.status_code == 401


def test_alert_webhook_triggers_verification_and_stores_incident(monkeypatch):
    redis = StubRedisClient()
    redis.remaining = 65  # 与StubMySQLClient(remaining=70)制造5张漂移
    _patch_app_dependencies(monkeypatch, redis_stub=redis)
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
        assert "INV_STOCK_CACHE_CONSISTENCY" in body["verification"]["violated_invariants"]

        incident_id = body["incident_id"]
        list_resp = client.get(
            "/alerts/incidents?template_no=T202601",
            headers={"X-Agent-Api-Key": "shared-secret-key"},
        )
        assert list_resp.status_code == 200
        assert list_resp.json()["total"] == 1
        assert list_resp.json()["items"][0]["incident_id"] == incident_id

        detail_resp = client.get(
            f"/alerts/incidents/{incident_id}",
            headers={"X-Agent-Api-Key": "shared-secret-key"},
        )
        assert detail_resp.status_code == 200
        assert detail_resp.json()["incident_id"] == incident_id

        missing_detail = client.get(
            "/alerts/incidents/inc_nonexistent",
            headers={"X-Agent-Api-Key": "shared-secret-key"},
        )
        assert missing_detail.status_code == 404


def test_alert_webhook_cooldown_deduplicates_without_resampling(monkeypatch):
    mysql = StubMySQLClient()
    redis = StubRedisClient()
    call_count = 0
    original_get_coupon_stock = mysql.get_coupon_stock

    async def counted_get_stock(template_no: str):
        nonlocal call_count
        call_count += 1
        return await original_get_coupon_stock(template_no)

    mysql.get_coupon_stock = counted_get_stock
    _patch_app_dependencies(monkeypatch, mysql_stub=mysql, redis_stub=redis)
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
        list_resp = client.get("/alerts/incidents", headers=headers)

    assert first.status_code == 200
    assert first.json()["deduplicated"] is False
    assert second.status_code == 200
    assert second.json()["deduplicated"] is True
    assert second.json()["incident_id"] == first.json()["incident_id"]
    assert other_type.status_code == 200
    assert other_type.json()["deduplicated"] is False
    # 每次verify_template会调用get_coupon_stock 5次(3次采样+2次审计)；3次请求共触发2次验证=10次
    assert call_count == 10
    assert list_resp.json()["total"] == 2
    # 列表中的原工单保留 deduplicated=False
    stored = {item["incident_id"]: item for item in list_resp.json()["items"]}
    assert stored[first.json()["incident_id"]]["deduplicated"] is False


def test_alert_webhook_verification_exception_records_verify_failed(monkeypatch):
    mysql = StubMySQLClient()

    async def failing_get_stock(template_no: str):
        raise RuntimeError("mysql connection lost")

    mysql.get_coupon_stock = failing_get_stock
    _patch_app_dependencies(monkeypatch, mysql_stub=mysql)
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
