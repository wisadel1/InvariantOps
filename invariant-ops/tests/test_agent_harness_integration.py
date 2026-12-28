import asyncio
import json
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any
from unittest.mock import AsyncMock

import pytest

from app.agent.runner import AgentRunner
from app.harness.policy import HarnessPolicy
from app.harness.registry import ToolRegistry
from app.harness.runner import HarnessRunner
from app.schemas.harness import HarnessTaskStatus, ToolExecutionStatus
from app.schemas.stock import (
    MySQLStockSnapshot,
    RedisStockSnapshot,
    StockSnapshot,
)
from app.services.stock_comparison_service import StockComparisonService
from app.services.stock_diagnosis_service import StockDiagnosisService
from app.services.stock_stability_checker import StockStabilityChecker
from app.tools.register import register_stock_tools
from app.tools.schemas import DIAGNOSE_STOCK_TOOL


@dataclass
class FakeStep:
    type: str
    id: str = "call_1"
    name: str = ""
    arguments: Any = field(default_factory=dict)


@dataclass
class FakeInteraction:
    id: str
    steps: list[FakeStep] = field(default_factory=list)
    output_text: str | None = None


class FakeLLMClient:
    """按预设剧本依次吐出交互响应，并记录每次收到的数据。"""

    def __init__(self, script: list[FakeInteraction]):
        self._script = list(script)
        self.start_calls: list[dict[str, Any]] = []
        self.continue_calls: list[dict[str, Any]] = []

    async def start_interaction(
        self,
        user_message: str,
        system_instruction: str,
        tools: list[dict[str, Any]] | None = None,
    ) -> FakeInteraction:
        self.start_calls.append(
            {
                "user_message": user_message,
                "system_instruction": system_instruction,
                "tools": tools,
            }
        )
        return self._script.pop(0)

    async def continue_interaction(
        self,
        previous_interaction_id: str,
        function_results: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None = None,
    ) -> FakeInteraction:
        self.continue_calls.append(
            {
                "previous_interaction_id": previous_interaction_id,
                "function_results": function_results,
                "tools": tools,
            }
        )
        return self._script.pop(0)


def build_snapshot(
    template_no: str = "T202601",
    mysql_remaining: int = 70,
    redis_remaining: int = 65,
) -> StockSnapshot:
    now = datetime.now(timezone.utc)
    return StockSnapshot(
        template_no=template_no,
        mysql=MySQLStockSnapshot(
            template_id=1,
            total_quantity=100,
            issued_quantity=100 - mysql_remaining,
            remaining_quantity=mysql_remaining,
            status=1,
        ),
        redis=RedisStockSnapshot(
            key="coupon:stock:1",
            remaining_quantity=redis_remaining,
            ttl=-1,
        ),
        mysql_collected_at=now,
        redis_collected_at=now,
    )


def build_agent_runner(
    llm_client: FakeLLMClient,
    snapshot_service: Any,
    max_turns: int = 5,
) -> AgentRunner:
    diagnosis_service = StockDiagnosisService(
        snapshot_service=snapshot_service,
        comparison_service=StockComparisonService(),
        stability_checker=StockStabilityChecker(),
        sample_count=3,
        sample_interval_seconds=0,
    )
    registry = ToolRegistry()
    register_stock_tools(registry, diagnosis_service)
    harness_runner = HarnessRunner(registry)
    return AgentRunner(
        llm_client=llm_client,
        harness_runner=harness_runner,
        tools=[DIAGNOSE_STOCK_TOOL],
        max_turns=max_turns,
    )


@pytest.mark.asyncio
async def test_agent_normal_multi_turn_diagnosis():
    snapshot_service = AsyncMock()
    snapshot_service.collect.return_value = build_snapshot(
        mysql_remaining=70,
        redis_remaining=65,
    )

    fake_llm = FakeLLMClient(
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
                output_text="经核查，T202601 存在持续库存差异（Redis 少 5 张）。",
            ),
        ]
    )
    agent = build_agent_runner(fake_llm, snapshot_service)

    task = await agent.run("帮我排查一下 T202601 的库存一致性")

    assert task.status == HarnessTaskStatus.COMPLETED
    assert task.tool_call_count == 1
    assert len(task.traces) == 1
    assert task.traces[0].status == ToolExecutionStatus.SUCCESS
    assert task.result["stop_reason"] == "completed"
    assert task.result["turns"] == 2
    assert "Redis 少 5 张" in task.result["answer"]

    assert len(fake_llm.continue_calls) == 1
    sent_payload = json.loads(
        fake_llm.continue_calls[0]["function_results"][0]["result"][0]["text"]
    )
    assert sent_payload["status"] == "COMPLETED"
    assert sent_payload["stability"]["status"] == "PERSISTENT_MISMATCH"


