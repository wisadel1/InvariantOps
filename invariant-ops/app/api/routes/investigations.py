import hmac
from typing import Any, Literal

from fastapi import APIRouter, Depends, Header, HTTPException, Request, status
from pydantic import BaseModel, ConfigDict, Field
from pydantic.alias_generators import to_camel

from app.clients.campus_coupon import CampusCouponError
from app.config import settings
from app.harness.context import SAFE_TRACE_ID_PATTERN
from app.schemas.report import DiagnosisReport
from app.services.diagnosis_service import (
    DiagnosisConflictError,
    DiagnosisNotFoundError,
    derive_investigation_status,
)


InvestigationStatus = Literal[
    "RUNNING",
    "WAITING_FOR_HUMAN_REVIEW",
    "WAITING_FOR_HUMAN_EXECUTION",
    "COMPLETED",
]


class CamelDTO(BaseModel):
    model_config = ConfigDict(
        alias_generator=to_camel,
        populate_by_name=True,
    )


class CreateInvestigationRequest(CamelDTO):
    user_request: str = Field(min_length=1, max_length=2000)
    template_no: str | None = Field(default=None, max_length=64)


class ResumeInvestigationRequest(CamelDTO):
    model_config = ConfigDict(
        alias_generator=to_camel,
        populate_by_name=True,
        extra="ignore",
    )


class InvestigationResponse(CamelDTO):
    diagnosis_id: str
    trace_id: str
    reverify_trace_id: str | None = None
    template_no: str | None = None
    status: InvestigationStatus
    proposal_id: str | None = None
    proposal_hash: str | None = None
    proposal_status: str | None = None
    final_status: str | None = None
    report: DiagnosisReport | None = None
    updated_at: str


def require_external_api_key(
    x_api_key: str | None = Header(default=None, alias="X-Api-Key"),
) -> None:
    """Protect /investigations*, /alerts/incidents*, and /cases with independent X-Api-Key (api-spec.md §5.1).

    Fail-closed: rejects if INVARIANTOPS_API_KEY is empty OR equals JAVA_AGENT_API_KEY.
    """
    expected = (settings.invariantops_api_key or "").strip()
    java_key = (settings.java_agent_api_key or "").strip()
    if not expected:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="未配置独立外部接口密钥（INVARIANTOPS_API_KEY），拒绝访问",
        )
    if java_key and hmac.compare_digest(expected.encode("utf-8"), java_key.encode("utf-8")):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="INVARIANTOPS_API_KEY 不得与 JAVA_AGENT_API_KEY 相同",
        )
    if x_api_key is None or not hmac.compare_digest(
        expected.encode("utf-8"), x_api_key.encode("utf-8")
    ):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="未授权访问外部管理接口",
        )


def validate_optional_trace_id(x_trace_id: str | None) -> str | None:
    if x_trace_id is None:
        return None
    if not SAFE_TRACE_ID_PATTERN.fullmatch(x_trace_id):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="非法的 X-Trace-Id 格式（仅允许 1~64 位字母、数字、下划线或连字符）",
        )
    return x_trace_id


def _to_response(view: dict[str, Any]) -> InvestigationResponse:
    raw_report = view.get("report")
    report = DiagnosisReport.model_validate(raw_report) if isinstance(raw_report, dict) else None
    return InvestigationResponse(
        diagnosis_id=view["diagnosis_id"],
        trace_id=view["trace_id"],
        reverify_trace_id=view.get("reverify_trace_id"),
        template_no=view.get("template_no"),
        status=view["status"],
        proposal_id=view.get("proposal_id"),
        proposal_hash=view.get("proposal_hash"),
        proposal_status=view.get("proposal_status"),
        final_status=view.get("final_status"),
        report=report,
        updated_at=view["updated_at"],
    )


router = APIRouter(
    prefix="/investigations",
    tags=["investigations"],
    dependencies=[Depends(require_external_api_key)],
)


@router.post("", response_model=InvestigationResponse)
async def create_investigation(
    payload: CreateInvestigationRequest,
    raw_request: Request,
    x_trace_id: str | None = Header(default=None, alias="X-Trace-Id"),
) -> InvestigationResponse:
    validated_trace_id = validate_optional_trace_id(x_trace_id)
    service = raw_request.app.state.diagnosis_service
    values = await service.start_diagnosis(
        user_request=payload.user_request,
        template_no=payload.template_no,
        trace_id=validated_trace_id,
        trigger_source="MANUAL",
    )
    snapshot = await service.get_snapshot(values["diagnosis_id"])
    if snapshot is not None:
        inv_status = derive_investigation_status(snapshot, values)
        view = service.format_view(dict(snapshot.values), inv_status)
    else:
        view = service.format_view(values, "COMPLETED")
    return _to_response(view)


@router.get("/{diagnosis_id}", response_model=InvestigationResponse)
async def get_investigation(
    diagnosis_id: str,
    raw_request: Request,
) -> InvestigationResponse:
    service = raw_request.app.state.diagnosis_service
    view = await service.get_state(diagnosis_id)
    if view is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"未找到诊断任务：{diagnosis_id}",
        )
    return _to_response(view)


@router.post("/{diagnosis_id}/resume", response_model=InvestigationResponse)
async def resume_investigation(
    diagnosis_id: str,
    payload: ResumeInvestigationRequest,  # noqa: ARG001 - Java is authoritative source
    raw_request: Request,
    x_trace_id: str | None = Header(default=None, alias="X-Trace-Id"),
) -> InvestigationResponse:
    validated_trace_id = validate_optional_trace_id(x_trace_id)
    service = raw_request.app.state.diagnosis_service
    try:
        view = await service.resume_diagnosis(
            diagnosis_id, trace_id=validated_trace_id
        )
    except DiagnosisNotFoundError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=str(exc),
        ) from exc
    except DiagnosisConflictError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=str(exc),
        ) from exc
    except CampusCouponError as exc:
        status_code = (
            status.HTTP_503_SERVICE_UNAVAILABLE
            if exc.status_code in (None, 502, 503, 504)
            else exc.status_code
        )
        raise HTTPException(
            status_code=status_code,
            detail=f"读取 Java 提案权威状态失败：{exc}",
        ) from exc
    return _to_response(view)


@router.get("/{diagnosis_id}/report", response_model=DiagnosisReport)
async def get_investigation_report(
    diagnosis_id: str,
    raw_request: Request,
) -> DiagnosisReport:
    service = raw_request.app.state.diagnosis_service
    view = await service.get_state(diagnosis_id)
    if view is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"未找到诊断任务：{diagnosis_id}",
        )
    raw_report = view.get("report")
    if not isinstance(raw_report, dict):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"诊断任务尚未生成终态报告（当前状态：{view.get('status')}）",
        )
    return DiagnosisReport.model_validate(raw_report)
