from contextlib import asynccontextmanager
import hmac
from uuid import uuid4

from fastapi import Depends, FastAPI, Header, HTTPException, Query, Request, status
from fastapi.responses import JSONResponse

from app.agent.checkpointer import SqliteCheckpointerManager
from app.agent.graph import build_diagnosis_graph
from app.claim_knowledge import release_context
from app.agent.runner import AgentRunner
from app.api.routes.cases import router as cases_router
from app.api.routes.investigations import (
    require_external_api_key,
    router as investigations_router,
    validate_optional_trace_id,
)
from app.clients.campus_coupon import CampusCouponClient, CampusCouponError
from app.clients.campus_coupon.schemas import InvariantVerificationDTO
from app.config import settings
from app.harness.context import SAFE_TRACE_ID_PATTERN
from app.harness.registry import ToolRegistry
from app.harness.runner import HarnessRunner
from app.invariants.registry import create_default_invariant_registry
from app.llm.client import LLMClient
from app.llm.factory import LLMConfigError, create_chat_model
from app.schemas.alert import (
    AlertWebhookRequest,
    IncidentListResponse,
    IncidentRecord,
)
from app.schemas.invariant import InvariantVerificationReport
from app.schemas.report import DiagnosisChatResponse, ToolOutputRecord
from app.schemas.request import ChatRequest
from app.services.alert_incident_service import AlertIncidentService
from app.services.diagnosis_service import DiagnosisService
from app.services.history_service import HistoryService
from app.services.incident_store import SQLiteIncidentStore
from app.services.java_verification_adapter import (
    JavaInvariantVerificationAdapter,
    dto_to_verification_report,
)
from app.services.report_service import ReportService
from app.tools.http_register import register_http_diagnosis_tools
from app.tools.http_schemas import HTTP_DIAGNOSIS_TOOLS


def _build_campus_coupon_client() -> CampusCouponClient:
    return CampusCouponClient(
        base_url=settings.java_api_base_url,
        api_key=settings.java_agent_api_key,
        timeout=settings.java_api_default_timeout_seconds,
        verify_timeout=settings.java_api_verify_timeout_seconds,
        post_timeout=settings.java_api_post_timeout_seconds,
        max_response_bytes=settings.java_api_max_response_bytes,
        max_get_retries=settings.java_api_get_max_retries,
    )


def _create_optional_llm_client() -> LLMClient | None:
    if not settings.gemini_api_key:
        return None
    return LLMClient()


def _create_optional_chat_model():
    try:
        return create_chat_model(settings)
    except (LLMConfigError, Exception):
        return None


@asynccontextmanager
async def lifespan(app: FastAPI):
    campus_coupon_client: CampusCouponClient | None = None
    llm: LLMClient | None = None
    incident_store: SQLiteIncidentStore | None = None
    history_service: HistoryService | None = None
    checkpointer_manager: SqliteCheckpointerManager | None = None

    try:
        campus_coupon_client = _build_campus_coupon_client()
        invariant_registry = create_default_invariant_registry()
        tool_registry = ToolRegistry()
        register_http_diagnosis_tools(
            tool_registry,
            campus_coupon_client,
            invariant_registry,
        )
        harness_runner = HarnessRunner(tool_registry)
        verification_service = JavaInvariantVerificationAdapter(campus_coupon_client)
        llm = _create_optional_llm_client()
        agent_runner = (
            AgentRunner(llm, harness_runner, tools=HTTP_DIAGNOSIS_TOOLS)
            if llm is not None
            else None
        )
        chat_model = _create_optional_chat_model()

        incident_store = SQLiteIncidentStore(settings.incident_db_path)
        history_service = HistoryService(settings.incident_db_path)
        checkpointer_manager = SqliteCheckpointerManager(settings.checkpoint_db_path)
        checkpointer = await checkpointer_manager.open()
        report_service = ReportService(
            redact_secrets=(
                settings.java_agent_api_key,
                settings.invariantops_api_key or "",
                settings.alert_webhook_token or "",
            )
        )
        diagnosis_graph = build_diagnosis_graph(
            claim_facts=release_context(),
            harness_runner=harness_runner,
            chat_model=chat_model,
            checkpointer=checkpointer,
            campus_coupon_client=campus_coupon_client,
            report_service=report_service,
            incident_store=incident_store,
            history_service=history_service,
        )
        diagnosis_service = DiagnosisService(
            diagnosis_graph,
            campus_coupon_client=campus_coupon_client,
            incident_store=incident_store,
        )
        alert_incident_service = AlertIncidentService(
            verification_service,
            cooldown_seconds=settings.alert_cooldown_seconds,
            store=incident_store,
            diagnosis_service=diagnosis_service,
        )

        app.state.campus_coupon_client = campus_coupon_client
        app.state.tool_registry = tool_registry
        app.state.harness_runner = harness_runner
        app.state.agent_runner = agent_runner
        app.state.invariant_verification_service = verification_service
        app.state.diagnosis_graph = diagnosis_graph
        app.state.diagnosis_service = diagnosis_service
        app.state.report_service = report_service
        app.state.alert_incident_service = alert_incident_service
        app.state.incident_store = incident_store
        app.state.history_service = history_service
        app.state.checkpointer_manager = checkpointer_manager
        yield
    finally:
        if checkpointer_manager is not None:
            await checkpointer_manager.close()
        if history_service is not None:
            history_service.close()
        if incident_store is not None:
            incident_store.close()
        if campus_coupon_client is not None:
            await campus_coupon_client.close()
        if llm is not None:
            llm.close()


