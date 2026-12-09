from unittest.mock import AsyncMock

import pytest

from app.adapters.redis.client import (
    RedisReadOnlyClient,
    RedisAdapterError,
)
from app.config import settings


def test_validate_stock_key():
    valid_keys = [
        "coupon:stock:T202601",
        "coupon:stock:2",
        "coupon:stock:3",
        "coupon:stock:1",
        "coupon:stock:T17944847648807575",
        "coupon:stock:999",
        "coupon:stock:T17946323351294822",
    ]

    invalid_keys = [
        "health:check",
        "stock",
        "coupon:stock:",
        "coupon:stock:{1}",
        "coupon:stock:TABC",
    ]

    for key in valid_keys:
        RedisReadOnlyClient._validate_stock_key(key)

    for key in invalid_keys:
        with pytest.raises(RedisAdapterError):
            RedisReadOnlyClient._validate_stock_key(key)

@pytest.mark.asyncio
async def test_redis_read_stock_and_ttl():
    from app.config import settings

    client = RedisReadOnlyClient(
        redis_url=settings.redis_url
    )

    try:
        # 1. 检查 Redis 连接
        assert await client.ping() is True

        # 2. 读取一个实际存在的库存 Key
        key = "coupon:stock:T17946323351294822"

        stock = await client.get(key)
        ttl = await client.ttl(key)

        print("Redis stock:", stock)
        print("Redis TTL:", ttl)

        # 3. 验证返回类型
        assert stock is None or isinstance(stock, str)
        assert isinstance(ttl, int)
    finally:
        # 4. 关闭客户端
        await client.close()

@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("raw_value", "expected"),
    [
        ("100", 100),
        ("0", 0),
        ("999", 999),
        (None, None),
    ],
)
async def test_get_stock_valid_values(raw_value, expected):
    from app.config import settings

    client = RedisReadOnlyClient(
        redis_url=settings.redis_url
    )

    client.get = AsyncMock(return_value=raw_value)

    try:
        result = await client.get_stock("coupon:stock:1")
        assert result == expected
    finally:
        await client.close()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "raw_value",
    [
        "-1",
        "1.5",
        "abc",
        "01",
        "+1",
        " 1 ",
    ],
)
async def test_get_stock_invalid_values(raw_value):
    from app.config import settings

    client = RedisReadOnlyClient(
        redis_url=settings.redis_url
    )

    client.get = AsyncMock(return_value=raw_value)

    try:
        with pytest.raises(RedisAdapterError):
            await client.get_stock("coupon:stock:1")
    finally:
        await client.close()
