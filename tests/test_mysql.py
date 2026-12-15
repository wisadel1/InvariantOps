
from datetime import datetime
from decimal import Decimal
import asyncio
from app.config import settings
from unittest.mock import AsyncMock

import pytest

from app.adapters.mysql.client import (
    MySQLReadOnlyClient,
    MySQLAdapterError,
)
from app.schemas.coupon_audit import (
    ExpiredCreatedOrderItem,
    UnlockedActiveOrderItem,
    ZombieLockedCouponItem,
)
from app.schemas.stock import MySQLStockSnapshot

async def main():
    client = MySQLReadOnlyClient(
        host=settings.mysql_host,
        port=settings.mysql_port,
        user=settings.mysql_user,
        password=settings.mysql_password,
        database=settings.mysql_database,
    )

    try:
        # 1. 建立连接
        await client.connect()
        print("MySQL connection: OK")

        # 2. 测试连接
        result = await client.ping()
        print("MySQL ping:", result)

        # 3. 测试只读查询
        rows = await client.fetch_all("SELECT 1 AS test")
        print("Query result:", rows)

        # 4. 测试优惠券模板表
        rows = await client.fetch_all(
            "SELECT id, template_no, name, total_quantity, issued_quantity "
            "FROM coupon_template LIMIT 5"
        )
        print("Coupon templates:", rows)
        
        # 查询模板列表
        rows = await client.execute_query(
            "list_coupon_templates"
        )
        print("模板列表:", rows)
        
        # 查询指定模板
        rows = await client.execute_query(
            "get_coupon_template",
            ("T17946323351294822",)
        )
        print("指定模板:", rows)
        
        # 测试非法查询
        try:
            await client.execute_query("delete_coupon")
        except MySQLAdapterError as exc:
            print("非法查询拦截成功:", exc)

    finally:
        await client.close()
        print("MySQL connection closed")

@pytest.mark.asyncio
async def test_get_coupon_stock():
    client = MySQLReadOnlyClient(
        host="localhost",
        port=3306,
        user="test",
        password="test",
        database="test",
    )

    client.execute_query = AsyncMock(
        return_value=[
            {
                "id": 1,
                "template_no": "T202601",
                "name": "测试优惠券",
                "total_quantity": 100,
                "issued_quantity": 30,
                "status": 1,
            }
        ]
    )

    result = await client.get_coupon_stock("T202601")

    assert result == MySQLStockSnapshot(
        template_id=1,
        total_quantity=100,
        issued_quantity=30,
        remaining_quantity=70,
        status=1,
    )

    client.execute_query.assert_awaited_once_with(
        "get_coupon_template",
        ("T202601",),
    )


@pytest.mark.asyncio
async def test_get_coupon_stock_not_found():
    client = MySQLReadOnlyClient(
        host="localhost",
        port=3306,
        user="test",
        password="test",
        database="test",
    )

    client.execute_query = AsyncMock(return_value=[])

    result = await client.get_coupon_stock("T999999")

    assert result is None


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("total_quantity", "issued_quantity"),
    [
        (None, 10),
        (100, None),
        (-1, 0),
        (100, -1),
        (100, 101),
    ],
)
async def test_get_coupon_stock_invalid_data(
    total_quantity,
    issued_quantity,
):
    client = MySQLReadOnlyClient(
        host="localhost",
        port=3306,
        user="test",
        password="test",
        database="test",
    )

    client.execute_query = AsyncMock(
        return_value=[
            {
                "id": 1,
                "template_no": "T202601",
                "name": "测试优惠券",
                "total_quantity": total_quantity,
                "issued_quantity": issued_quantity,
                "status": 1,
            }
        ]
    )

    with pytest.raises(MySQLAdapterError):
        await client.get_coupon_stock("T202601")


@pytest.mark.asyncio
async def test_count_user_coupons_by_status_and_computed_fields():
    client = MySQLReadOnlyClient("localhost", 3306, "test", "test", "test")
    client.execute_query = AsyncMock(
        return_value=[
            {"status": 0, "cnt": Decimal("12")},
            {"status": 1, "cnt": 8},
            {"status": 9, "cnt": 2},
        ]
    )

    stats = await client.count_user_coupons_by_status(1)

    assert stats.template_id == 1
    assert stats.unused_count == 12
    assert stats.locked_count == 8
    assert stats.other_status_count == 2
    assert stats.total_count == 22
    dumped = stats.model_dump()
    assert dumped["total_count"] == 22
    assert dumped["unused_count"] == 12


@pytest.mark.asyncio
async def test_count_user_coupons_by_status_empty():
    client = MySQLReadOnlyClient("localhost", 3306, "test", "test", "test")
    client.execute_query = AsyncMock(return_value=[])

    stats = await client.count_user_coupons_by_status(1)

    assert stats.total_count == 0
    assert stats.unused_count == 0
    assert stats.locked_count == 0


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "bad_rows",
    [
        [{"status": None, "cnt": 1}],
        [{"status": 0, "cnt": None}],
        [{"status": 0, "cnt": -1}],
    ],
)
async def test_count_user_coupons_by_status_invalid_data(bad_rows):
    client = MySQLReadOnlyClient("localhost", 3306, "test", "test", "test")
    client.execute_query = AsyncMock(return_value=bad_rows)

    with pytest.raises(MySQLAdapterError):
        await client.count_user_coupons_by_status(1)


@pytest.mark.asyncio
async def test_list_zombie_locked_coupons_truncates_and_marks_has_more():
    client = MySQLReadOnlyClient("localhost", 3306, "test", "test", "test")
    client.execute_query = AsyncMock(
        return_value=[
            {"coupon_no": f"C{i}", "order_no": f"O{i}", "order_status": "CANCELLED"}
            for i in range(21)
        ]
    )

    batch = await client.list_zombie_locked_coupons(1)

    assert batch.has_more is True
    assert len(batch.items) == 20
    assert isinstance(batch.items[0], ZombieLockedCouponItem)
    assert batch.items[0].coupon_no == "C0"


@pytest.mark.asyncio
async def test_list_unlocked_active_and_expired_orders():
    client = MySQLReadOnlyClient("localhost", 3306, "test", "test", "test")
    client.execute_query = AsyncMock(
        return_value=[
            {
                "order_no": "O100",
                "coupon_no": "C100",
                "order_status": "PAID",
                "coupon_status": 0,
            }
        ]
    )

    unlocked = await client.list_unlocked_active_order_coupons(1)
    assert unlocked.has_more is False
    assert len(unlocked.items) == 1
    assert isinstance(unlocked.items[0], UnlockedActiveOrderItem)

    client.execute_query = AsyncMock(
        return_value=[
            {
                "order_no": "O200",
                "coupon_no": "C200",
                "expire_time": datetime(2026, 12, 1, 12, 0, 0),
            }
        ]
    )

    expired = await client.list_expired_created_orders(1)
    assert expired.has_more is False
    assert len(expired.items) == 1
    assert isinstance(expired.items[0], ExpiredCreatedOrderItem)


if __name__ == "__main__":
    asyncio.run(main())