app = FastAPI(
    title="InvariantOps",
    description="Business Invariant Diagnosis Agent",
    version="0.4.0",
    lifespan=lifespan,
)

app.include_router(investigations_router)
app.include_router(cases_router)


@app.get("/health")
def health_check():
    return {
        "status": "ok",
        "message": "InvariantOps is running",
    }


@app.get("/health/java")
async def java_health_check(
    raw_request: Request,
    x_trace_id: str | None = Header(default=None, alias="X-Trace-Id"),
):
    """COND-03 / M0-REV-002: probe Java via CampusCouponClient (carries X-Agent-Api-Key) and expose Redis outage."""
    trace_id = (
        x_trace_id
        if x_trace_id and SAFE_TRACE_ID_PATTERN.fullmatch(x_trace_id)
        else f"health-{uuid4().hex[:12]}"
    )
    try:
        java_health = await raw_request.app.state.campus_coupon_client.health(
            trace_id=trace_id
        )
    except CampusCouponError as exc:
        return JSONResponse(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            content={
                "status": "error",
                "message": str(exc),
                "trace_id": exc.trace_id or trace_id,
            },
        )

    payload = java_health.model_dump(by_alias=True)
    healthy = java_health.mysql == "ok" and java_health.redis == "ok"
    return JSONResponse(
        status_code=status.HTTP_200_OK if healthy else status.HTTP_503_SERVICE_UNAVAILABLE,
        content={
            "status": "ok" if healthy else "error",
            "java": payload,
        },
    )


@app.post("/chat", response_model=DiagnosisChatResponse)
async def chat(request: ChatRequest, raw_request: Request) -> DiagnosisChatResponse:
    agent_runner = raw_request.app.state.agent_runner
    if agent_runner is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="LLM 未配置，无法执行 /chat 诊断",
        )
    task = await agent_runner.run(request.message)
    task_result = task.result if isinstance(task.result, dict) else {}
    raw_verification = task_result.get("verification_report")
    if isinstance(raw_verification, dict):
        if "overall_status" in raw_verification or "overallStatus" in raw_verification:
            verification = dto_to_verification_report(
                InvariantVerificationDTO.model_validate(raw_verification)
            )
        else:
            verification = InvariantVerificationReport.model_validate(raw_verification)
    else:
        verification = None
    raw_outputs = task_result.get("tool_outputs") or []
    tool_outputs = [
        ToolOutputRecord.model_validate(item)
        for item in raw_outputs
        if isinstance(item, dict)
    ]
    return DiagnosisChatResponse(
        user_id=request.user_id,
        session_id=request.session_id,
        task_id=str(task.task_id),
        status=task.status.value,
        answer=task_result.get("answer") or task.error_message or "任务未能返回结果",
        stop_reason=task_result.get("stop_reason"),
        turns=task_result.get("turns"),
        tool_call_count=task.tool_call_count,
        verification=verification,
        tool_outputs=tool_outputs,
        traces=task.traces,
    )


def _require_alert_api_key(
    x_agent_api_key: str | None = Header(default=None, alias="X-Agent-Api-Key"),
) -> None:
    expected = (settings.alert_webhook_token or settings.java_agent_api_key or "").strip()
    external_key = (settings.invariantops_api_key or "").strip()
    if not expected or x_agent_api_key is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="未授权访问告警接口",
        )
    if external_key and hmac.compare_digest(
        expected.encode("utf-8"), external_key.encode("utf-8")
    ):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="ALERT_WEBHOOK_TOKEN / JAVA_AGENT_API_KEY 不得与 INVARIANTOPS_API_KEY 相同",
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
    validated_trace_id = validate_optional_trace_id(x_trace_id)
    return await raw_request.app.state.alert_incident_service.handle_alert(
        payload,
        trace_id=validated_trace_id,
    )


@app.get("/alerts/incidents", response_model=IncidentListResponse)
def list_alert_incidents(
    raw_request: Request,
    template_no: str | None = Query(default=None),
    limit: int = Query(default=20, ge=1, le=100),
    _: None = Depends(require_external_api_key),
) -> IncidentListResponse:
    return raw_request.app.state.alert_incident_service.list_incidents(
        template_no=template_no,
        limit=limit,
    )


@app.get("/alerts/incidents/{incident_id}", response_model=IncidentRecord)
def get_alert_incident(
    incident_id: str,
    raw_request: Request,
    _: None = Depends(require_external_api_key),
) -> IncidentRecord:
    record = raw_request.app.state.alert_incident_service.get_incident(incident_id)
    if record is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"未找到告警工单：{incident_id}",
        )
    return record
