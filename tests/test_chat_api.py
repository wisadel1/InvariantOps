import asyncio
from datetime import datetime, timezone
from unittest.mock import AsyncMock

from fastapi.testclient import TestClient

from app import main as app_main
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
