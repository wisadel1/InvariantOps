import asyncio
import re

import aiomysql
from aiomysql import DictCursor

from app.schemas.stock import MySQLStockSnapshot


class MySQLAdapterError(Exception):
	"""MYSQL 数据访问异常"""
	
QUERY_REGISTRY = {
	"list_coupon_templates": {
		"sql": """
			SELECT
				id,
				template_no,
				name,
				total_quantity,
				issued_quantity,
				status
			FROM coupon_template
			ORDER BY id DESC
		""",
		"max_rows": 100,
	},
	"get_coupon_template": {
		"sql": """
			SELECT
				id,
				template_no,
				name,
				total_quantity,
				issued_quantity,
				status
			FROM coupon_template
			WHERE template_no = %s
			LIMIT 1
		""",
		"max_rows": 1,
		"required_params": 1,
	},
}

class MySQLReadOnlyClient:
	def __init__(
		self,
		host: str,
		port: int,
		user: str,
		password: str,
		database: str,
	):
		self._config = {
			"host": host,
			"port": port,
			"user": user,
			"password": password,
			"db": database,
			"minsize": 1,
			"maxsize": 5,
			"autocommit": True,
			"connect_timeout": 3,
		}
		self._pool = None
		
	async def execute_query(
		self,
		query_name: str,
		params = None,
	):
		"""仅允许执行注册表中的查询"""
		query_config = QUERY_REGISTRY.get(query_name)
		
		if query_config is None:
			raise MySQLAdapterError(
				f"不允许执行的查询类型：{query_name}"
			)
		
		params = params or ()
		
		required_params = query_config.get("required_params", 0)
		
		if len(params) != required_params:
			raise MySQLAdapterError("查询参数数量不正确")
		
		return await self.fetch_all(
			sql = query_config["sql"],
			params = params,
			max_rows = query_config["max_rows"],
		)
		
	async def get_coupon_stock(self, template_no: str) -> MySQLStockSnapshot | None:
		"""
		获取指定优惠券模板的数据库库存信息
		:param template_no: 指定的模板编号
		"""
		rows = await self.execute_query(
			"get_coupon_template",
			(template_no,)
		)
		
		if not rows:
			return None
		
		template = rows[0]
		
		total_quantity = template["total_quantity"]
		issued_quantity = template["issued_quantity"]
		
		if total_quantity is None or issued_quantity is None:
			raise MySQLAdapterError("优惠券库存字段为空")
		
		if total_quantity < 0 or issued_quantity < 0:
			raise MySQLAdapterError("优惠券库存字段不能为负")
		if issued_quantity > total_quantity:
			raise MySQLAdapterError("已发放数量超过总发行数")
		return MySQLStockSnapshot(
            template_id=template["id"],
            total_quantity=total_quantity,
            issued_quantity=issued_quantity,
            remaining_quantity=total_quantity - issued_quantity,
            status=template["status"],
		)
	
	async def connect(self):
		"""创建 MySQL 连接池"""
		try:
			self._pool = await aiomysql.create_pool(**self._config)
		except Exception as exc:
			raise MySQLAdapterError("MySQL 连接失败") from exc
		
	async def ping(self) -> bool:
		"""检查数据库连接"""
		if self._pool is None:
			raise MySQLAdapterError("MySQL 连接池尚未初始化")
		try:
			async with self._pool.acquire() as conn:
				async with conn.cursor() as cursor:
					await cursor.execute("SELECT 1")
					result = await cursor.fetchone()
					return result[0] == 1
		except Exception as exc:
			raise MySQLAdapterError("MySQL 健康检查失败") from exc
		
	async def fetch_all(self, sql: str, params = None, max_rows: int = 1000):
		"""执行查询，并限制最大返回数"""
		if self._pool is None:
			raise MySQLAdapterError("MySQL 连接池尚未初始化")
		if not 1 <= max_rows <= 1000:
			raise ValueError("max_rows 必须在 1 到 1000 之间")
		
		# 仅允许以 select 开头的单条 SQL
		normalized_sql = sql.strip()
		if not re.match(r"^SELECT\b", normalized_sql, re.IGNORECASE):
			raise MySQLAdapterError("只允许 SELECT 查询")
		if ";" in normalized_sql:
			raise MySQLAdapterError("不允许执行多条 SQL")
		
		try:
			async with self._pool.acquire() as conn:
				async with conn.cursor(DictCursor) as cursor:
					await asyncio.wait_for(
						cursor.execute(sql, params),
						timeout = 5
					)
					
					rows = await asyncio.wait_for(
						cursor.fetchmany(max_rows + 1),
						timeout = 5
					)
				
					if len(rows) > max_rows:
						raise MySQLAdapterError(
							f"查询结果超过最大行数限制：{max_rows}"
						)
					
					return rows
		except MySQLAdapterError:
			raise
		except Exception as exc:
			raise MySQLAdapterError("MySQL 查询失败") from exc
	
	async def close(self):
		"""关闭连接池"""
		if self._pool is not None:
			self._pool.close()
			await self._pool.wait_closed()
			self._pool = None