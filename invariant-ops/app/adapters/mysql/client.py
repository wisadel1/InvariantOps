import asyncio
import re

import aiomysql
from aiomysql import DictCursor

from app.schemas.coupon_audit import (
	AnomalySampleBatch,
	ExpiredCreatedOrderItem,
	T,
	UnlockedActiveOrderItem,
	UserCouponStats,
	ZombieLockedCouponItem,
)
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
	"count_user_coupons_by_status": {
		"sql": """
			SELECT status, COUNT(*) AS cnt FROM user_coupon
			WHERE template_id = %s
			GROUP BY status
		""",
		"max_rows": 10,
		"required_params": 1,
	},
	"find_zombie_locked_coupons": {
		"sql": """
			SELECT uc.coupon_no, uc.order_no, o.status AS order_status
			FROM user_coupon uc
			LEFT JOIN orders o ON uc.order_no = o.order_no
			WHERE uc.template_id = %s
			AND uc.status = 1 AND (o.id IS NULL OR o.status = 'CANCELLED')
			LIMIT 21
		""",
		"max_rows": 21,
		"required_params": 1,
	},
	"find_unlocked_active_coupons": {
		"sql": """
			SELECT o.order_no, o.coupon_no, o.status AS order_status, uc.status AS coupon_status
			FROM orders o
			LEFT JOIN user_coupon uc ON o.coupon_no = uc.coupon_no
			WHERE o.template_id = %s
			  AND o.status IN ('CREATED', 'PAID')
			  AND (uc.id IS NULL OR uc.status != 1 OR uc.order_no IS NULL OR uc.order_no != o.order_no)
			LIMIT 21
		""",
		"max_rows": 21,
		"required_params": 1,
	},
	"find_expired_created_orders": {
		"sql": """
			SELECT order_no, coupon_no, expire_time
			FROM orders
			WHERE template_id = %s
			  AND status = 'CREATED'
			  AND expire_time < NOW()
			LIMIT 21
		""",
		"max_rows": 21,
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
		
	async def count_user_coupons_by_status(self, template_id: int) -> UserCouponStats:
		if template_id <= 0:
			raise MySQLAdapterError("template_id必须大于0")
		rows = await self.execute_query("count_user_coupons_by_status", (template_id,))
		count_by_status: dict[int, int] = {}
		for row in rows:
			status = row["status"]
			cnt = row["cnt"]
			if status is None or cnt is None or cnt < 0:
				raise MySQLAdapterError("数据库返回结果异常")
			count_by_status[int(status)] = int(cnt)
		return UserCouponStats(template_id = template_id, counts_by_status = count_by_status)
	
	async def list_zombie_locked_coupons(
		self,
		template_id: int,
	) -> AnomalySampleBatch[ZombieLockedCouponItem]:
		"""查询已占用但关联订单已取消或缺失的僵尸券样本"""
		return await self._fetch_sample_batch(
			"find_zombie_locked_coupons",
			template_id,
			ZombieLockedCouponItem,
		)

	async def list_unlocked_active_order_coupons(
		self,
		template_id: int,
	) -> AnomalySampleBatch[UnlockedActiveOrderItem]:
		"""查询有效订单但关联券未锁定的异常样本"""
		return await self._fetch_sample_batch(
			"find_unlocked_active_coupons",
			template_id,
			UnlockedActiveOrderItem,
		)

	async def list_expired_created_orders(
		self,
		template_id: int,
	) -> AnomalySampleBatch[ExpiredCreatedOrderItem]:
		"""查询已超时但仍处于 CREATED 状态的订单样本"""
		return await self._fetch_sample_batch(
			"find_expired_created_orders",
			template_id,
			ExpiredCreatedOrderItem,
		)

	async def _fetch_sample_batch(self, query_name: str, template_id: int,
	                        item_model: type[T], limit: int = 20) -> AnomalySampleBatch[T]:
		if template_id <= 0:
			raise MySQLAdapterError("template_id 必须大于 0")
		rows = await self.execute_query(query_name, (template_id,))
		has_more = len(rows) > limit
		items = [item_model.model_validate(row) for row in rows[:limit]]
		return AnomalySampleBatch(items = items, has_more = has_more)
	
	async def close(self):
		"""关闭连接池"""
		if self._pool is not None:
			self._pool.close()
			await self._pool.wait_closed()
			self._pool = None