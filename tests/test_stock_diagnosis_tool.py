import json
from datetime import datetime, timezone
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest

from app.harness.context import HarnessContext, ToolNotAllowedError
from app.harness.exceptions import ToolArgumentsError, ToolExecutionError
from app.harness.policy import HarnessPolicy
from app.harness.registry import ToolAlreadyRegisteredError, ToolRegistry
from app.harness.runner import HarnessRunner
from app.schemas.harness import (
    HarnessTask,
    HarnessTaskStatus,
    ToolExecutionStatus,
)
from app.schemas.stock import (
    MySQLStockSnapshot,
    RedisStockSnapshot,
    StockSnapshot,
)
from app.schemas.tool_args import DiagnoseStockArgs
from app.services.stock_comparison_service import StockComparisonService
from app.services.stock_diagnosis_service import StockDiagnosisService
from app.services.stock_stability_checker import StockStabilityChecker
from app.tools.register import register_stock_tools
from app.tools.schemas import DIAGNOSE_STOCK_TOOL


def build_snapshot(
    template_no: str = "T202601",
    mysql_remaining: int = 70,
    redis_remaining: int | None = 70,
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
            ttl=-1 if redis_remaining is not None else -2,
        ),
        mysql_collected_at=now,
        redis_collected_at=now,
    )


def build_harness_with_diagnosis_tool(snapshot_service):
    diagnosis_service = StockDiagnosisService(
        snapshot_service=snapshot_service,
        comparison_service=StockComparisonService(),
        stability_checker=StockStabilityChecker(),
        sample_count=3,
        sample_interval_seconds=0,
    )
    registry = ToolRegistry()
    register_stock_tools(registry, diagnosis_service)
    runner = HarnessRunner(registry)
    return registry, runner


@pytest.mark.asyncio
async def test_diagnose_stock_success_and_json_serializable():
    snapshot_service = AsyncMock()
    snapshot_service.collect.return_value = build_snapshot()
    registry, runner = build_harness_with_diagnosis_tool(snapshot_service)

    tool = registry.get(DIAGNOSE_STOCK_TOOL["name"])
    assert tool.args_model is DiagnoseStockArgs

    task = HarnessTask(task_id=uuid4())
    context = HarnessContext(
        task,
        HarnessPolicy(allowed_tools={DIAGNOSE_STOCK_TOOL["name"]}),
    )

    result = await runner.execute_tool(
        context,
        DIAGNOSE_STOCK_TOOL["name"],
        {"template_no": " T202601 "},
    )

    assert isinstance(result, dict)
    assert result["template_no"] == "T202601"
    assert result["status"] == "COMPLETED"
    assert result["stability"]["status"] == "CONSISTENT"
    json.dumps(result, ensure_ascii=False)

    assert snapshot_service.collect.await_count == 3
    snapshot_service.collect.assert_any_await("T202601")
    assert task.tool_call_count == 1
    assert len(task.traces) == 1
    assert task.traces[0].status == ToolExecutionStatus.SUCCESS


@pytest.mark.asyncio
async def test_diagnose_stock_template_not_found_records_success():
    snapshot_service = AsyncMock()
    snapshot_service.collect.return_value = None
    _, runner = build_harness_with_diagnosis_tool(snapshot_service)

    task = HarnessTask(task_id=uuid4())
    context = HarnessContext(
        task,
        HarnessPolicy(allowed_tools={DIAGNOSE_STOCK_TOOL["name"]}),
    )

    result = await runner.execute_tool(
        context,
        DIAGNOSE_STOCK_TOOL["name"],
        {"template_no": "T_MISSING"},
    )

    assert result["status"] == "TEMPLATE_NOT_FOUND"
    assert task.tool_call_count == 1
    assert task.traces[0].status == ToolExecutionStatus.SUCCESS


@pytest.mark.asyncio
async def test_diagnose_stock_service_failure_records_failed():
    snapshot_service = AsyncMock()
    snapshot_service.collect.side_effect = RuntimeError("mysql down")
    _, runner = build_harness_with_diagnosis_tool(snapshot_service)

    task = HarnessTask(task_id=uuid4())
    policy = HarnessPolicy(allowed_tools={DIAGNOSE_STOCK_TOOL["name"]})

    async def operation(context: HarnessContext):
        return await runner.execute_tool(
            context,
            DIAGNOSE_STOCK_TOOL["name"],
            {"template_no": "T202601"},
        )

    finished_task = await runner.run_task(task, policy, operation)

    assert finished_task.status == HarnessTaskStatus.FAILED
    assert finished_task.error_type == ToolExecutionError.__name__
    assert len(finished_task.traces) == 1
    assert finished_task.traces[0].status == ToolExecutionStatus.FAILED


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "bad_arguments",
    [
        {"template_no": ""},
        {"template_no": "   "},
        {},
        {"template_no": "T202601", "extra": "unexpected"},
    ],
)
async def test_diagnose_stock_invalid_arguments_rejected(bad_arguments):
    snapshot_service = AsyncMock()
    _, runner = build_harness_with_diagnosis_tool(snapshot_service)

    task = HarnessTask(task_id=uuid4())
    context = HarnessContext(
        task,
        HarnessPolicy(allowed_tools={DIAGNOSE_STOCK_TOOL["name"]}),
    )

    with pytest.raises(ToolArgumentsError):
        await runner.execute_tool(
            context,
            DIAGNOSE_STOCK_TOOL["name"],
            bad_arguments,
        )

    snapshot_service.collect.assert_not_awaited()
    assert len(task.traces) == 1
    assert task.traces[0].status == ToolExecutionStatus.REJECTED


@pytest.mark.asyncio
async def test_diagnose_stock_not_in_allowed_tools_rejected():
    snapshot_service = AsyncMock()
    _, runner = build_harness_with_diagnosis_tool(snapshot_service)

    task = HarnessTask(task_id=uuid4())
    context = HarnessContext(
        task,
        HarnessPolicy(allowed_tools=set()),
    )

    with pytest.raises(ToolNotAllowedError):
        await runner.execute_tool(
            context,
            DIAGNOSE_STOCK_TOOL["name"],
            {"template_no": "T202601"},
        )

    snapshot_service.collect.assert_not_awaited()
    assert task.tool_call_count == 0
    assert len(task.traces) == 1
    assert task.traces[0].status == ToolExecutionStatus.REJECTED


def test_register_stock_tools_rejects_duplicate_registration():
    snapshot_service = AsyncMock()
    registry, _ = build_harness_with_diagnosis_tool(snapshot_service)
    diagnosis_service = StockDiagnosisService(
        snapshot_service=snapshot_service,
        comparison_service=StockComparisonService(),
        stability_checker=StockStabilityChecker(),
    )

    with pytest.raises(ToolAlreadyRegisteredError):
        register_stock_tools(registry, diagnosis_service)
