from contextlib import asynccontextmanager

from fastapi import FastAPI, Request

from app.adapters.redis.client import RedisReadOnlyClient
from app.agent.runner import AgentRunner
from app.config import settings
from app.harness.registry import ToolRegistry
from app.harness.runner import HarnessRunner
from app.llm.client import LLMClient
from app.schemas.request import ChatRequest
from app.adapters.mysql.client import MySQLReadOnlyClient
from app.services.stock_comparison_service import StockComparisonService
from app.services.stock_diagnosis_service import StockDiagnosisService
from app.services.stock_snapshot_service import StockSnapshotService
from app.services.stock_stability_checker import StockStabilityChecker
from app.tools.register import register_stock_tools
from app.tools.schemas import DIAGNOSE_STOCK_TOOL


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
	stock_snapshot_service = StockSnapshotService(mysql_client, redis_client)
	stock_comparison_service = StockComparisonService()
	stock_stability_checker = StockStabilityChecker()
	stock_diagnosis_service = StockDiagnosisService(stock_snapshot_service, stock_comparison_service, stock_stability_checker)
	tool_registry = ToolRegistry()
	register_stock_tools(tool_registry, stock_diagnosis_service)
	harness_runner = HarnessRunner(tool_registry)
	llm = LLMClient()
	agent_runner = AgentRunner(llm, harness_runner, tools = [DIAGNOSE_STOCK_TOOL])
	
	
	try:
		await mysql_client.connect()
		app.state.agent_runner = agent_runner
		app.state.mysql_client = mysql_client
		app.state.redis_client = redis_client
		yield
	finally:
		await mysql_client.close()
		await redis_client.close()
		llm.close()
	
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
async def chat(request: ChatRequest, raw_request: Request):
	task = await raw_request.app.state.agent_runner.run(request.message)
	task_result = task.result if isinstance(task.result, dict) else {}
	return {
		"user_id": request.user_id,
		"session_id": request.session_id,
		"task_id": str(task.task_id),
		"status": task.status.value,
		"answer": task_result.get("answer") or task.error_message or "任务未能返回结果",
		"stop_reason": task_result.get("stop_reason"),
		"turns": task_result.get("turns"),
		"tool_call_count": task.tool_call_count,
		"traces": [trace.model_dump(mode = "json") for trace in task.traces]
	}
