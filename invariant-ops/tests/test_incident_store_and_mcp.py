import asyncio
from datetime import datetime, timezone
import json
from unittest.mock import AsyncMock

from fastapi.testclient import TestClient
import httpx
import pytest

from app import main as app_main
from app.clients.campus_coupon import CampusCouponClient
from app.config import settings
from tests.test_alert_webhook import _make_verify_payload
from app.invariants.registry import create_default_invariant_registry
from app.mcp_server import InvariantOpsRuntime, create_mcp_server
from app.schemas.alert import AlertWebhookRequest, IncidentRecord
from app.services.coupon_audit_service import CouponAuditService
from app.services.incident_store import SQLiteIncidentStore
from app.services.invariant_verification_service import InvariantVerificationService
from app.services.stock_comparison_service import StockComparisonService
from app.services.stock_diagnosis_service import StockDiagnosisService
from app.services.stock_snapshot_service import StockSnapshotService
from app.services.stock_stability_checker import StockStabilityChecker
from app.verifiers.coupon_verifier import CouponInvariantVerifier
from tests.test_chat_api import StubLLMClient, StubMySQLClient, StubRedisClient


def _sample_record(incident_id: str, template_no: str, trace_id: str = "tr_abc123") -> IncidentRecord:
    return IncidentRecord(
        incident_id=incident_id,
        status="VERIFIED",
        deduplicated=False,
        trace_id=trace_id,
        alert=AlertWebhookRequest(
            source="RECONCILE_TASK",
            anomaly_type="STOCK_DRIFT",
            template_no=template_no,
            severity="HIGH",
            message=f"模板[{template_no}]库存漂移",
            metadata={"diff": -2},
        ),
        verification=None,
        error_message=None,
        created_at=datetime.now(timezone.utc),
    )


def test_sqlite_incident_store_persists_across_reopen(tmp_path):
    db_file = str(tmp_path / "incidents.db")
    store1 = SQLiteIncidentStore(db_file)
    try:
        store1.save(_sample_record("inc_001", "T100", trace_id="trace_001"))
        store1.save(_sample_record("inc_002", "T200", trace_id="trace_002"))
    finally:
        store1.close()

    # 模拟服务重启后重新打开同一个 SQLite 文件
    store2 = SQLiteIncidentStore(db_file)
    try:
        total, all_items = store2.list(limit=10)
        assert total == 2
        assert len(all_items) == 2

        t1_total, t1_items = store2.list(template_no="T100", limit=10)
        assert t1_total == 1
        assert t1_items[0].incident_id == "inc_001"
        assert t1_items[0].trace_id == "trace_001"

        fetched = store2.get("inc_002")
        assert fetched is not None
        assert fetched.alert.template_no == "T200"
        assert store2.get("inc_missing") is None
    finally:
        store2.close()


def test_alert_webhook_persists_trace_id_across_app_restart(monkeypatch, tmp_path):
    db_file = str(tmp_path / "webhook_incidents.db")
    ckpt_file = str(tmp_path / "webhook_checkpoints.db")
    monkeypatch.setattr(settings, "incident_db_path", db_file)
    monkeypatch.setattr(settings, "checkpoint_db_path", ckpt_file)
    monkeypatch.setattr(settings, "java_agent_api_key", "shared-secret-key")
    monkeypatch.setattr(settings, "alert_webhook_token", "shared-secret-key")
    monkeypatch.setattr(settings, "invariantops_api_key", "external-ops-key")
    monkeypatch.setattr(settings, "alert_cooldown_seconds", 30.0)
    monkeypatch.setattr(settings, "gemini_api_key", None)

    def handler(request: httpx.Request) -> httpx.Response:
        template_no = request.url.path.rsplit("/", 1)[-1]
        return httpx.Response(200, json=_make_verify_payload(template_no))

    monkeypatch.setattr(
        app_main,
        "_build_campus_coupon_client",
        lambda: CampusCouponClient(
            "http://java.test:8080",
            "shared-secret-key",
            transport=httpx.MockTransport(handler),
            retry_delays=(0.0,),
        ),
    )

    headers = {"X-Agent-Api-Key": "shared-secret-key", "X-Trace-Id": "tr_e2e_999"}
    with TestClient(app_main.app) as client:
        resp = client.post(
            "/alerts/webhook",
            json={
                "source": "ORDER_SERVICE",
                "anomaly_type": "ORDER_REFUND_REQUIRED",
                "template_no": "T202601",
                "severity": "CRITICAL",
                "message": "迟到支付回调",
            },
            headers=headers,
        )
        assert resp.status_code == 200
        incident_id = resp.json()["incident_id"]
        assert resp.json()["trace_id"] == "tr_e2e_999"

    # 模拟重启：新的 TestClient 生命周期重新读取同一 SQLite 文件
    with TestClient(app_main.app) as client2:
        detail = client2.get(
            f"/alerts/incidents/{incident_id}",
            headers={"X-Api-Key": "external-ops-key"},
        )
        assert detail.status_code == 200
        assert detail.json()["incident_id"] == incident_id
        assert detail.json()["trace_id"] == "tr_e2e_999"
        assert detail.json()["verification"]["status"] == "PASS"


@pytest.mark.asyncio
async def test_mcp_server_lists_and_invokes_all_diagnosis_tools(monkeypatch, tmp_path):
    monkeypatch.setattr(asyncio, "sleep", AsyncMock())
    mysql = StubMySQLClient()
    redis = StubRedisClient()
    redis.remaining = 65  # 制造 -5 库存漂移
    store = SQLiteIncidentStore(str(tmp_path / "mcp_incidents.db"))
    store.save(_sample_record("inc_mcp_1", "T202601", trace_id="tr_mcp"))

    snapshot_svc = StockSnapshotService(mysql, redis)
    diag_svc = StockDiagnosisService(snapshot_svc, StockComparisonService(), StockStabilityChecker())
    audit_svc = CouponAuditService(mysql)
    registry = create_default_invariant_registry()
    verify_svc = InvariantVerificationService(diag_svc, audit_svc, CouponInvariantVerifier(registry))

    runtime = InvariantOpsRuntime(
        invariant_registry=registry,
        stock_diagnosis_service=diag_svc,
        coupon_audit_service=audit_svc,
        invariant_verification_service=verify_svc,
        incident_store=store,
    )
    server = create_mcp_server(runtime=runtime)
    try:
        tools = await server.list_tools()
        tool_names = {tool.name for tool in tools}
        assert tool_names == {
            "list_invariants",
            "diagnose_stock",
            "inspect_coupon_issuance",
            "inspect_order_coupon_consistency",
            "verify_coupon_invariants",
            "list_recent_incidents",
        }

        inv_res = await server.call_tool("list_invariants", {})
        inv_payload = inv_res.structured_content or json.loads(inv_res.content[0].text)
        assert inv_payload["total"] == 3

        verify_res = await server.call_tool("verify_coupon_invariants", {"template_no": "T202601"})
        verify_payload = verify_res.structured_content or json.loads(verify_res.content[0].text)
        assert verify_payload["status"] == "FAIL"
        assert "STOCK_CONSISTENCY" in verify_payload["violated_invariants"]

        inc_res = await server.call_tool("list_recent_incidents", {"template_no": "T202601", "limit": 5})
        inc_payload = inc_res.structured_content or json.loads(inc_res.content[0].text)
        assert inc_payload["total"] == 1
        assert inc_payload["items"][0]["incident_id"] == "inc_mcp_1"
    finally:
        store.close()
