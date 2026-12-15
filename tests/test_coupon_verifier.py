from datetime import datetime, timezone
from unittest.mock import AsyncMock

import pytest

from app.invariants.registry import (
    InvariantAlreadyRegisteredError,
    InvariantNotFoundError,
    create_default_invariant_registry,
)
from app.schemas.coupon_audit import (
    AnomalySampleBatch,
    CouponIssuanceAuditResult,
    ExpiredCreatedOrderItem,
    OrderCouponAuditResult,
    UnlockedActiveOrderItem,
    ZombieLockedCouponItem,
)
from app.schemas.stock_comparison import StockComparison
from app.schemas.stock_diagnosis import StockDiagnosisResult
from app.schemas.stock_stability import StockStabilityResult
from app.services.invariant_verification_service import (
    InvariantVerificationService,
)
from app.verifiers.coupon_verifier import CouponInvariantVerifier


def make_stock_diagnosis(
    template_no: str = "T202601",
    status: str = "COMPLETED",
    stability_status: str | None = "CONSISTENT",
    mysql_remaining: int = 70,
    redis_remaining: int | None = 70,
) -> StockDiagnosisResult:
    now = datetime.now(timezone.utc)
    comp_status = (
        "REDIS_KEY_MISSING"
        if redis_remaining is None
        else ("CONSISTENT" if mysql_remaining == redis_remaining else "MISMATCH")
    )
    comparisons = (
        [
            StockComparison(
                template_no=template_no,
                mysql_remaining_quantity=mysql_remaining,
                redis_remaining_quantity=redis_remaining,
                difference=(
                    None
                    if redis_remaining is None
                    else redis_remaining - mysql_remaining
                ),
                status=comp_status,
                mysql_collected_at=now,
                redis_collected_at=now,
                compared_at=now,
            )
            for _ in range(3)
        ]
        if status == "COMPLETED"
        else []
    )
    stability = (
        StockStabilityResult(
            template_no=template_no,
            status=stability_status,
            sample_count=len(comparisons),
            mismatch_count=sum(1 for c in comparisons if c.status == "MISMATCH"),
            missing_key_count=sum(
                1 for c in comparisons if c.status == "REDIS_KEY_MISSING"
            ),
            evaluated_at=now,
        )
        if stability_status is not None
        else None
    )
    return StockDiagnosisResult(
        template_no=template_no,
        status=status,
        requested_sample_count=3,
        sample_count=len(comparisons),
        sample_interval_seconds=1.0,
        comparisons=comparisons,
        stability=stability,
        started_at=now,
        finished_at=now,
    )


def make_issuance_audit(
    template_no: str = "T202601",
    status: str = "CONSISTENT",
    total_quantity: int = 100,
    template_issued: int = 30,
    actual_issued: int = 30,
) -> CouponIssuanceAuditResult:
    if status == "TEMPLATE_NOT_FOUND":
        return CouponIssuanceAuditResult(
            template_no=template_no,
            status="TEMPLATE_NOT_FOUND",
        )
    return CouponIssuanceAuditResult(
        template_no=template_no,
        status=status,
        template_total_quantity=total_quantity,
        template_issued_quantity=template_issued,
        actual_issued_count=actual_issued,
        unused_count=actual_issued,
        locked_count=0,
        other_status_count=0,
        issuance_diff=actual_issued - template_issued,
        actual_remaining_quantity=total_quantity - actual_issued,
    )


def make_order_audit(
    template_no: str = "T202601",
    status: str = "CONSISTENT",
    zombies: list[ZombieLockedCouponItem] | None = None,
    unlocked: list[UnlockedActiveOrderItem] | None = None,
    expired: list[ExpiredCreatedOrderItem] | None = None,
) -> OrderCouponAuditResult:
    if status == "TEMPLATE_NOT_FOUND":
        return OrderCouponAuditResult(
            template_no=template_no,
            status="TEMPLATE_NOT_FOUND",
        )
    return OrderCouponAuditResult(
        template_no=template_no,
        status=status,
        zombie_locked_coupons=AnomalySampleBatch(items=zombies or []),
        unlocked_active_order_coupons=AnomalySampleBatch(items=unlocked or []),
        expired_created_orders=AnomalySampleBatch(items=expired or []),
    )