@pytest.mark.asyncio
async def test_agent_direct_reply_without_tool_call():
    snapshot_service = AsyncMock()
    fake_llm = FakeLLMClient(
        [
            FakeInteraction(
                id="int_1",
                output_text="你好，我可以帮你诊断优惠券库存一致性。",
            )
        ]
    )
    agent = build_agent_runner(fake_llm, snapshot_service)

    task = await agent.run("你好，你能做什么？")

    assert task.status == HarnessTaskStatus.COMPLETED
    assert task.tool_call_count == 0
    assert task.traces == []
    assert task.result == {
        "answer": "你好，我可以帮你诊断优惠券库存一致性。",
        "stop_reason": "completed",
        "turns": 1,
        "verification_report": None,
        "tool_outputs": [],
    }
    snapshot_service.collect.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("bad_tool_name", "bad_args"),
    [
        ("drop_database", {}),
        ("diagnose_stock", {"template_no": "   "}),
    ],
)
async def test_agent_recovers_when_tool_rejected(bad_tool_name, bad_args):
    snapshot_service = AsyncMock()
    fake_llm = FakeLLMClient(
        [
            FakeInteraction(
                id="int_1",
                steps=[
                    FakeStep(
                        type="function_call",
                        id="call_bad",
                        name=bad_tool_name,
                        arguments=bad_args,
                    )
                ],
            ),
            FakeInteraction(
                id="int_2",
                output_text="抱歉，请求的工具或参数被安全策略拒绝。",
            ),
        ]
    )
    agent = build_agent_runner(fake_llm, snapshot_service)

    task = await agent.run("执行一个非法操作")

    assert task.status == HarnessTaskStatus.COMPLETED
    assert len(task.traces) == 1
    assert task.traces[0].status == ToolExecutionStatus.REJECTED
    assert task.result["stop_reason"] == "completed"

    fed_back = json.loads(
        fake_llm.continue_calls[0]["function_results"][0]["result"][0]["text"]
    )
    assert fed_back["success"] is False
    assert "error" in fed_back


@pytest.mark.asyncio
async def test_agent_handles_budget_exceeded_gracefully():
    snapshot_service = AsyncMock()
    snapshot_service.collect.return_value = build_snapshot(
        mysql_remaining=70,
        redis_remaining=70,
    )

    fake_llm = FakeLLMClient(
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
                steps=[
                    FakeStep(
                        type="function_call",
                        id="call_2",
                        name="diagnose_stock",
                        arguments={"template_no": "T202602"},
                    )
                ],
            ),
            FakeInteraction(
                id="int_3",
                output_text="已达到工具调用预算上限，T202601 库存一致，T202602 未能继续查询。",
            ),
        ]
    )
    agent = build_agent_runner(fake_llm, snapshot_service)
    policy = HarnessPolicy(allowed_tools={"diagnose_stock"}, max_tool_calls=1)

    task = await agent.run("依次检查 T202601 和 T202602", policy=policy)

    assert task.status == HarnessTaskStatus.COMPLETED
    assert task.tool_call_count == 1
    assert len(task.traces) == 2
    assert task.traces[0].status == ToolExecutionStatus.SUCCESS
    assert task.traces[1].status == ToolExecutionStatus.REJECTED
    assert task.result["turns"] == 3


@pytest.mark.asyncio
async def test_agent_max_turns_exceeded_returns_fallback():
    snapshot_service = AsyncMock()
    snapshot_service.collect.return_value = build_snapshot(
        mysql_remaining=70,
        redis_remaining=70,
    )

    fake_llm = FakeLLMClient(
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
                steps=[
                    FakeStep(
                        type="function_call",
                        id="call_2",
                        name="diagnose_stock",
                        arguments={"template_no": "T202601"},
                    )
                ],
            ),
            FakeInteraction(
                id="int_3",
                steps=[
                    FakeStep(
                        type="function_call",
                        id="call_3",
                        name="diagnose_stock",
                        arguments={"template_no": "T202601"},
                    )
                ],
            ),
        ]
    )
    agent = build_agent_runner(fake_llm, snapshot_service, max_turns=2)

    task = await agent.run("一直帮我查 T202601")

    assert task.status == HarnessTaskStatus.COMPLETED
    assert task.tool_call_count == 2
    assert task.result["stop_reason"] == "max_turns_exceeded"
    assert task.result["turns"] == 2


@pytest.mark.asyncio
async def test_agent_timeout_not_swallowed():
    async def slow_collect(template_no: str):
        await asyncio.sleep(0.5)
        return build_snapshot(template_no=template_no)

    snapshot_service = AsyncMock()
    snapshot_service.collect.side_effect = slow_collect

    fake_llm = FakeLLMClient(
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
            )
        ]
    )
    agent = build_agent_runner(fake_llm, snapshot_service)
    policy = HarnessPolicy(
        allowed_tools={"diagnose_stock"},
        timeout_seconds=0.05,
    )

    task = await agent.run("检查 T202601", policy=policy)

    assert task.status == HarnessTaskStatus.TIMEOUT
    assert task.error_type == "TimeoutError"
    assert len(task.traces) == 1
    assert task.traces[0].status == ToolExecutionStatus.CANCELLED
