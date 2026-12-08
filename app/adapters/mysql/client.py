import asyncio
import re

import aiomysql
from aiomysql import DictCursor
from unicodedata import normalize



class MySQLAdapterError(Exception):
	"""MYSQL 数据访问异常"""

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
				async with conn.cursor() as cursor:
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