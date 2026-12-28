from fastapi import APIRouter, Depends, Query, Request

from app.api.routes.investigations import require_external_api_key
from app.schemas.history import HistoricalCaseListResponse


router = APIRouter(
    prefix="/cases",
    tags=["cases"],
    dependencies=[Depends(require_external_api_key)],
)


@router.get("", response_model=HistoricalCaseListResponse)
def list_historical_cases(
    raw_request: Request,
    invariant_id: str | None = Query(default=None, alias="invariantId"),
    root_cause_code: str | None = Query(default=None, alias="rootCauseCode"),
    keyword: str | None = Query(default=None, max_length=100),
    limit: int = Query(default=20, ge=1, le=100),
) -> HistoricalCaseListResponse:
    total, items = raw_request.app.state.history_service.search_cases(
        invariant_id=invariant_id,
        root_cause_code=root_cause_code,
        keyword=keyword,
        limit=limit,
    )
    return HistoricalCaseListResponse(total=total, items=items)
