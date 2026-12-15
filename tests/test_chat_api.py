import asyncio
from datetime import datetime, timezone
from unittest.mock import AsyncMock

from fastapi.testclient import TestClient

from app import main as app_main
from app.schemas.coupon_audit import AnomalySampleBatch, UserCouponStats
from app.schemas.stock import MySQLStockSnapshot
from tests.test_agent_harness_integration import (
    FakeInteraction,
    FakeLLMClient,
    FakeStep,
)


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


def test_chat_endpoint_diagnosis_success(monkeypatch):
    fake_llm = StubLLMClient(
        [
            FakeInteraction(
                id="int_1",
                steps=[
                    FakeStep(
                        type="function_call",
                        id="call_1",
                        name="diagnose_stock",
                        arguments={"template_no": "T202601"},
                    )
                ],
            ),
            FakeInteraction(
                id="int_2",
                output_text="经排查，T202601 MySQL 与 Redis 库存均为 70，完全一致。",
            ),
        ]
    )

    monkeypatch.setattr(app_main, "MySQLReadOnlyClient", StubMySQLClient)
    monkeypatch.setattr(app_main, "RedisReadOnlyClient", StubRedisClient)
    monkeypatch.setattr(app_main, "LLMClient", lambda: fake_llm)
    monkeypatch.setattr(asyncio, "sleep", AsyncMock())

    with TestClient(app_main.app) as client:
        response = client.post(
            "/chat",
            json={
                "user_id": 1001,
                "session_id": "sess_1",
                "message": "帮我检查 T202601 的库存一致性",
            },
        )

    assert response.status_code == 200
    data = response.json()
    assert data["user_id"] == 1001
    assert data["session_id"] == "sess_1"
    assert data["status"] == "COMPLETED"
    assert data["stop_reason"] == "completed"
    assert data["turns"] == 2
    assert data["tool_call_count"] == 1
    assert "70" in data["answer"]
    assert len(data["traces"]) == 1
    assert data["traces"][0]["status"] == "SUCCESS"
    assert fake_llm.closed is True


def test_chat_endpoint_handles_failed_task_gracefully(monkeypatch):
    class FailingLLMClient(StubLLMClient):
        async def start_interaction(self, *args, **kwargs):
            raise RuntimeError("llm unavailable")

    fake_llm = FailingLLMClient([])

    monkeypatch.setattr(app_main, "MySQLReadOnlyClient", StubMySQLClient)
    monkeypatch.setattr(app_main, "RedisReadOnlyClient", StubRedisClient)
    monkeypatch.setattr(app_main, "LLMClient", lambda: fake_llm)

    with TestClient(app_main.app) as client:
        response = client.post(
            "/chat",
            json={
                "user_id": 1001,
                "session_id": "sess_2",
                "message": "检查 T202601",
            },
        )

    assert response.status_code == 200
    data = response.json()
    assert data["status"] == "FAILED"
    assert data["answer"] == "任务执行失败"
    assert data["stop_reason"] is None
    assert data["traces"] == []


