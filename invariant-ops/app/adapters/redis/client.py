import re

from redis import RedisError
from redis.asyncio import Redis



class RedisAdapterError(Exception):
	"""Redis 数据访问异常"""

class RedisReadOnlyClient:
	def __init__(self, redis_url: str):
		self._client = Redis.from_url(
			redis_url,
			decode_responses = True,
			socket_connect_timeout = 3,
			socket_timeout = 5,
			health_check_interval = 30,
		)
	async def ping(self) -> bool:
		try:
			return await self._client.ping()
		except RedisError as exc:
			raise RedisAdapterError("Redis 连接失败") from exc
	
	async def get(self, key: str) -> str | None:
		self._validate_stock_key(key)
		try:
			return await self._client.get(key)
		except RedisError as exc:
			raise RedisAdapterError(
				f"Redis 读取失败：{key}"
			) from exc
	
	async def get_stock(self, key: str) -> int | None:
		"""
		获取并校验优惠券库存
		:param key: 优惠券库存 Redis Key
		:return: 非负整数库存，不存在时返回 None
		"""
		raw_value = await self.get(key)
		if raw_value is None:
			return None
		if not isinstance(raw_value, str) or not re.fullmatch(
			r"(0|[1-9]\d*)", raw_value
		):
			raise RedisAdapterError("库存值不是合法的非负整数")
		
		return int(raw_value)
	
	
	async def ttl(self, key: str) -> int:
		self._validate_stock_key(key)
		try:
			return await self._client.ttl(key)
		except RedisError as exc:
			raise RedisAdapterError(
				f"Redis TTL 查询失败：{key}"
			) from exc
		
	@staticmethod
	def _validate_stock_key(key: str):
		"""只允许访问优惠券库存"""
		if not isinstance(key, str):
			raise RedisAdapterError("Redis key 必须是字符串")
		if not re.fullmatch(r"coupon:stock:(?:\d+|T\d+)", key):
			raise RedisAdapterError(f"不允许访问该 Redis Key：{key}")
			
		
	async def close(self) -> None:
		await self._client.aclose()