from contextlib import asynccontextmanager

from fastapi import FastAPI

from app.adapters.redis.client import RedisReadOnlyClient
from app.config import settings
from app.schemas.request import ChatRequest
from app.adapters.mysql.client import MySQLReadOnlyClient

@asynccontextmanager
async def lifespan(app: FastAPI):
	redis_client = RedisReadOnlyClient(settings.redis_url)
	
	mysql_client = MySQLReadOnlyClient(
		host = settings.mysql_host,
		port = settings.mysql_port,
		user = settings.mysql_user,
		password = settings.mysql_password,
		database = settings.mysql_database,
	)
	
	try:
		await mysql_client.connect()
		
		app.state.mysql_client = mysql_client
		app.state.redis_client = redis_client
		yield
	finally:
		await mysql_client.close()
		await redis_client.close()
	
app = FastAPI(
	title = "InvariantOps",
	description = "Business Invariant Diagnosis Agent",
	version = "0.2.0",
	lifespan = lifespan
)
@app.get("/health/mysql")
async def mysql_health_check():
	try:
		result = await app.state.mysql_client.ping()
		return {
			"status": "ok",
			"result": result
		}
	except Exception as exc:
		return {
			"status": "ok",
			"result": str(exc)
		}

@app.get("/health/redis")
async def redis_health_check():
	try:
		result = await app.state.redis_client.ping()
		return {
			"status": "ok",
			"result": result
		}
	except Exception as exc:
		return {
			"status": "error",
			"message": str(exc)
		}

@app.get("/health")
def health_check():
	return{
		"status": "ok",
		"message": "InvariantOps is running"
	}

@app.post("/chat")
def chat(request: ChatRequest):
	return {
		"user_id": request.user_id,
		"session_id": request.session_id,
		"message": request.message,
		"status": "received"
	}
