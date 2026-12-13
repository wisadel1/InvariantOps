
import asyncio
from app.config import settings
from unittest.mock import AsyncMock

import pytest

from app.adapters.mysql.client import (
    MySQLReadOnlyClient,
    MySQLAdapterError,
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

if __name__ == "__main__":
    asyncio.run(main())
