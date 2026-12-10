from datetime import datetime, timezone

from app.schemas.stock_comparison import StockComparison


def test_stock_comparison_model():
    now = datetime.now(timezone.utc)

    result = StockComparison(
        template_no="T202601",
        mysql_remaining_quantity=70,
        redis_remaining_quantity=65,
        difference=-5,
        status="MISMATCH",
        mysql_collected_at=now,
        redis_collected_at=now,
        compared_at=now,
    )

    assert result.difference == -5
    assert result.status == "MISMATCH"


def test_stock_comparison_redis_missing():
    now = datetime.now(timezone.utc)

    result = StockComparison(
        template_no="T202601",
        mysql_remaining_quantity=70,
        redis_remaining_quantity=None,
        difference=None,
        status="REDIS_KEY_MISSING",
        mysql_collected_at=now,
        redis_collected_at=now,
        compared_at=now,
    )

    assert result.redis_remaining_quantity is None
    assert result.difference is None
    assert result.status == "REDIS_KEY_MISSING"