def test_chat_endpoint_multi_tool_deep_investigation(monkeypatch):
    class MismatchMySQLClient(StubMySQLClient):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            self.stock = MySQLStockSnapshot(
                template_id=1,
                total_quantity=200,
                issued_quantity=0,
                remaining_quantity=200,
                status=1,
            )

        async def count_user_coupons_by_status(self, template_id: int):
            return UserCouponStats(template_id=template_id, counts_by_status={})

    class ZeroRedisClient(StubRedisClient):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            self.remaining = 0

    fake_llm = StubLLMClient(
        [
            FakeInteraction(
                id="int_1",
                steps=[
                    FakeStep(
                        type="function_call",
                        id="call_1",
                        name="diagnose_stock",
                        arguments={"template_no": "T17944847648807575"},
                    )
                ],
            ),
            FakeInteraction(
                id="int_2",
                steps=[
                    FakeStep(
                        type="function_call",
                        id="call_2",
                        name="inspect_coupon_issuance",
                        arguments={"template_no": "T17944847648807575"},
                    ),
                    FakeStep(
                        type="function_call",
                        id="call_3",
                        name="inspect_order_coupon_consistency",
                        arguments={"template_no": "T17944847648807575"},
                    ),
                ],
            ),
            FakeInteraction(
                id="int_3",
                output_text="MySQL 剩余 200 且明细核对实际发出 0 张，无僵尸占用券，属于 Redis 缓存异常或预扣泄漏。",
            ),
        ]
    )

    monkeypatch.setattr(app_main, "MySQLReadOnlyClient", MismatchMySQLClient)
    monkeypatch.setattr(app_main, "RedisReadOnlyClient", ZeroRedisClient)
    monkeypatch.setattr(app_main, "LLMClient", lambda: fake_llm)
    monkeypatch.setattr(asyncio, "sleep", AsyncMock())

    with TestClient(app_main.app) as client:
        response = client.post(
            "/chat",
            json={
                "user_id": 1001,
                "session_id": "sess_3",
                "message": "检查 T17944847648807575 为什么对不上",
            },
        )

    assert response.status_code == 200
    data = response.json()
    assert data["status"] == "COMPLETED"
    assert data["turns"] == 3
    assert data["tool_call_count"] == 3
    assert [t["tool_name"] for t in data["traces"]] == [
        "diagnose_stock",
        "inspect_coupon_issuance",
        "inspect_order_coupon_consistency",
    ]
    assert all(t["status"] == "SUCCESS" for t in data["traces"])


def test_chat_endpoint_list_and_verify_invariants(monkeypatch):
    class MismatchMySQLClient(StubMySQLClient):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            self.stock = MySQLStockSnapshot(
                template_id=1,
                total_quantity=200,
                issued_quantity=0,
                remaining_quantity=200,
                status=1,
            )

        async def count_user_coupons_by_status(self, template_id: int):
            return UserCouponStats(template_id=template_id, counts_by_status={})

    class ZeroRedisClient(StubRedisClient):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            self.remaining = 0

    fake_llm = StubLLMClient(
        [
            FakeInteraction(
                id="int_1",
                steps=[
                    FakeStep(
                        type="function_call",
                        id="call_1",
                        name="list_invariants",
                        arguments={},
                    )
                ],
            ),
            FakeInteraction(
                id="int_2",
                steps=[
                    FakeStep(
                        type="function_call",
                        id="call_2",
                        name="verify_coupon_invariants",
                        arguments={"template_no": "T17944847648807575"},
                    )
                ],
            ),
            FakeInteraction(
                id="int_3",
                output_text="确定性验证结果 FAIL，根因：REDIS_PRE_DEDUCT_LEAK。",
            ),
        ]
    )

    monkeypatch.setattr(app_main, "MySQLReadOnlyClient", MismatchMySQLClient)
    monkeypatch.setattr(app_main, "RedisReadOnlyClient", ZeroRedisClient)
    monkeypatch.setattr(app_main, "LLMClient", lambda: fake_llm)
    monkeypatch.setattr(asyncio, "sleep", AsyncMock())

    with TestClient(app_main.app) as client:
        response = client.post(
            "/chat",
            json={
                "user_id": 1001,
                "session_id": "sess_4",
                "message": "按系统规则全面审计 T17944847648807575",
            },
        )

    assert response.status_code == 200
    data = response.json()
    assert data["status"] == "COMPLETED"
    assert data["turns"] == 3
    assert data["tool_call_count"] == 2
    assert [t["tool_name"] for t in data["traces"]] == [
        "list_invariants",
        "verify_coupon_invariants",
    ]
    assert "REDIS_PRE_DEDUCT_LEAK" in data["answer"]
    assert data["verification"] is not None
    assert data["verification"]["status"] == "FAIL"
    assert data["verification"]["root_causes"] == ["REDIS_PRE_DEDUCT_LEAK"]
    assert [item["tool_name"] for item in data["tool_outputs"]] == [
        "list_invariants",
        "verify_coupon_invariants",
    ]
