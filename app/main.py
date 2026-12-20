from contextlib import asynccontextmanager
import hmac

from fastapi import Depends, FastAPI, Header, HTTPException, Query, Request, status

from app.adapters.redis.client import RedisReadOnlyClient
from app.agent.runner import AgentRunner
from app.config import settings
from app.harness.registry import ToolRegistry
from app.harness.runner import HarnessRunner
from app.invariants.registry import create_default_invariant_registry
from app.llm.client import LLMClient
from app.schemas.alert import (
	AlertWebhookRequest,
	IncidentListResponse,
	IncidentRecord,
)
from app.schemas.invariant import InvariantVerificationReport
from app.schemas.report import DiagnosisChatResponse, ToolOutputRecord
from app.schemas.request import ChatRequest
from app.adapters.mysql.client import MySQLReadOnlyClient
from app.services.alert_incident_service import AlertIncidentService
from app.services.coupon_audit_service import CouponAuditService
from app.services.incident_store import SQLiteIncidentStore
from app.services.invariant_verification_service import (
	InvariantVerificationService,
)
from app.services.stock_comparison_service import StockComparisonService
from app.services.stock_diagnosis_service import StockDiagnosisService
from app.services.stock_snapshot_service import StockSnapshotService
from app.services.stock_stability_checker import StockStabilityChecker
from app.tools.register import (
	register_coupon_audit_tools,
	register_invariant_tools,
	register_stock_tools,
)
from app.tools.schemas import DIAGNOSIS_TOOLS
from app.verifiers.coupon_verifier import CouponInvariantVerifier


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
	coupon_audit_service = CouponAuditService(mysql_client)
	invariant_registry = create_default_invariant_registry()
	coupon_verifier = CouponInvariantVerifier(invariant_registry)
	invariant_verification_service = InvariantVerificationService(
		stock_diagnosis_service,
		coupon_audit_service,
		coupon_verifier,
	)
	tool_registry = ToolRegistry()
	register_stock_tools(tool_registry, stock_diagnosis_service)
	register_coupon_audit_tools(tool_registry, coupon_audit_service)
	register_invariant_tools(
		tool_registry,
		invariant_registry,
		invariant_verification_service,
	)
	harness_runner = HarnessRunner(tool_registry)
	llm = LLMClient()
	agent_runner = AgentRunner(llm, harness_runner, tools = DIAGNOSIS_TOOLS)
	incident_store = SQLiteIncidentStore(settings.incident_db_path)
	alert_incident_service = AlertIncidentService(
		invariant_verification_service,
		cooldown_seconds = settings.alert_cooldown_seconds,
		store = incident_store,
	)
	
	
	try:
		await mysql_client.connect()
		app.state.agent_runner = agent_runner
		app.state.invariant_verification_service = invariant_verification_service
		app.state.alert_incident_service = alert_incident_service
		app.state.incident_store = incident_store
		app.state.mysql_client = mysql_client
		app.state.redis_client = redis_client
		yield
	finally:
		incident_store.close()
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

@app.post("/chat", response_model = DiagnosisChatResponse)
async def chat(request: ChatRequest, raw_request: Request) -> DiagnosisChatResponse:
	task = await raw_request.app.state.agent_runner.run(request.message)
	task_result = task.result if isinstance(task.result, dict) else {}
	raw_verification = task_result.get("verification_report")
	verification = (
		InvariantVerificationReport.model_validate(raw_verification)
		if isinstance(raw_verification, dict)
		else None
	)
	raw_outputs = task_result.get("tool_outputs") or []
	tool_outputs = [
		ToolOutputRecord.model_validate(item)
		for item in raw_outputs
		if isinstance(item, dict)
	]
	return DiagnosisChatResponse(
		user_id = request.user_id,
		session_id = request.session_id,
		task_id = str(task.task_id),
		status = task.status.value,
		answer = task_result.get("answer") or task.error_message or "任务未能返回结果",
		stop_reason = task_result.get("stop_reason"),
		turns = task_result.get("turns"),
		tool_call_count = task.tool_call_count,
		verification = verification,
		tool_outputs = tool_outputs,
		traces = task.traces,
	)


def _require_alert_api_key(
	x_agent_api_key: str | None = Header(default=None, alias="X-Agent-Api-Key"),
) -> None:
	expected = (settings.alert_webhook_token or settings.java_agent_api_key or "").strip()
	if not expected or x_agent_api_key is None:
		raise HTTPException(
			status_code=status.HTTP_401_UNAUTHORIZED,
			detail="未授权访问告警接口",
		)
	if not hmac.compare_digest(expected.encode("utf-8"), x_agent_api_key.encode("utf-8")):
		raise HTTPException(
			status_code=status.HTTP_401_UNAUTHORIZED,
			detail="未授权访问告警接口",
		)


@app.post("/alerts/webhook", response_model=IncidentRecord)
async def receive_alert_webhook(
	payload: AlertWebhookRequest,
	raw_request: Request,
	x_trace_id: str | None = Header(default=None, alias="X-Trace-Id"),
	_: None = Depends(_require_alert_api_key),
) -> IncidentRecord:
	return await raw_request.app.state.alert_incident_service.handle_alert(
		payload,
		trace_id=x_trace_id,
	)


@app.get("/alerts/incidents", response_model=IncidentListResponse)
def list_alert_incidents(
	raw_request: Request,
	template_no: str | None = Query(default=None),
	limit: int = Query(default=20, ge=1, le=100),
	_: None = Depends(_require_alert_api_key),
) -> IncidentListResponse:
	return raw_request.app.state.alert_incident_service.list_incidents(
		template_no=template_no,
		limit=limit,
	)


@app.get("/alerts/incidents/{incident_id}", response_model=IncidentRecord)
def get_alert_incident(
	incident_id: str,
	raw_request: Request,
	_: None = Depends(_require_alert_api_key),
) -> IncidentRecord:
	record = raw_request.app.state.alert_incident_service.get_incident(incident_id)
	if record is None:
		raise HTTPException(
			status_code=status.HTTP_404_NOT_FOUND,
			detail=f"未找到告警工单：{incident_id}",
		)
	return record
