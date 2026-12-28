import asyncio
from typing import Any, TypeVar
from urllib.parse import quote

import httpx
from pydantic import BaseModel, ValidationError

from app.clients.campus_coupon.exceptions import (
    CampusCouponAuthError,
    CampusCouponConflictError,
    CampusCouponError,
    CampusCouponNotFoundError,
    CampusCouponProtocolError,
    CampusCouponTimeoutError,
    CampusCouponUnavailableError,
    CampusCouponValidationError,
)
from app.clients.campus_coupon.schemas import (
    AgentHealthDTO,
    CreateProposalRequestDTO,
    ErrorResponseDTO,
    InvariantVerificationDTO,
    IssuanceAuditDTO,
    LogQueryResponseDTO,
    OrderAuditDTO,
    ProposalDTO,
    ReverificationRecordViewDTO,
    StockSnapshotDTO,
    SubmitReverificationRequestDTO,
)


ModelT = TypeVar("ModelT", bound=BaseModel)
_RETRYABLE_STATUS_CODES = {502, 503, 504}


class CampusCouponClient:
    """Async HTTP client for all 9 Java /api/agent/** endpoints.

    Intentionally exposes zero /api/admin/** methods (ADR-006 / minimal privilege).
    """

    def __init__(
        self,
        base_url: str,
        api_key: str,
        *,
        timeout: float = 5.0,
        verify_timeout: float = 15.0,
        post_timeout: float = 10.0,
        max_response_bytes: int = 512 * 1024,
        max_get_retries: int = 2,
        retry_delays: tuple[float, ...] = (0.3, 0.9),
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._api_key = api_key
        self._timeout = timeout
        self._verify_timeout = verify_timeout
        self._post_timeout = post_timeout
        self._max_response_bytes = max_response_bytes
        self._max_get_retries = max_get_retries
        self._retry_delays = retry_delays
        self._client = httpx.AsyncClient(
            base_url=base_url.rstrip("/"),
            headers={"X-Agent-Api-Key": api_key},
            timeout=httpx.Timeout(timeout),
            transport=transport,
        )

    async def __aenter__(self) -> "CampusCouponClient":
        return self

    async def __aexit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        await self.close()

    async def close(self) -> None:
        await self._client.aclose()

    async def health(self, *, trace_id: str) -> AgentHealthDTO:
        return await self._request_json(
            "GET",
            "/api/agent/health",
            response_model=AgentHealthDTO,
            trace_id=trace_id,
            timeout=self._timeout,
            allow_retry=True,
        )

    async def get_stock_snapshot(
        self,
        template_no: str,
        *,
        trace_id: str,
    ) -> StockSnapshotDTO:
        safe_no = quote(template_no, safe="")
        return await self._request_json(
            "GET",
            f"/api/agent/stock/{safe_no}",
            response_model=StockSnapshotDTO,
            trace_id=trace_id,
            timeout=self._timeout,
            allow_retry=True,
        )

    async def verify_invariants(
        self,
        template_no: str,
        *,
        trace_id: str,
        samples: int = 3,
        interval_ms: int = 1000,
    ) -> InvariantVerificationDTO:
        safe_no = quote(template_no, safe="")
        return await self._request_json(
            "GET",
            f"/api/agent/invariants/verify/{safe_no}",
            params={"samples": samples, "intervalMs": interval_ms},
            response_model=InvariantVerificationDTO,
            trace_id=trace_id,
            timeout=self._verify_timeout,
            allow_retry=True,
        )

    async def audit_issuance(
        self,
        template_no: str,
        *,
        trace_id: str,
        page: int = 1,
        page_size: int = 20,
    ) -> IssuanceAuditDTO:
        safe_no = quote(template_no, safe="")
        return await self._request_json(
            "GET",
            f"/api/agent/audit/issuance/{safe_no}",
            params={"page": page, "pageSize": page_size},
            response_model=IssuanceAuditDTO,
            trace_id=trace_id,
            timeout=self._timeout,
            allow_retry=True,
        )

    async def audit_orders(
        self,
        template_no: str,
        *,
        trace_id: str,
        sample_limit: int = 20,
    ) -> OrderAuditDTO:
        safe_no = quote(template_no, safe="")
        return await self._request_json(
            "GET",
            f"/api/agent/audit/orders/{safe_no}",
            params={"sampleLimit": sample_limit},
            response_model=OrderAuditDTO,
            trace_id=trace_id,
            timeout=self._timeout,
            allow_retry=True,
        )

    async def search_logs(
        self,
        *,
        trace_id: str,
        filter_trace_id: str | None = None,
        from_time: str | None = None,
        to_time: str | None = None,
        level: str | None = None,
        keyword: str | None = None,
        limit: int = 50,
    ) -> LogQueryResponseDTO:
        params: dict[str, Any] = {"limit": limit}
        if filter_trace_id is not None:
            params["traceId"] = filter_trace_id
        if from_time is not None:
            params["from"] = from_time
        if to_time is not None:
            params["to"] = to_time
        if level is not None:
            params["level"] = level
        if keyword is not None:
            params["keyword"] = keyword
        return await self._request_json(
            "GET",
            "/api/agent/logs",
            params=params,
            response_model=LogQueryResponseDTO,
            trace_id=trace_id,
            timeout=self._timeout,
            allow_retry=True,
        )

    async def create_proposal(
        self,
        request: CreateProposalRequestDTO,
        *,
        trace_id: str,
    ) -> ProposalDTO:
        return await self._request_json(
            "POST",
            "/api/agent/proposals",
            json_body=request.model_dump(by_alias=True, mode="json"),
            response_model=ProposalDTO,
            trace_id=trace_id,
            timeout=self._post_timeout,
            allow_retry=False,
        )

    async def get_proposal(
        self,
        proposal_id: str,
        *,
        trace_id: str,
    ) -> ProposalDTO:
        safe_id = quote(proposal_id, safe="")
        return await self._request_json(
            "GET",
            f"/api/agent/proposals/{safe_id}",
            response_model=ProposalDTO,
            trace_id=trace_id,
            timeout=self._timeout,
            allow_retry=True,
        )

    async def submit_reverification(
        self,
        proposal_id: str,
        request: SubmitReverificationRequestDTO,
        *,
        trace_id: str,
    ) -> ReverificationRecordViewDTO:
        safe_id = quote(proposal_id, safe="")
        return await self._request_json(
            "POST",
            f"/api/agent/proposals/{safe_id}/reverification",
            json_body=request.model_dump(by_alias=True, mode="json"),
            response_model=ReverificationRecordViewDTO,
            trace_id=trace_id,
            timeout=self._post_timeout,
            allow_retry=False,
        )

    async def _request_json(
        self,
        method: str,
        path: str,
        *,
        response_model: type[ModelT],
        trace_id: str,
        timeout: float,
        allow_retry: bool,
        params: dict[str, Any] | None = None,
        json_body: dict[str, Any] | None = None,
    ) -> ModelT:
        if not trace_id or not trace_id.strip():
            raise ValueError("trace_id must be a non-empty string")
        if method.upper() != "GET":
            allow_retry = False

        max_attempts = (1 + self._max_get_retries) if allow_retry else 1
        last_error: CampusCouponError | None = None

        for attempt in range(max_attempts):
            try:
                response = await self._client.request(
                    method,
                    path,
                    params=params,
                    json=json_body,
                    headers={"X-Trace-Id": trace_id},
                    timeout=httpx.Timeout(timeout),
                )
            except (httpx.ConnectTimeout, httpx.ReadTimeout, httpx.WriteTimeout, httpx.PoolTimeout) as exc:
                last_error = CampusCouponTimeoutError(
                    self._sanitize(f"Java API request timed out: {exc.__class__.__name__}"),
                    trace_id=trace_id,
                )
                if attempt + 1 < max_attempts:
                    await self._sleep_backoff(attempt)
                    continue
                raise last_error from exc
            except httpx.ConnectError as exc:
                last_error = CampusCouponUnavailableError(
                    self._sanitize(f"Java API unreachable: {exc.__class__.__name__}"),
                    trace_id=trace_id,
                )
                if attempt + 1 < max_attempts:
                    await self._sleep_backoff(attempt)
                    continue
                raise last_error from exc
            except httpx.RequestError as exc:
                raise CampusCouponUnavailableError(
                    self._sanitize(f"Java API request error: {exc.__class__.__name__}"),
                    trace_id=trace_id,
                ) from exc

            if response.status_code >= 400:
                err = self._map_http_error(response, default_trace_id=trace_id)
                if allow_retry and response.status_code in _RETRYABLE_STATUS_CODES and attempt + 1 < max_attempts:
                    last_error = err
                    await self._sleep_backoff(attempt)
                    continue
                raise err

            if len(response.content) > self._max_response_bytes:
                raise CampusCouponProtocolError(
                    f"Java API response exceeds size limit ({len(response.content)} > {self._max_response_bytes} bytes)",
                    status_code=response.status_code,
                    trace_id=response.headers.get("X-Trace-Id") or trace_id,
                )

            try:
                payload = response.json()
            except ValueError as exc:
                raise CampusCouponProtocolError(
                    "Java API returned invalid JSON",
                    status_code=response.status_code,
                    trace_id=response.headers.get("X-Trace-Id") or trace_id,
                ) from exc

            try:
                return response_model.model_validate(payload)
            except ValidationError as exc:
                raise CampusCouponProtocolError(
                    f"Java API response failed schema validation: {exc.error_count()} errors",
                    status_code=response.status_code,
                    trace_id=response.headers.get("X-Trace-Id") or trace_id,
                ) from exc

        raise last_error or CampusCouponUnavailableError("Java API request failed", trace_id=trace_id)

    def _map_http_error(self, response: httpx.Response, *, default_trace_id: str) -> CampusCouponError:
        status = response.status_code
        code: str | None = None
        message = f"Java API returned HTTP {status}"
        trace_id = response.headers.get("X-Trace-Id") or default_trace_id
        details: dict[str, Any] = {}

        if len(response.content) <= self._max_response_bytes:
            try:
                raw = response.json()
                parsed = ErrorResponseDTO.model_validate(raw)
                code = parsed.code
                message = self._sanitize(parsed.message)
                trace_id = parsed.trace_id or trace_id
                details = parsed.details
            except (ValueError, ValidationError):
                pass

        kwargs: dict[str, Any] = {
            "status_code": status,
            "code": code,
            "trace_id": trace_id,
            "details": details,
        }
        if status in (400, 422):
            return CampusCouponValidationError(message, **kwargs)
        if status in (401, 403):
            return CampusCouponAuthError(message, **kwargs)
        if status == 404:
            return CampusCouponNotFoundError(message, **kwargs)
        if status == 409:
            return CampusCouponConflictError(message, **kwargs)
        if status in _RETRYABLE_STATUS_CODES:
            return CampusCouponUnavailableError(message, **kwargs)
        return CampusCouponError(message, **kwargs)

    async def _sleep_backoff(self, attempt: int) -> None:
        if not self._retry_delays:
            return
        delay = self._retry_delays[min(attempt, len(self._retry_delays) - 1)]
        if delay > 0:
            await asyncio.sleep(delay)

    def _sanitize(self, text: str) -> str:
        if not text:
            return text
        if self._api_key:
            text = text.replace(self._api_key, "***")
        return text