def test_invariant_registry_defaults_and_guards():
    registry = create_default_invariant_registry()
    all_invariants = registry.list_all()
    assert len(all_invariants) == 3
    assert len(registry.list_by_domain("coupon")) == 3
    assert registry.get("INV_STOCK_CACHE_CONSISTENCY").severity == "CRITICAL"

    with pytest.raises(InvariantAlreadyRegisteredError):
        registry.register(all_invariants[0])

    with pytest.raises(InvariantNotFoundError):
        registry.get("UNKNOWN_INVARIANT")


def test_verifier_all_pass():
    verifier = CouponInvariantVerifier()
    report = verifier.verify(
        template_no="T202601",
        stock_diagnosis=make_stock_diagnosis(
            stability_status="CONSISTENT",
            mysql_remaining=70,
            redis_remaining=70,
        ),
        issuance_audit=make_issuance_audit(
            total_quantity=100,
            template_issued=30,
            actual_issued=30,
        ),
        order_audit=make_order_audit(),
    )

    assert report.status == "PASS"
    assert report.violated_invariants == []
    assert report.root_causes == []
    assert all(check.status == "PASS" for check in report.checks)


def test_verifier_detects_redis_pre_deduct_leak():
    verifier = CouponInvariantVerifier()
    report = verifier.verify(
        template_no="T17944847648807575",
        stock_diagnosis=make_stock_diagnosis(
            template_no="T17944847648807575",
            stability_status="PERSISTENT_MISMATCH",
            mysql_remaining=200,
            redis_remaining=0,
        ),
        issuance_audit=make_issuance_audit(
            template_no="T17944847648807575",
            status="CONSISTENT",
            total_quantity=200,
            template_issued=0,
            actual_issued=0,
        ),
        order_audit=make_order_audit(template_no="T17944847648807575"),
    )

    assert report.status == "FAIL"
    assert report.violated_invariants == ["INV_STOCK_CACHE_CONSISTENCY"]
    assert report.root_causes == ["REDIS_PRE_DEDUCT_LEAK"]


def test_verifier_detects_db_issued_counter_drift_without_oversell_advice():
    verifier = CouponInvariantVerifier()
    report = verifier.verify(
        template_no="T_DRIFT",
        stock_diagnosis=make_stock_diagnosis(
            template_no="T_DRIFT",
            stability_status="PERSISTENT_MISMATCH",
            mysql_remaining=200,
            redis_remaining=0,
        ),
        issuance_audit=make_issuance_audit(
            template_no="T_DRIFT",
            status="MISMATCH",
            total_quantity=200,
            template_issued=0,
            actual_issued=200,
        ),
        order_audit=make_order_audit(template_no="T_DRIFT"),
    )

    assert report.status == "FAIL"
    assert set(report.violated_invariants) == {
        "INV_STOCK_CACHE_CONSISTENCY",
        "INV_ISSUANCE_LEDGER_MATCH",
    }
    assert report.root_causes == ["DB_ISSUED_COUNTER_DRIFT"]
    assert any("严禁将 Redis 调回" in action for action in report.suggested_actions)


def test_verifier_detects_oversold_and_redis_over_allocated():
    verifier = CouponInvariantVerifier()
    report = verifier.verify(
        template_no="T_OVER",
        stock_diagnosis=make_stock_diagnosis(
            template_no="T_OVER",
            stability_status="PERSISTENT_MISMATCH",
            mysql_remaining=10,
            redis_remaining=25,
        ),
        issuance_audit=make_issuance_audit(
            template_no="T_OVER",
            status="MISMATCH",
            total_quantity=10,
            template_issued=0,
            actual_issued=12,
        ),
        order_audit=make_order_audit(template_no="T_OVER"),
    )

    assert report.status == "FAIL"
    assert "REDIS_OVER_ALLOCATED_RISK" in report.root_causes
    assert "COUPON_OVERSOLD" in report.root_causes


