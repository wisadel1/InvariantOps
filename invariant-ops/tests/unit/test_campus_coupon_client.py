import json

import httpx
import pytest

from app.clients.campus_coupon import (
    CampusCouponAuthError,
    CampusCouponClient,
    CampusCouponConflictError,
    CampusCouponNotFoundError,
    CampusCouponProtocolError,
    CampusCouponTimeoutError,
    CampusCouponUnavailableError,
    CampusCouponValidationError,
)
from app.clients.campus_coupon.schemas import (
    CreateProposalRequestDTO,
    SubmitReverificationRequestDTO,
)


def _sample_proposal_req() -> CreateProposalRequestDTO:
    return CreateProposalRequestDTO(
        idempotency_key="idem-1",
        diagnosis_id="diag-1",
        trace_id="tr-1",
        template_no="T202601",
        invariant_id="STOCK_CONSISTENCY",
        action_type="ALIGN_REDIS_STOCK",
        observed_redis_remaining=75,
        observed_db_counter_remaining=80,
        observed_actual_remaining=80,
        recommended_target_value=80,
        root_cause_codes=["REDIS_PRE_DEDUCT_LEAK"],
        evidence_ids=["E001"],
        risk_level="HIGH",
        risk_summary="align redis",
        prohibited_actions=["NO_DB_WRITE"],
        precheck_checklist=["CHECK_MQ"],
        expires_at="2026-12-23T07:30:00Z",
    )


def _sample_proposal_resp() -> dict:
    return {
        "proposalId": "prop_1",
        "diagnosisId": "diag-1",
        "traceId": "tr-1",
        "templateNo": "T202601",
        "invariantId": "STOCK_CONSISTENCY",
        "actionType": "ALIGN_REDIS_STOCK",
        "status": "PENDING_REVIEW",
        "proposalVersion": 1,
        "proposalHash": "sha256:abc",
        "observedRedisRemaining": 75,
        "observedDbCounterRemaining": 80,
        "observedActualRemaining": 80,
        "recommendedTargetValue": 80,
        "rootCauseCodes": ["REDIS_PRE_DEDUCT_LEAK"],
        "evidenceIds": ["E001"],
        "riskLevel": "HIGH",
        "riskSummary": "align redis",
        "prohibitedActions": ["NO_DB_WRITE"],
        "precheckChecklist": ["CHECK_MQ"],
        "expiresAt": "2026-12-23T07:30:00Z",
        "createdAt": "2026-12-23T06:30:00Z",
        "updatedAt": "2026-12-23T06:30:00Z",
        "approvalRecord": None,
        "executionRecord": None,
        "latestReverification": None,
        "reverificationHistory": [],
    }


def _sample_reverify_req() -> SubmitReverificationRequestDTO:
    return SubmitReverificationRequestDTO(
        idempotency_key="rev-idem-1",
        verification_id="ver_123",
        reverify_trace_id="tr-rev-1",
        verdict="VERIFIED_RECOVERED",
        before_snapshot={"redis": 75},
        after_snapshot={"redis": 80},
        evidence_ids=["E101"],
        summary="recovered",
        verified_at="2026-12-23T07:00:00Z",
    )


def test_client_exposes_no_admin_methods():
    public_methods = [name for name in dir(CampusCouponClient) if not name.startswith("_")]
    for forbidden in ("admin", "decision", "approve", "reject", "execution"):
        assert not any(forbidden in name.lower() for name in public_methods), (
            f"Agent client must not expose admin method matching '{forbidden}': {public_methods}"
        )


