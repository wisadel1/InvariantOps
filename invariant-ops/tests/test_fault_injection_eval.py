from dataclasses import dataclass
from datetime import datetime
from typing import Any

import pytest

from app.agent.runner import AgentRunner
from app.harness.policy import HarnessPolicy
from app.harness.registry import ToolRegistry
from app.harness.runner import HarnessRunner
from app.invariants.registry import create_default_invariant_registry
from app.schemas.coupon_audit import (
    AnomalySampleBatch,
    ExpiredCreatedOrderItem,
    UnlockedActiveOrderItem,
    UserCouponStats,
    ZombieLockedCouponItem,
)
from app.schemas.harness import HarnessTaskStatus
from app.schemas.stock import MySQLStockSnapshot
from app.services.coupon_audit_service import CouponAuditService
from app.services.invariant_verification_service import (
    InvariantVerificationService,
)
from app.services.stock_comparison_service import StockComparisonService
from app.services.stock_diagnosis_service import StockDiagnosisService
from app.services.stock_snapshot_service import StockSnapshotService
from app.services.stock_stability_checker import StockStabilityChecker
from app.tools.register import (
    register_coupon_audit_tools,
    register_invariant_tools,
    register_stock_tools,
)
from app.tools.schemas import DIAGNOSIS_TOOLS
from app.verifiers.coupon_verifier import CouponInvariantVerifier
from tests.test_agent_harness_integration import (
    FakeInteraction,
    FakeLLMClient,
    FakeStep,
)


@dataclass(frozen=True)
class FaultScenario:
    scenario_id: str
    template_no: str
    mysql_stock: MySQLStockSnapshot
    redis_sequence: list[int | None]
    user_coupon_counts: dict[int, int]
    zombies: list[ZombieLockedCouponItem]
    unlocked: list[UnlockedActiveOrderItem]
    expired: list[ExpiredCreatedOrderItem]
    expected_status: str
    expected_root_causes: set[str]
    is_transient_healthy: bool = False


class InMemoryFaultMySQLClient:
    def __init__(self, scenario: FaultScenario):
        self.scenario = scenario

    async def get_coupon_stock(self, template_no: str):
        if template_no != self.scenario.template_no:
            return None
        return self.scenario.mysql_stock

    async def count_user_coupons_by_status(self, template_id: int):
        return UserCouponStats(
            template_id=template_id,
            counts_by_status=self.scenario.user_coupon_counts,
        )

    async def list_zombie_locked_coupons(self, template_id: int):
        return AnomalySampleBatch(items=self.scenario.zombies)

    async def list_unlocked_active_order_coupons(self, template_id: int):
        return AnomalySampleBatch(items=self.scenario.unlocked)

    async def list_expired_created_orders(self, template_id: int):
        return AnomalySampleBatch(items=self.scenario.expired)


class InMemoryFaultRedisClient:
    def __init__(self, sequence: list[int | None]):
        self._sequence = list(sequence)
        self._index = 0

    async def get_stock(self, key: str) -> int | None:
        val = self._sequence[min(self._index, len(self._sequence) - 1)]
        self._index += 1
        return val

    async def ttl(self, key: str) -> int:
        val = self._sequence[min(max(self._index - 1, 0), len(self._sequence) - 1)]
        return -2 if val is None else -1


FAULT_SCENARIOS = [
    FaultScenario(
        scenario_id="S1_HEALTHY_CONSISTENT",
        template_no="T_EVAL_1",
        mysql_stock=MySQLStockSnapshot(
            template_id=1,
            total_quantity=100,
            issued_quantity=30,
            remaining_quantity=70,
            status=1,
        ),
        redis_sequence=[70, 70, 70],
        user_coupon_counts={0: 20, 1: 10},
        zombies=[],
        unlocked=[],
        expired=[],
        expected_status="PASS",
        expected_root_causes=set(),
        is_transient_healthy=True,
    ),
    FaultScenario(
        scenario_id="S2_CONVERGED_TRANSIENT_LAG",
        template_no="T_EVAL_2",
        mysql_stock=MySQLStockSnapshot(
            template_id=2,
            total_quantity=100,
            issued_quantity=30,
            remaining_quantity=70,
            status=1,
        ),
        redis_sequence=[69, 70, 70],
        user_coupon_counts={0: 30},
        zombies=[],
        unlocked=[],
        expired=[],
        expected_status="PASS",
        expected_root_causes=set(),
        is_transient_healthy=True,
    ),
    FaultScenario(
        scenario_id="S3_REDIS_PRE_DEDUCT_LEAK",
        template_no="T_EVAL_3",
        mysql_stock=MySQLStockSnapshot(
            template_id=3,
            total_quantity=200,
            issued_quantity=0,
            remaining_quantity=200,
            status=1,
        ),
        redis_sequence=[0, 0, 0],
        user_coupon_counts={},
        zombies=[],
        unlocked=[],
        expired=[],
        expected_status="FAIL",
        expected_root_causes={"REDIS_PRE_DEDUCT_LEAK"},
    ),
    FaultScenario(
        scenario_id="S4_DB_ISSUED_COUNTER_DRIFT",
        template_no="T_EVAL_4",
        mysql_stock=MySQLStockSnapshot(
            template_id=4,
            total_quantity=200,
            issued_quantity=0,
            remaining_quantity=200,
            status=1,
        ),
        redis_sequence=[0, 0, 0],
        user_coupon_counts={0: 200},
        zombies=[],
        unlocked=[],
        expired=[],
        expected_status="FAIL",
        expected_root_causes={"DB_ISSUED_COUNTER_DRIFT"},
    ),
    FaultScenario(
        scenario_id="S5_REDIS_KEY_MISSING",
        template_no="T_EVAL_5",
        mysql_stock=MySQLStockSnapshot(
            template_id=5,
            total_quantity=100,
            issued_quantity=30,
            remaining_quantity=70,
            status=1,
        ),
        redis_sequence=[None, None, None],
        user_coupon_counts={0: 30},
        zombies=[],
        unlocked=[],
        expired=[],
        expected_status="FAIL",
        expected_root_causes={"REDIS_KEY_MISSING"},
    ),
    FaultScenario(
        scenario_id="S6_ZOMBIE_AND_EXPIRED_ORDERS",
        template_no="T_EVAL_6",
        mysql_stock=MySQLStockSnapshot(
            template_id=6,
            total_quantity=100,
            issued_quantity=30,
            remaining_quantity=70,
            status=1,
        ),
        redis_sequence=[70, 70, 70],
        user_coupon_counts={0: 20, 1: 10},
        zombies=[
            ZombieLockedCouponItem(
                coupon_no="C_Z1",
                order_no="O_Z1",
                order_status="CANCELLED",
            )
        ],
        unlocked=[],
        expired=[
            ExpiredCreatedOrderItem(
                order_no="O_E1",
                coupon_no="C_E1",
                expire_time=datetime(2026, 12, 1, 10, 0, 0),
            )
        ],
        expected_status="FAIL",
        expected_root_causes={
            "ZOMBIE_COUPON_LOCK",
            "EXPIRED_CREATED_ORDER_STUCK",
        },
    ),
    FaultScenario(
        scenario_id="S7_OVERSOLD_AND_REDIS_OVER_ALLOCATED",
        template_no="T_EVAL_7",
        mysql_stock=MySQLStockSnapshot(
            template_id=7,
            total_quantity=10,
            issued_quantity=0,
            remaining_quantity=10,
            status=1,
        ),
        redis_sequence=[5, 5, 5],
        user_coupon_counts={0: 12},
        zombies=[],
        unlocked=[],
        expired=[],
        expected_status="FAIL",
        expected_root_causes={
            "COUPON_OVERSOLD",
            "DB_ISSUED_COUNTER_DRIFT",
            "REDIS_OVER_ALLOCATED_RISK",
        },
    ),
]