def test_verifier_detects_redis_key_missing_and_order_anomalies():
    verifier = CouponInvariantVerifier()
    report = verifier.verify(
        template_no="T_MIX",
        stock_diagnosis=make_stock_diagnosis(
            template_no="T_MIX",
            stability_status="PERSISTENT_REDIS_KEY_MISSING",
            mysql_remaining=70,
            redis_remaining=None,
        ),
        issuance_audit=make_issuance_audit(template_no="T_MIX"),
        order_audit=make_order_audit(
            template_no="T_MIX",
            status="ANOMALY_DETECTED",
            zombies=[
                ZombieLockedCouponItem(
                    coupon_no="C1",
                    order_no="O1",
                    order_status="CANCELLED",
                )
            ],
            unlocked=[
                UnlockedActiveOrderItem(
                    order_no="O2",
                    coupon_no="C2",
                    order_status="PAID",
                    coupon_status=0,
                )
            ],
            expired=[
                ExpiredCreatedOrderItem(
                    order_no="O3",
                    coupon_no="C3",
                    expire_time=datetime(2026, 12, 1, 10, 0, 0),
                )
            ],
        ),
    )

    assert report.status == "FAIL"
    assert set(report.violated_invariants) == {
        "INV_STOCK_CACHE_CONSISTENCY",
        "INV_ORDER_COUPON_BINDING",
    }
    assert set(report.root_causes) == {
        "REDIS_KEY_MISSING",
        "ZOMBIE_COUPON_LOCK",
        "UNLOCKED_ACTIVE_ORDER_COUPON",
        "EXPIRED_CREATED_ORDER_STUCK",
    }


def test_verifier_inconclusive_and_template_not_found():
    verifier = CouponInvariantVerifier()

    inconclusive = verifier.verify(
        template_no="T_INC",
        stock_diagnosis=make_stock_diagnosis(
            template_no="T_INC",
            stability_status="INCONCLUSIVE",
            mysql_remaining=70,
            redis_remaining=70,
        ),
        issuance_audit=make_issuance_audit(template_no="T_INC"),
        order_audit=make_order_audit(template_no="T_INC"),
    )
    assert inconclusive.status == "INCONCLUSIVE"
    assert inconclusive.root_causes == ["SAMPLING_INCONCLUSIVE"]

    not_found = verifier.verify(
        template_no="T_404",
        stock_diagnosis=make_stock_diagnosis(
            template_no="T_404",
            status="TEMPLATE_NOT_FOUND",
            stability_status=None,
        ),
        issuance_audit=make_issuance_audit(
            template_no="T_404",
            status="TEMPLATE_NOT_FOUND",
        ),
        order_audit=make_order_audit(
            template_no="T_404",
            status="TEMPLATE_NOT_FOUND",
        ),
    )
    assert not_found.status == "TEMPLATE_NOT_FOUND"


@pytest.mark.asyncio
async def test_verification_service_raises_when_stock_diagnosis_failed():
    stock_service = AsyncMock()
    stock_service.diagnose.return_value = make_stock_diagnosis(
        status="FAILED",
        stability_status=None,
    )
    audit_service = AsyncMock()
    audit_service.inspect_issuance.return_value = make_issuance_audit()
    audit_service.inspect_order_coupon_consistency.return_value = (
        make_order_audit()
    )

    service = InvariantVerificationService(
        stock_diagnosis_service=stock_service,
        coupon_audit_service=audit_service,
        verifier=CouponInvariantVerifier(),
    )

    with pytest.raises(RuntimeError):
        await service.verify_template("T202601")