@pytest.mark.asyncio
async def test_all_nine_agent_methods_send_real_headers_and_parse_dtos():
    seen: list[tuple[str, str, str | None, str | None]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append((
            request.method,
            request.url.path,
            request.headers.get("x-agent-api-key"),
            request.headers.get("x-trace-id"),
        ))
        path = request.url.path
        if path == "/api/agent/health":
            return httpx.Response(200, json={"status": "ok", "mysql": "ok", "redis": "ok", "timestamp": "2026-12-23T06:30:00Z"})
        if path == "/api/agent/stock/T202601":
            return httpx.Response(200, json={
                "templateNo": "T202601", "templateId": 1, "templateStatus": 1,
                "mysql": {"totalQuantity": 100, "issuedQuantity": 20, "dbCounterRemaining": 80, "actualIssuedCount": 20, "actualRemaining": 80},
                "redis": {"key": "coupon:stock:1", "status": "PRESENT", "remainingQuantity": 80, "rawValue": "80", "ttl": -1, "errorMessage": None},
                "collectedAt": "2026-12-23T06:30:00Z",
            })
        if path == "/api/agent/invariants/verify/T202601":
            return httpx.Response(200, json={
                "verificationId": "ver_1", "templateNo": "T202601", "traceId": "tr-verify",
                "overallStatus": "PASS", "violatedInvariants": [], "rootCauseCodes": [],
                "stability": {"status": "CONSISTENT", "requestedSamples": 3, "sampleCount": 3, "mismatchCount": 0, "missingKeyCount": 0, "invalidCount": 0, "negativeCount": 0, "errorCount": 0},
                "samplesDetail": [],
                "issuanceSummary": {"templateTotalQuantity": 100, "templateIssuedQuantity": 20, "actualIssuedCount": 20, "actualRemaining": 80, "issuanceDiff": 0, "isOversold": False},
                "orderSummary": {"status": "CONSISTENT", "zombieLockedCount": 0, "unlockedActiveCount": 0, "paidNotRedeemedCount": 0, "redeemedWithoutPaidOrderCount": 0, "duplicateBoundCount": 0, "userMismatchCount": 0, "expiredCreatedCount": 0},
                "checks": [], "suggestedActions": [], "verifiedAt": "2026-12-23T06:30:00Z",
            })
        if path == "/api/agent/audit/issuance/T202601":
            return httpx.Response(200, json={
                "templateNo": "T202601", "status": "CONSISTENT",
                "templateTotalQuantity": 100, "templateIssuedQuantity": 20, "actualIssuedCount": 20,
                "unusedCount": 20, "lockedCount": 0, "redeemedCount": 0, "otherStatusCount": 0,
                "issuanceDiff": 0, "actualRemaining": 80, "isOversold": False,
                "duplicateUserTemplateGroups": 0, "page": 1, "pageSize": 20, "totalAnomalies": 0,
                "hasMore": False, "anomalyItems": [], "auditedAt": "2026-12-23T06:30:00Z",
            })
        if path == "/api/agent/audit/orders/T202601":
            empty = {"count": 0, "hasMore": False, "items": []}
            return httpx.Response(200, json={
                "templateNo": "T202601", "status": "CONSISTENT",
                "zombieLockedCoupons": empty, "unlockedActiveOrderCoupons": empty,
                "paidNotRedeemedCoupons": empty, "redeemedWithoutPaidOrder": empty,
                "duplicateBoundCoupons": empty, "userMismatchItems": empty,
                "expiredCreatedOrders": empty, "auditedAt": "2026-12-23T06:30:00Z",
            })
        if path == "/api/agent/logs":
            return httpx.Response(200, json={
                "traceId": "diag-1", "from": "2026-12-22T06:30:00Z", "to": "2026-12-23T06:30:00Z",
                "total": 0, "hasMore": False, "truncated": False, "logs": [],
            })
        if path == "/api/agent/proposals" and request.method == "POST":
            body = json.loads(request.content)
            assert body["expiresAt"] == "2026-12-23T07:30:00Z"
            return httpx.Response(201, json=_sample_proposal_resp())
        if path == "/api/agent/proposals/prop_1" and request.method == "GET":
            return httpx.Response(200, json=_sample_proposal_resp())
        if path == "/api/agent/proposals/prop_1/reverification" and request.method == "POST":
            return httpx.Response(200, json={
                "reverificationId": "rev_1", "proposalId": "prop_1", "verificationId": "ver_123",
                "originalDiagnosisId": "diag-1", "originalTraceId": "tr-1", "reverifyTraceId": "tr-rev-1",
                "verdict": "VERIFIED_RECOVERED", "beforeSnapshot": {"redis": 75}, "afterSnapshot": {"redis": 80},
                "evidenceIds": ["E101"], "summary": "recovered",
                "verifiedAt": "2026-12-23T07:00:00Z", "createdAt": "2026-12-23T07:00:00Z",
            })
        raise AssertionError(f"Unexpected request: {request.method} {request.url}")

    async with CampusCouponClient(
        "http://java.local:8080",
        "super-secret-agent-key",
        transport=httpx.MockTransport(handler),
        retry_delays=(0.0,),
    ) as client:
        assert (await client.health(trace_id="tr-h")).status == "ok"
        assert (await client.get_stock_snapshot("T202601", trace_id="tr-s")).template_no == "T202601"
        assert (await client.verify_invariants("T202601", trace_id="tr-v")).overall_status == "PASS"
        assert (await client.audit_issuance("T202601", trace_id="tr-i")).status == "CONSISTENT"
        assert (await client.audit_orders("T202601", trace_id="tr-o")).status == "CONSISTENT"
        assert (await client.search_logs(trace_id="tr-l", filter_trace_id="diag-1")).total == 0
        assert (await client.create_proposal(_sample_proposal_req(), trace_id="tr-c")).proposal_id == "prop_1"
        assert (await client.get_proposal("prop_1", trace_id="tr-g")).status == "PENDING_REVIEW"
        assert (await client.submit_reverification("prop_1", _sample_reverify_req(), trace_id="tr-r")).verdict == "VERIFIED_RECOVERED"

    assert len(seen) == 9
    assert all(key == "super-secret-agent-key" for _, _, key, _ in seen)
    assert all(tid is not None for _, _, _, tid in seen)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "status_code,expected_exc",
    [
        (400, CampusCouponValidationError),
        (422, CampusCouponValidationError),
        (401, CampusCouponAuthError),
        (403, CampusCouponAuthError),
        (404, CampusCouponNotFoundError),
        (409, CampusCouponConflictError),
        (503, CampusCouponUnavailableError),
    ],
)
async def test_error_status_mapping_and_secret_redaction(status_code: int, expected_exc: type[Exception]):
    secret = "my-secret-agent-key-999"
    attempts = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal attempts
        attempts += 1
        return httpx.Response(
            status_code,
            json={
                "code": f"ERR_{status_code}",
                "message": f"failed with key {secret}",
                "traceId": "java-tr-1",
                "details": {"k": "v"},
                "timestamp": "2026-12-23T06:30:00Z",
            },
        )

    async with CampusCouponClient(
        "http://java.local:8080",
        secret,
        transport=httpx.MockTransport(handler),
        retry_delays=(0.0,),
    ) as client:
        with pytest.raises(expected_exc) as exc_info:
            await client.get_stock_snapshot("T202601", trace_id="tr-err")

    err = exc_info.value
    assert err.status_code == status_code
    assert err.code == f"ERR_{status_code}"
    assert err.trace_id == "java-tr-1"
    assert secret not in str(err)
    assert "***" in str(err)
    # Only 503 retries on GET (1 initial + 2 retries = 3); all 4xx never retry (1 attempt).
    assert attempts == (3 if status_code == 503 else 1)


