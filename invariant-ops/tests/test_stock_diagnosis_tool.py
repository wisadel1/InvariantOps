import json
from datetime import datetime, timezone
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest

from app.adapters.mysql.client import MySQLAdapterError
from app.harness.context import HarnessContext, ToolNotAllowedError
from app.harness.exceptions import ToolArgumentsError, ToolExecutionError
from app.harness.policy import HarnessPolicy
from app.harness.registry import ToolAlreadyRegisteredError, ToolRegistry
from app.harness.runner import HarnessRunner
from app.invariants.registry import create_default_invariant_registry
from app.schemas.coupon_audit import AnomalySampleBatch, UserCouponStats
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
from app.schemas.tool_args import (
    DiagnoseStockArgs,
    EmptyToolArgs,
    InspectCouponIssuanceArgs,
    InspectOrderCouponArgs,
    VerifyCouponInvariantsArgs,
)
from app.services.coupon_audit_service import CouponAuditService
from app.services.invariant_verification_service import (
    InvariantVerificationService,
)
from app.services.stock_comparison_service import StockComparisonService
from app.services.stock_diagnosis_service import StockDiagnosisService
from app.services.stock_stability_checker import StockStabilityChecker
from app.tools.register import (
    register_coupon_audit_tools,
    register_invariant_tools,
    register_stock_tools,
)
from app.tools.schemas import (
    DIAGNOSE_STOCK_TOOL,
    INSPECT_COUPON_ISSUANCE_TOOL,
    INSPECT_ORDER_COUPON_CONSISTENCY_TOOL,
    LIST_INVARIANTS_TOOL,
    VERIFY_COUPON_INVARIANTS_TOOL,
)
from app.verifiers.coupon_verifier import CouponInvariantVerifier


def build_snapshot(
    template_no: str = "T202601",
    mysql_remaining: int = 70,
    redis_remaining: int | None = 70,
    total_quantity: int = 100,
) -> StockSnapshot:
    now = datetime.now(timezone.utc)
    return StockSnapshot(
        template_no=template_no,
        mysql=MySQLStockSnapshot(
            template_id=1,
            total_quantity=total_quantity,
            issued_quantity=total_quantity - mysql_remaining,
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


@pytest.mark.asyncio
async def test_coupon_audit_tools_success_and_mysql_error():
    mysql_client = AsyncMock()
    mysql_client.get_coupon_stock.return_value = MySQLStockSnapshot(
        template_id=1,
        total_quantity=100,
        issued_quantity=20,
        remaining_quantity=80,
        status=1,
    )
    mysql_client.count_user_coupons_by_status.return_value = UserCouponStats(
        template_id=1,
        counts_by_status={0: 15, 1: 5},
    )
    mysql_client.list_zombie_locked_coupons.return_value = AnomalySampleBatch()
    mysql_client.list_unlocked_active_order_coupons.return_value = (
        AnomalySampleBatch()
    )
    mysql_client.list_expired_created_orders.return_value = AnomalySampleBatch()

    registry = ToolRegistry()
    audit_service = CouponAuditService(mysql_client)
    register_coupon_audit_tools(registry, audit_service)

    assert (
        registry.get(INSPECT_COUPON_ISSUANCE_TOOL["name"]).args_model
        is InspectCouponIssuanceArgs
    )
    assert (
        registry.get(INSPECT_ORDER_COUPON_CONSISTENCY_TOOL["name"]).args_model
        is InspectOrderCouponArgs
    )

    runner = HarnessRunner(registry)
    task = HarnessTask(task_id=uuid4())
    context = HarnessContext(
        task,
        HarnessPolicy(
            allowed_tools={
                INSPECT_COUPON_ISSUANCE_TOOL["name"],
                INSPECT_ORDER_COUPON_CONSISTENCY_TOOL["name"],
            }
        ),
    )

    issuance = await runner.execute_tool(
        context,
        INSPECT_COUPON_ISSUANCE_TOOL["name"],
        {"template_no": " T202601 "},
    )
    order_check = await runner.execute_tool(
        context,
        INSPECT_ORDER_COUPON_CONSISTENCY_TOOL["name"],
        {"template_no": "T202601"},
    )

    assert issuance["status"] == "CONSISTENT"
    assert issuance["actual_issued_count"] == 20
    assert order_check["status"] == "CONSISTENT"
    json.dumps(issuance)
    json.dumps(order_check)

    mysql_client.get_coupon_stock.side_effect = MySQLAdapterError("db failed")
    with pytest.raises(ToolExecutionError):
        await runner.execute_tool(
            context,
            INSPECT_COUPON_ISSUANCE_TOOL["name"],
            {"template_no": "T202601"},
        )

    assert task.traces[-1].status == ToolExecutionStatus.FAILED


@pytest.mark.asyncio
async def test_invariant_tools_list_and_verify_end_to_end():
    snapshot_service = AsyncMock()
    snapshot_service.collect.return_value = build_snapshot(
        template_no="T17944847648807575",
        mysql_remaining=200,
        redis_remaining=0,
        total_quantity=200,
    )
    diagnosis_service = StockDiagnosisService(
        snapshot_service=snapshot_service,
        comparison_service=StockComparisonService(),
        stability_checker=StockStabilityChecker(),
        sample_count=3,
        sample_interval_seconds=0,
    )

    mysql_client = AsyncMock()
    mysql_client.get_coupon_stock.return_value = MySQLStockSnapshot(
        template_id=1,
        total_quantity=200,
        issued_quantity=0,
        remaining_quantity=200,
        status=1,
    )
    mysql_client.count_user_coupons_by_status.return_value = UserCouponStats(
        template_id=1,
        counts_by_status={},
    )
    mysql_client.list_zombie_locked_coupons.return_value = AnomalySampleBatch()
    mysql_client.list_unlocked_active_order_coupons.return_value = (
        AnomalySampleBatch()
    )
    mysql_client.list_expired_created_orders.return_value = AnomalySampleBatch()

    audit_service = CouponAuditService(mysql_client)
    invariant_registry = create_default_invariant_registry()
    verification_service = InvariantVerificationService(
        diagnosis_service,
        audit_service,
        CouponInvariantVerifier(invariant_registry),
    )

    registry = ToolRegistry()
    register_invariant_tools(registry, invariant_registry, verification_service)

    assert registry.get(LIST_INVARIANTS_TOOL["name"]).args_model is EmptyToolArgs
    assert (
        registry.get(VERIFY_COUPON_INVARIANTS_TOOL["name"]).args_model
        is VerifyCouponInvariantsArgs
    )

    runner = HarnessRunner(registry)
    task = HarnessTask(task_id=uuid4())
    context = HarnessContext(
        task,
        HarnessPolicy(
            allowed_tools={
                LIST_INVARIANTS_TOOL["name"],
                VERIFY_COUPON_INVARIANTS_TOOL["name"],
            }
        ),
    )

    listed = await runner.execute_tool(context, LIST_INVARIANTS_TOOL["name"], {})
    assert listed["count"] == 3

    report = await runner.execute_tool(
        context,
        VERIFY_COUPON_INVARIANTS_TOOL["name"],
        {"template_no": " T17944847648807575 "},
    )
    assert report["status"] == "FAIL"
    assert report["root_causes"] == ["REDIS_PRE_DEDUCT_LEAK"]
    json.dumps(report)

    with pytest.raises(ToolArgumentsError):
        await runner.execute_tool(
            context,
            LIST_INVARIANTS_TOOL["name"],
            {"unexpected": 1},
        )