async def run_fault_scenario(scenario: FaultScenario) -> dict[str, Any]:
    mysql_client = InMemoryFaultMySQLClient(scenario)
    redis_client = InMemoryFaultRedisClient(scenario.redis_sequence)

    snapshot_service = StockSnapshotService(mysql_client, redis_client)  # type: ignore[arg-type]
    diagnosis_service = StockDiagnosisService(
        snapshot_service=snapshot_service,
        comparison_service=StockComparisonService(),
        stability_checker=StockStabilityChecker(),
        sample_count=3,
        sample_interval_seconds=0,
    )
    audit_service = CouponAuditService(mysql_client)  # type: ignore[arg-type]
    invariant_registry = create_default_invariant_registry()
    verification_service = InvariantVerificationService(
        diagnosis_service,
        audit_service,
        CouponInvariantVerifier(invariant_registry),
    )

    tool_registry = ToolRegistry()
    register_stock_tools(tool_registry, diagnosis_service)
    register_coupon_audit_tools(tool_registry, audit_service)
    register_invariant_tools(
        tool_registry,
        invariant_registry,
        verification_service,
    )
    harness_runner = HarnessRunner(tool_registry)

    fake_llm = FakeLLMClient(
        [
            FakeInteraction(
                id="eval_1",
                steps=[
                    FakeStep(
                        type="function_call",
                        id="call_verify",
                        name="verify_coupon_invariants",
                        arguments={"template_no": scenario.template_no},
                    )
                ],
            ),
            FakeInteraction(
                id="eval_2",
                output_text=f"已完成模板 {scenario.template_no} 故障注入验证。",
            ),
        ]
    )

    agent = AgentRunner(
        llm_client=fake_llm,
        harness_runner=harness_runner,
        tools=DIAGNOSIS_TOOLS,
    )
    policy = HarnessPolicy(
        allowed_tools={tool["name"] for tool in DIAGNOSIS_TOOLS},
        max_tool_calls=5,
        timeout_seconds=10.0,
    )

    task = await agent.run(f"全面审计 {scenario.template_no}", policy=policy)
    report = task.result["verification_report"]
    return {
        "scenario_id": scenario.scenario_id,
        "task_status": task.status,
        "tool_call_count": task.tool_call_count,
        "verdict_status": report["status"],
        "root_causes": set(report["root_causes"]),
    }


@pytest.mark.asyncio
@pytest.mark.parametrize("scenario", FAULT_SCENARIOS, ids=lambda s: s.scenario_id)
async def test_fault_injection_scenario(scenario: FaultScenario):
    outcome = await run_fault_scenario(scenario)

    assert outcome["task_status"] == HarnessTaskStatus.COMPLETED
    assert outcome["tool_call_count"] == 1
    assert outcome["verdict_status"] == scenario.expected_status
    assert outcome["root_causes"] == scenario.expected_root_causes


@pytest.mark.asyncio
async def test_fault_injection_benchmark_summary():
    total = len(FAULT_SCENARIOS)
    verdict_hits = 0
    root_cause_hits = 0
    transient_total = 0
    transient_false_positives = 0

    for scenario in FAULT_SCENARIOS:
        outcome = await run_fault_scenario(scenario)
        if outcome["verdict_status"] == scenario.expected_status:
            verdict_hits += 1
        if outcome["root_causes"] == scenario.expected_root_causes:
            root_cause_hits += 1
        if scenario.is_transient_healthy:
            transient_total += 1
            if outcome["verdict_status"] == "FAIL":
                transient_false_positives += 1

    assert verdict_hits == total
    assert root_cause_hits == total
    assert transient_total == 2
    assert transient_false_positives == 0