@pytest.mark.asyncio
async def test_get_503_retries_and_succeeds_while_post_503_never_retries():
    get_attempts = 0
    post_attempts = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal get_attempts, post_attempts
        if request.method == "GET":
            get_attempts += 1
            if get_attempts < 2:
                return httpx.Response(503, json={"code": "MYSQL_UNAVAILABLE", "message": "busy", "traceId": "t1"})
            return httpx.Response(200, json={"status": "ok", "mysql": "ok", "redis": "ok", "timestamp": "2026-12-23T06:30:00Z"})
        post_attempts += 1
        return httpx.Response(503, json={"code": "MYSQL_UNAVAILABLE", "message": "busy", "traceId": "t2"})

    async with CampusCouponClient(
        "http://java.local:8080",
        "agent-key",
        transport=httpx.MockTransport(handler),
        retry_delays=(0.0, 0.0),
    ) as client:
        health = await client.health(trace_id="tr-retry")
        assert health.status == "ok"
        assert get_attempts == 2

        with pytest.raises(CampusCouponUnavailableError):
            await client.create_proposal(_sample_proposal_req(), trace_id="tr-no-retry")
        assert post_attempts == 1


@pytest.mark.asyncio
async def test_timeout_non_json_and_oversized_response():
    def timeout_handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("timed out")

    async with CampusCouponClient(
        "http://java.local:8080",
        "agent-key",
        transport=httpx.MockTransport(timeout_handler),
        retry_delays=(0.0, 0.0),
    ) as client:
        with pytest.raises(CampusCouponTimeoutError):
            await client.get_stock_snapshot("T1", trace_id="tr-to")

    def bad_json_handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, text="<html>not json</html>")

    async with CampusCouponClient(
        "http://java.local:8080",
        "agent-key",
        transport=httpx.MockTransport(bad_json_handler),
        retry_delays=(0.0,),
    ) as client:
        with pytest.raises(CampusCouponProtocolError):
            await client.health(trace_id="tr-bad-json")

    def huge_handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"status": "ok", "mysql": "ok", "redis": "ok", "timestamp": "x" * 2048})

    async with CampusCouponClient(
        "http://java.local:8080",
        "agent-key",
        max_response_bytes=512,
        transport=httpx.MockTransport(huge_handler),
        retry_delays=(0.0,),
    ) as client:
        with pytest.raises(CampusCouponProtocolError):
            await client.health(trace_id="tr-huge")
