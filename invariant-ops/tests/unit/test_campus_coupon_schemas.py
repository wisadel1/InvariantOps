from typing import get_args

import pytest
from pydantic import ValidationError

from app.clients.campus_coupon.schemas import (
    AgentHealthDTO,
    CreateProposalRequestDTO,
    ErrorResponseDTO,
    InvariantVerificationDTO,
    IssuanceAuditDTO,
    LogQueryResponseDTO,
    OrderAuditDTO,
    ProposalDTO,
    ProposalStatus,
    StockSnapshotDTO,
    SubmitReverificationRequestDTO,
)


def test_agent_health_and_error_response_round_trip():
    health = AgentHealthDTO.model_validate(
        {
            "status": "ok",
            "mysql": "ok",
            "redis": "error",
            "timestamp": "2026-12-23T06:30:00Z",
        }
    )
    assert health.model_dump(by_alias=True)["redis"] == "error"

    err = ErrorResponseDTO.model_validate(
        {
            "code": "PROPOSAL_STATE_CONFLICT",
            "message": "提案当前状态为 REJECTED，不允许提交复验结果",
            "traceId": "diag-01jf3abc",
            "details": {"currentStatus": "REJECTED"},
            "timestamp": "2026-12-23T06:30:00Z",
        }
    )
    assert err.trace_id == "diag-01jf3abc"
    assert err.details["currentStatus"] == "REJECTED"


def test_stock_snapshot_camel_case_round_trip():
    raw = {
        "templateNo": "T202601",
        "templateId": 1,
        "templateStatus": 1,
        "mysql": {
            "totalQuantity": 100,
            "issuedQuantity": 20,
            "dbCounterRemaining": 80,
            "actualIssuedCount": 20,
            "actualRemaining": 80,
        },
        "redis": {
            "key": "coupon:stock:1",
            "status": "PRESENT",
            "remainingQuantity": 75,
            "rawValue": "75",
            "ttl": -1,
            "errorMessage": None,
        },
        "collectedAt": "2026-12-23T06:30:00Z",
    }
    dto = StockSnapshotDTO.model_validate(raw)
    assert dto.mysql.actual_remaining == 80
    assert dto.redis.remaining_quantity == 75
    assert dto.model_dump(by_alias=True) == raw


def test_invariant_verification_camel_case_round_trip():
    raw = {
        "verificationId": "ver_8a3f9c12",
        "templateNo": "T202601",
        "traceId": "diag-001",
        "overallStatus": "FAIL",
        "violatedInvariants": ["STOCK_CONSISTENCY"],
        "rootCauseCodes": ["REDIS_PRE_DEDUCT_LEAK"],
        "stability": {
            "status": "PERSISTENT_MISMATCH",
            "requestedSamples": 3,
            "sampleCount": 3,
            "mismatchCount": 3,
            "missingKeyCount": 0,
            "invalidCount": 0,
            "negativeCount": 0,
            "errorCount": 0,
        },
        "samplesDetail": [
            {
                "sampleIndex": 1,
                "collectedAt": "2026-12-23T06:30:00Z",
                "redisStatus": "PRESENT",
                "redisRemaining": 75,
                "dbCounterRemaining": 80,
                "actualRemaining": 80,
                "comparisonStatus": "MISMATCH",
                "difference": -5,
            }
        ],
        "issuanceSummary": {
            "templateTotalQuantity": 100,
            "templateIssuedQuantity": 20,
            "actualIssuedCount": 20,
            "actualRemaining": 80,
            "issuanceDiff": 0,
            "isOversold": False,
        },
        "orderSummary": {
            "status": "CONSISTENT",
            "zombieLockedCount": 0,
            "unlockedActiveCount": 0,
            "paidNotRedeemedCount": 0,
            "redeemedWithoutPaidOrderCount": 0,
            "duplicateBoundCount": 0,
            "userMismatchCount": 0,
            "expiredCreatedCount": 0,
        },
        "checks": [
            {
                "invariantId": "STOCK_CONSISTENCY",
                "name": "缓存与数据库库存一致性",
                "status": "FAIL",
                "severity": "CRITICAL",
                "rootCauseCodes": ["REDIS_PRE_DEDUCT_LEAK"],
                "summary": "模板计数与明细表一致（真实剩余 80），Redis 持续为 75",
                "expected": 80,
                "actual": 75,
                "difference": -5,
                "evidence": {
                    "latestMysqlCounterRemaining": 80,
                    "latestActualRemaining": 80,
                    "latestRedisRemaining": 75,
                    "redisStatus": "PRESENT",
                },
            }
        ],
        "suggestedActions": ["经人工核查 MQ 消费平稳后，按 Runbook 将 Redis 对齐至 80"],
        "verifiedAt": "2026-12-23T06:30:02Z",
    }
    dto = InvariantVerificationDTO.model_validate(raw)
    assert dto.model_dump(by_alias=True) == raw


