from fastapi.testclient import TestClient
import httpx

from app import main as app_main
from app.clients.campus_coupon import CampusCouponClient
from app.config import Settings, settings
from app.schemas.coupon_audit import AnomalySampleBatch, UserCouponStats
from app.schemas.stock import MySQLStockSnapshot
from tests.test_agent_harness_integration import (
    FakeInteraction,
    FakeLLMClient,
    FakeStep,
)


# Legacy stubs retained for tests/test_incident_store_and_mcp.py MCP runtime test.
class StubMySQLClient:
    def __init__(self, *args, **kwargs):
        self.connected = False
        self.closed = False
        self.stock = MySQLStockSnapshot(
            template_id=1,
            total_quantity=100,
            issued_quantity=30,
            remaining_quantity=70,
            status=1,
        )

    async def connect(self):
        self.connected = True

    async def ping(self):
        return True

    async def get_coupon_stock(self, template_no: str):
        return self.stock

    async def count_user_coupons_by_status(self, template_id: int):
        return UserCouponStats(template_id=template_id, counts_by_status={0: 30})

    async def list_zombie_locked_coupons(self, template_id: int):
        return AnomalySampleBatch()

    async def list_unlocked_active_order_coupons(self, template_id: int):
        return AnomalySampleBatch()

    async def list_expired_created_orders(self, template_id: int):
        return AnomalySampleBatch()

    async def close(self):
        self.closed = True


class StubRedisClient:
    def __init__(self, *args, **kwargs):
        self.closed = False
        self.remaining = 70

    async def ping(self):
        return True

    async def get_stock(self, key: str):
        return self.remaining

    async def ttl(self, key: str):
        return -1

    async def close(self):
        self.closed = True


class StubLLMClient(FakeLLMClient):
    def __init__(self, script):
        super().__init__(script)
        self.closed = False

    def close(self):
        self.closed = True


def _patch_http_app(monkeypatch, handler, *, llm_client=None, tmp_db: str | None = None):
    if tmp_db is not None:
        monkeypatch.setattr(settings, "incident_db_path", tmp_db)
    monkeypatch.setattr(settings, "gemini_api_key", "test-key" if llm_client else None)
    monkeypatch.setattr(
        app_main,
        "_build_campus_coupon_client",
        lambda: CampusCouponClient(
            "http://java.test:8080",
            "agent-secret-key",
            transport=httpx.MockTransport(handler),
            retry_delays=(0.0,),
        ),
    )
    if llm_client is not None:
        monkeypatch.setattr(app_main, "LLMClient", lambda: llm_client)


def test_settings_start_without_db_redis_or_gemini_env(monkeypatch):
    for key in (
        "GEMINI_API_KEY",
        "MYSQL_HOST",
        "MYSQL_PORT",
        "MYSQL_USER",
        "MYSQL_PASSWORD",
        "MYSQL_DATABASE",
        "REDIS_URL",
    ):
        monkeypatch.delenv(key, raising=False)
    s = Settings(_env_file=None)
    assert s.gemini_api_key is None
    assert s.incident_db_path == "data/invariant_ops.db"
    assert s.checkpoint_db_path == "data/checkpoints.db"


def test_app_starts_without_direct_db_redis_and_removes_legacy_health_routes(monkeypatch, tmp_path):
    captured_headers = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured_headers.update(dict(request.headers))
        return httpx.Response(
            200,
            json={"status": "ok", "mysql": "ok", "redis": "ok", "timestamp": "2026-12-23T06:30:00Z"},
        )

    _patch_http_app(monkeypatch, handler, tmp_db=str(tmp_path / "ops.db"))

    with TestClient(app_main.app) as client:
        assert not hasattr(app_main.app.state, "mysql_client")
        assert not hasattr(app_main.app.state, "redis_client")
        assert isinstance(app_main.app.state.campus_coupon_client, CampusCouponClient)

        assert client.get("/health").status_code == 200
        assert client.get("/health/mysql").status_code == 404
        assert client.get("/health/redis").status_code == 404

        resp = client.get("/health/java", headers={"X-Trace-Id": "health-check-01"})
        assert resp.status_code == 200
        assert resp.json()["status"] == "ok"
        assert resp.json()["java"]["redis"] == "ok"

    assert captured_headers.get("x-agent-api-key") == "agent-secret-key"
    assert captured_headers.get("x-trace-id") == "health-check-01"


def test_health_java_exposes_redis_error_as_503(monkeypatch, tmp_path):
    """M0-REV-002 / COND-03: Java returns 200 mysql=ok redis=error -> /health/java MUST return 503."""

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={"status": "ok", "mysql": "ok", "redis": "error", "timestamp": "2026-12-23T06:30:00Z"},
        )

    _patch_http_app(monkeypatch, handler, tmp_db=str(tmp_path / "ops.db"))

    with TestClient(app_main.app) as client:
        resp = client.get("/health/java")

    assert resp.status_code == 503
    assert resp.json()["status"] == "error"
    assert resp.json()["java"]["mysql"] == "ok"
    assert resp.json()["java"]["redis"] == "error"


