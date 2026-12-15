from datetime import datetime
from unittest.mock import AsyncMock

import pytest

from app.adapters.mysql.client import MySQLAdapterError
from app.schemas.coupon_audit import (
    AnomalySampleBatch,
    ExpiredCreatedOrderItem,
    UnlockedActiveOrderItem,
    UserCouponStats,
    ZombieLockedCouponItem,
)
from app.schemas.stock import MySQLStockSnapshot
from app.services.coupon_audit_service import CouponAuditService


def make_stock(
    template_id: int = 1,
    total_quantity: int = 100,
    issued_quantity: int = 30,
) -> MySQLStockSnapshot:
    return MySQLStockSnapshot(
        template_id=template_id,
        total_quantity=total_quantity,
        issued_quantity=issued_quantity,
        remaining_quantity=total_quantity - issued_quantity,
        status=1,
    )


@pytest.mark.asyncio
async def test_inspect_issuance_consistent():
    mysql_client = AsyncMock()
    mysql_client.get_coupon_stock.return_value = make_stock(
        total_quantity=100,
        issued_quantity=30,
    )
    mysql_client.count_user_coupons_by_status.return_value = UserCouponStats(
        template_id=1,
        counts_by_status={0: 20, 1: 10},
    )

    service = CouponAuditService(mysql_client)
    result = await service.inspect_issuance("T202601")

    assert result.status == "CONSISTENT"
    assert result.template_issued_quantity == 30
    assert result.actual_issued_count == 30
    assert result.unused_count == 20
    assert result.locked_count == 10
    assert result.issuance_diff == 0
    assert result.actual_remaining_quantity == 70


@pytest.mark.asyncio
async def test_inspect_issuance_mismatch_and_oversold_preserved():
    mysql_client = AsyncMock()
    mysql_client.get_coupon_stock.return_value = make_stock(
        total_quantity=10,
        issued_quantity=10,
    )
    mysql_client.count_user_coupons_by_status.return_value = UserCouponStats(
        template_id=1,
        counts_by_status={0: 12},
    )

    service = CouponAuditService(mysql_client)
    result = await service.inspect_issuance("T202601")

    assert result.status == "MISMATCH"
    assert result.issuance_diff == 2
    assert result.actual_remaining_quantity == -2


@pytest.mark.asyncio
async def test_inspect_issuance_template_not_found():
    mysql_client = AsyncMock()
    mysql_client.get_coupon_stock.return_value = None

    service = CouponAuditService(mysql_client)
    result = await service.inspect_issuance("T_NONE")

    assert result.status == "TEMPLATE_NOT_FOUND"
    assert result.actual_issued_count is None
    mysql_client.count_user_coupons_by_status.assert_not_awaited()


@pytest.mark.asyncio
async def test_inspect_issuance_propagates_mysql_error():
    mysql_client = AsyncMock()
    mysql_client.get_coupon_stock.side_effect = MySQLAdapterError("db error")

    service = CouponAuditService(mysql_client)
    with pytest.raises(MySQLAdapterError):
        await service.inspect_issuance("T202601")


@pytest.mark.asyncio
async def test_inspect_order_coupon_consistency_clean():
    mysql_client = AsyncMock()
    mysql_client.get_coupon_stock.return_value = make_stock()
    mysql_client.list_zombie_locked_coupons.return_value = AnomalySampleBatch()
    mysql_client.list_unlocked_active_order_coupons.return_value = (
        AnomalySampleBatch()
    )
    mysql_client.list_expired_created_orders.return_value = AnomalySampleBatch()

    service = CouponAuditService(mysql_client)
    result = await service.inspect_order_coupon_consistency("T202601")

    assert result.status == "CONSISTENT"
    assert result.zombie_locked_coupons.items == []
    assert result.unlocked_active_order_coupons.items == []
    assert result.expired_created_orders.items == []


@pytest.mark.asyncio
async def test_inspect_order_coupon_consistency_detects_anomalies():
    mysql_client = AsyncMock()
    mysql_client.get_coupon_stock.return_value = make_stock()
    mysql_client.list_zombie_locked_coupons.return_value = AnomalySampleBatch(
        items=[
            ZombieLockedCouponItem(
                coupon_no="C1",
                order_no="O1",
                order_status="CANCELLED",
            )
        ],
        has_more=False,
    )
    mysql_client.list_unlocked_active_order_coupons.return_value = (
        AnomalySampleBatch(
            items=[
                UnlockedActiveOrderItem(
                    order_no="O2",
                    coupon_no="C2",
                    order_status="PAID",
                    coupon_status=0,
                )
            ],
            has_more=True,
        )
    )
    mysql_client.list_expired_created_orders.return_value = AnomalySampleBatch(
        items=[
            ExpiredCreatedOrderItem(
                order_no="O3",
                coupon_no="C3",
                expire_time=datetime(2026, 12, 1, 10, 0, 0),
            )
        ],
        has_more=False,
    )

    service = CouponAuditService(mysql_client)
    result = await service.inspect_order_coupon_consistency("T202601")

    assert result.status == "ANOMALY_DETECTED"
    assert len(result.zombie_locked_coupons.items) == 1
    assert result.unlocked_active_order_coupons.has_more is True
    assert len(result.expired_created_orders.items) == 1


@pytest.mark.asyncio
async def test_inspect_order_coupon_consistency_template_not_found():
    mysql_client = AsyncMock()
    mysql_client.get_coupon_stock.return_value = None

    service = CouponAuditService(mysql_client)
    result = await service.inspect_order_coupon_consistency("T_NONE")

    assert result.status == "TEMPLATE_NOT_FOUND"
    mysql_client.list_zombie_locked_coupons.assert_not_awaited()
