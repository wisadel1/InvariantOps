from datetime import datetime, timezone

import pytest

from app.schemas.stock import (
    MySQLStockSnapshot,
    RedisStockSnapshot,
    StockSnapshot,
)
from app.services.stock_comparison_service import (
    StockComparisonService,
)


@pytest.fixture
def service():
    return StockComparisonService()


def create_snapshot(
    mysql_remaining: int,
    redis_remaining: int | None,
) -> StockSnapshot:
    now = datetime.now(timezone.utc)

    return StockSnapshot(
        template_no="T202601",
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


def test_compare_consistent(service):
    snapshot = create_snapshot(70, 70)

    result = service.compare(snapshot)

    assert result.difference == 0
    assert result.status == "CONSISTENT"


@pytest.mark.parametrize(
    ("mysql_remaining", "redis_remaining", "expected_difference"),
    [
        (70, 65, -5),
        (70, 75, 5),
    ],
)
def test_compare_mismatch(
    service,
    mysql_remaining,
    redis_remaining,
    expected_difference,
):
    snapshot = create_snapshot(
        mysql_remaining,
        redis_remaining,
    )

    result = service.compare(snapshot)

    assert result.difference == expected_difference
    assert result.status == "MISMATCH"


def test_compare_redis_key_missing(service):
    snapshot = create_snapshot(70, None)

    result = service.compare(snapshot)

    assert result.redis_remaining_quantity is None
    assert result.difference is None
    assert result.status == "REDIS_KEY_MISSING"