def test_issuance_order_and_log_audit_round_trip():
    issuance_raw = {
        "templateNo": "T202601",
        "status": "CONSISTENT",
        "templateTotalQuantity": 100,
        "templateIssuedQuantity": 20,
        "actualIssuedCount": 20,
        "unusedCount": 12,
        "lockedCount": 3,
        "redeemedCount": 5,
        "otherStatusCount": 0,
        "issuanceDiff": 0,
        "actualRemaining": 80,
        "isOversold": False,
        "duplicateUserTemplateGroups": 0,
        "page": 1,
        "pageSize": 20,
        "totalAnomalies": 0,
        "hasMore": False,
        "anomalyItems": [],
        "auditedAt": "2026-12-23T06:30:00Z",
    }
    assert IssuanceAuditDTO.model_validate(issuance_raw).model_dump(by_alias=True) == issuance_raw

    order_raw = {
        "templateNo": "T202601",
        "status": "ANOMALY_DETECTED",
        "zombieLockedCoupons": {
            "count": 1,
            "hasMore": False,
            "items": [{"couponNo": "C001", "orderNo": "O001", "orderStatus": "CANCELLED"}],
        },
        "unlockedActiveOrderCoupons": {
            "count": 0,
            "hasMore": False,
            "items": [{"orderNo": "O002", "couponNo": "C002", "orderStatus": "CREATED", "couponStatus": 0, "couponOrderNo": None}],
        },
        "paidNotRedeemedCoupons": {
            "count": 0,
            "hasMore": False,
            "items": [{"orderNo": "O003", "couponNo": "C003", "couponStatus": 1, "paidAt": "2026-12-23T05:10:00Z"}],
        },
        "redeemedWithoutPaidOrder": {
            "count": 0,
            "hasMore": False,
            "items": [{"couponNo": "C004", "orderNo": "O004", "orderStatus": "CANCELLED"}],
        },
        "duplicateBoundCoupons": {
            "count": 0,
            "hasMore": False,
            "items": [{"couponNo": "C005", "orderCount": 2, "sampleOrderNos": ["O005", "O006"]}],
        },
        "userMismatchItems": {
            "count": 0,
            "hasMore": False,
            "items": [{"orderNo": "O007", "couponNo": "C007", "orderUserId": 101, "couponUserId": 102}],
        },
        "expiredCreatedOrders": {
            "count": 0,
            "hasMore": False,
            "items": [{"orderNo": "O008", "couponNo": "C008", "expireTime": "2026-12-23T04:00:00Z"}],
        },
        "auditedAt": "2026-12-23T06:30:00Z",
    }
    assert OrderAuditDTO.model_validate(order_raw).model_dump(by_alias=True) == order_raw

    log_raw = {
        "traceId": "diag-001",
        "from": "2026-12-22T06:30:00Z",
        "to": "2026-12-23T06:30:00Z",
        "total": 1,
        "hasMore": False,
        "truncated": False,
        "logs": [
            {
                "timestamp": "2026-12-23T06:29:50Z",
                "level": "ERROR",
                "logger": "CouponClaimConsumer",
                "traceId": "diag-001",
                "message": "异步领券因数据库库存不足失败（已脱敏）",
            }
        ],
    }
    assert LogQueryResponseDTO.model_validate(log_raw).model_dump(by_alias=True) == log_raw


def test_proposal_and_strict_request_validation():
    assert "REVERIFYING" not in get_args(ProposalStatus)

    req_raw = {
        "idempotencyKey": "prop-diag001-v1",
        "diagnosisId": "diag_01jf0001",
        "traceId": "diag-001",
        "templateNo": "T202601",
        "invariantId": "STOCK_CONSISTENCY",
        "actionType": "ALIGN_REDIS_STOCK",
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
    }
    req = CreateProposalRequestDTO.model_validate(req_raw)
    assert req.model_dump(by_alias=True) == req_raw

    # Forbidden extra field (sql / ttlSeconds) rejected
    with pytest.raises(ValidationError):
        CreateProposalRequestDTO.model_validate({**req_raw, "sql": "UPDATE x SET y=1"})
    with pytest.raises(ValidationError):
        CreateProposalRequestDTO.model_validate({**req_raw, "ttlSeconds": 3600})

    # Invalid enum rejected
    with pytest.raises(ValidationError):
        CreateProposalRequestDTO.model_validate({**req_raw, "actionType": "DROP_TABLE"})

    # Missing required field rejected
    missing = {k: v for k, v in req_raw.items() if k != "expiresAt"}
    with pytest.raises(ValidationError):
        CreateProposalRequestDTO.model_validate(missing)

    proposal_raw = {
        "proposalId": "prop_01jf",
        "diagnosisId": "diag_01jf0001",
        "traceId": "diag-001",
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
    assert ProposalDTO.model_validate(proposal_raw).model_dump(by_alias=True) == proposal_raw

    reverify_req = SubmitReverificationRequestDTO.model_validate(
        {
            "idempotencyKey": "rev-1",
            "verificationId": "ver_1234",
            "reverifyTraceId": "rev-trace-1",
            "verdict": "VERIFIED_RECOVERED",
            "beforeSnapshot": {"redis": 75},
            "afterSnapshot": {"redis": 80},
            "evidenceIds": ["E101"],
            "summary": "recovered",
            "verifiedAt": "2026-12-23T07:00:00Z",
        }
    )
    assert reverify_req.reverify_trace_id == "rev-trace-1"
