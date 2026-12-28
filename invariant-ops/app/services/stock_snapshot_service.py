from datetime import datetime, timezone

from app.adapters.mysql.client import MySQLReadOnlyClient
from app.adapters.redis.client import RedisReadOnlyClient
from app.schemas.stock import StockSnapshot, RedisStockSnapshot


class StockSnapshotService:
	"""负责采集MYSQL和REDIS中优惠券库存快照"""
	
	def __init__(
		self,
		mysql_client: MySQLReadOnlyClient,
		redis_client: RedisReadOnlyClient,
	):
		self.mysql_client = mysql_client
		self.redis_client = redis_client
		
	async def collect(self, template_no: str) -> StockSnapshot | None:
		"""
		根据优惠券模板编号采集两侧库存数据
		:param template_no:
		:return: 不存在时返回None
		"""
		mysql_stock = await self.mysql_client.get_coupon_stock(
			template_no
		)
		if mysql_stock is None:
			return None
		mysql_collected_at = datetime.now(timezone.utc)
		
		
		template_id = mysql_stock.template_id
		redis_key = f"coupon:stock:{template_id}"
		
		redis_remaining = await self.redis_client.get_stock(redis_key)
		redis_ttl = await self.redis_client.ttl(redis_key)
		redis_collected_at = datetime.now(timezone.utc)
		
		return StockSnapshot(
			template_no = template_no,
			mysql = mysql_stock,
			redis = RedisStockSnapshot(
				key = redis_key,
				remaining_quantity = redis_remaining,
				ttl = redis_ttl
			),
			mysql_collected_at = mysql_collected_at,
			redis_collected_at = redis_collected_at,
		)
		
		
		
		