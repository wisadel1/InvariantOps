from pydantic import BaseModel, Field
from datetime import datetime, timezone

class MySQLStockSnapshot(BaseModel):
	"""MySQL 中的优惠券快照"""
	template_id: int = Field(gt = 0)
	total_quantity: int = Field(ge = 0)
	issued_quantity: int = Field(ge = 0)
	remaining_quantity: int = Field(ge = 0)
	status: int

class RedisStockSnapshot(BaseModel):
	"""Redis 中的优惠券库存快照"""
	key: str
	remaining_quantity: int | None = Field(default = None, ge = 0)
	ttl: int | None = None
	
class StockSnapshot(BaseModel):
	"""统一库存快照"""
	template_no: str
	mysql: MySQLStockSnapshot
	redis: RedisStockSnapshot
	
	mysql_collected_at: datetime
	redis_collected_at: datetime
	
	collected_at: datetime = Field(
		default_factory = lambda : datetime.now(timezone.utc)
	)