def test_health_java_returns_503_when_java_unreachable(monkeypatch, tmp_path):
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(503, json={"status": "error", "mysql": "error", "redis": "ok"})

    _patch_http_app(monkeypatch, handler, tmp_db=str(tmp_path / "ops.db"))

    with TestClient(app_main.app) as client:
        resp = client.get("/health/java")

    assert resp.status_code == 503
    assert resp.json()["status"] == "error"


def test_chat_endpoint_diagnosis_via_http_tool(monkeypatch, tmp_path):
    fake_llm = StubLLMClient(
        [
            FakeInteraction(
                id="int_1",
                steps=[
                    FakeStep(
                        type="function_call",
                        id="call_1",
                        name="get_stock_snapshot",
                        arguments={"template_no": "T202601"},
                    )
                ],
            ),
            FakeInteraction(
                id="int_2",
                output_text="经排查，T202601 MySQL 与 Redis 库存均为 70。",
            ),
        ]
    )

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "templateNo": "T202601",
                "templateId": 1,
                "templateStatus": 1,
                "mysql": {"totalQuantity": 100, "issuedQuantity": 30, "dbCounterRemaining": 70, "actualIssuedCount": 30, "actualRemaining": 70},
                "redis": {"key": "coupon:stock:1", "status": "PRESENT", "remainingQuantity": 70, "rawValue": "70", "ttl": -1, "errorMessage": None},
                "collectedAt": "2026-12-23T06:30:00Z",
            },
        )

    _patch_http_app(monkeypatch, handler, llm_client=fake_llm, tmp_db=str(tmp_path / "ops.db"))

    with TestClient(app_main.app) as client:
        response = client.post(
            "/chat",
            json={
                "user_id": 1001,
                "session_id": "sess_1",
                "message": "检查 T202601 库存",
            },
        )

    assert response.status_code == 200
    data = response.json()
    assert data["status"] == "COMPLETED"
    assert data["tool_call_count"] == 1
    assert data["traces"][0]["tool_name"] == "get_stock_snapshot"
    assert data["traces"][0]["risk_level"] == "READ_ONLY"
    assert fake_llm.closed is True


def test_chat_endpoint_populates_verification_and_blocks_propose_repair(monkeypatch, tmp_path):
    """M4-REV-001: /chat must populate verification from verify_invariants and reject propose_repair."""
    from tests.test_alert_webhook import _make_verify_payload

    fake_llm = StubLLMClient(
        [
            FakeInteraction(
                id="int_1",
                steps=[
                    FakeStep(
                        type="function_call",
                        id="call_1",
                        name="propose_repair",
                        arguments={},
                    ),
                    FakeStep(
                        type="function_call",
                        id="call_2",
                        name="verify_invariants",
                        arguments={"template_no": "T202601"},
                    ),
                ],
            ),
            FakeInteraction(id="int_2", output_text="已完成验证，存在库存漂移。"),
        ]
    )

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/api/agent/invariants/verify/T202601"
        return httpx.Response(200, json=_make_verify_payload("T202601", fail_drift=True))

    _patch_http_app(monkeypatch, handler, llm_client=fake_llm, tmp_db=str(tmp_path / "ops.db"))

    with TestClient(app_main.app) as client:
        response = client.post(
            "/chat",
            json={"user_id": 1001, "session_id": "sess_rev", "message": "验证 T202601"},
        )

    assert response.status_code == 200
    data = response.json()
    assert data["status"] == "COMPLETED"
    assert data["traces"][0]["tool_name"] == "propose_repair"
    assert data["traces"][0]["status"] == "REJECTED"
    assert data["traces"][1]["tool_name"] == "verify_invariants"
    assert data["traces"][1]["status"] == "SUCCESS"
    assert data["verification"] is not None
    assert data["verification"]["status"] == "FAIL"
    assert data["verification"]["root_causes"] == ["REDIS_PRE_DEDUCT_LEAK"]


def test_health_java_sanitizes_blank_or_invalid_trace_id(monkeypatch, tmp_path):
    """M4-REV-002: blank or invalid X-Trace-Id falls back to generated health-* id instead of 500."""
    seen_trace_ids: list[str | None] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen_trace_ids.append(request.headers.get("x-trace-id"))
        return httpx.Response(
            200,
            json={"status": "ok", "mysql": "ok", "redis": "ok", "timestamp": "2026-12-23T06:30:00Z"},
        )

    _patch_http_app(monkeypatch, handler, tmp_db=str(tmp_path / "ops.db"))

    with TestClient(app_main.app) as client:
        for bad_tid in ("   ", "../evil", "bad\nline"):
            resp = client.get("/health/java", headers={"X-Trace-Id": bad_tid})
            assert resp.status_code == 200

    assert len(seen_trace_ids) == 3
    assert all(tid is not None and tid.startswith("health-") for tid in seen_trace_ids)
