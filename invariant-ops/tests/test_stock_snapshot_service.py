
import pytest
from unittest.mock import AsyncMock

from app.schemas.stock import MySQLStockSnapshot
from app.services.stock_snapshot_service import StockSnapshotService


@pytest.mark.asyncio
async def test_collect_stock_snapshot():
    """测试正常采集 MySQL 和 Redis 库存快照。"""

    mysql_client = AsyncMock()
    redis_client = AsyncMock()

    mysql_client.get_coupon_stock.return_value = MySQLStockSnapshot(
        template_id=1,
        total_quantity=100,
        issued_quantity=30,
        remaining_quantity=70,
        status=1,
    )

    redis_client.get_stock.return_value = 70
    redis_client.ttl.return_value = -1

    service = StockSnapshotService(
        mysql_client,
        redis_client,
    )

    result = await service.collect("T202601")

    assert result is not None
    assert result.template_no == "T202601"

    assert result.mysql.template_id == 1
    assert result.mysql.remaining_quantity == 70

    assert result.redis.key == "coupon:stock:1"
    assert result.redis.remaining_quantity == 70
    assert result.redis.ttl == -1
    
    assert result.mysql_collected_at is not None
    assert result.redis_collected_at is not None
    
    assert result.mysql_collected_at.tzinfo is not None
    assert result.redis_collected_at.tzinfo is not None
    
    assert result.mysql_collected_at <= result.redis_collected_at
    assert result.redis_collected_at <= result.collected_at
    
    mysql_client.get_coupon_stock.assert_awaited_once_with(
        "T202601"
    )
    redis_client.get_stock.assert_awaited_once_with(
        "coupon:stock:1"
    )
    redis_client.ttl.assert_awaited_once_with(
        "coupon:stock:1"
    )


@pytest.mark.asyncio
async def test_collect_template_not_found():
    """测试 MySQL 中不存在指定模板。"""

    mysql_client = AsyncMock()
    redis_client = AsyncMock()

    mysql_client.get_coupon_stock.return_value = None

    service = StockSnapshotService(
        mysql_client,
        redis_client,
    )

    result = await service.collect("T999999")

    assert result is None

    # 模板不存在时，不应该继续访问 Redis
    redis_client.get_stock.assert_not_awaited()
    redis_client.ttl.assert_not_awaited()


@pytest.mark.asyncio
async def test_collect_redis_key_not_found():
    """测试 Redis 中不存在库存 Key。"""

    mysql_client = AsyncMock()
    redis_client = AsyncMock()

    mysql_client.get_coupon_stock.return_value = MySQLStockSnapshot(
        template_id=1,
        total_quantity=100,
        issued_quantity=30,
        remaining_quantity=70,
        status=1,
    )

    redis_client.get_stock.return_value = None
    redis_client.ttl.return_value = -2

    service = StockSnapshotService(
        mysql_client,
        redis_client,
    )

    result = await service.collect("T202601")

    assert result is not None

    # Redis Key 不存在，不代表库存为 0
    assert result.redis.remaining_quantity is None
    assert result.redis.ttl == -2
    assert result.mysql.remaining_quantity == 70
    
    