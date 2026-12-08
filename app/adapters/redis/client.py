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
		try:
			return await self._client.get(key)
		except RedisError as exc:
			raise RedisAdapterError(
				f"Redis 读取失败：{key}"
			) from exc
	
	async def ttl(self, key: str) -> int:
		try:
			return await self._client.ttl(key)
		except RedisError as exc:
			raise RedisAdapterError(
				f"Redis TTL 查询失败：{key}"
			) from exc
		
	async def close(self) -> None:
		await self._client.aclose()