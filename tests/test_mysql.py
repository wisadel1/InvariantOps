
import asyncio

from app.adapters.mysql.client import MySQLReadOnlyClient
from app.config import settings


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

    finally:
        await client.close()
        print("MySQL connection closed")


if __name__ == "__main__":
    asyncio.run(main())
