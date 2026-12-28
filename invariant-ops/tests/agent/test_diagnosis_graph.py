import httpx
import pytest

from app.agent.graph import build_diagnosis_graph
from app.clients.campus_coupon import CampusCouponClient
from app.harness.registry import ToolRegistry
from app.harness.runner import HarnessRunner
from app.invariants.registry import create_default_invariant_registry
from app.services.diagnosis_service import DiagnosisService
from app.tools.http_register import register_http_diagnosis_tools


def _verify_json(template_no: str, overall_status: str, root_causes: list[str], redis_rem: int | None):
    return {
        "verificationId": f"ver_{overall_status}",
        "templateNo": template_no,
        "traceId": "diag-tr",
        "overallStatus": overall_status,
        "violatedInvariants": ["STOCK_CONSISTENCY"] if overall_status == "FAIL" else [],
        "rootCauseCodes": root_causes,
        "stability": {
            "status": "CONSISTENT" if overall_status == "PASS" else ("PERSISTENT_MISMATCH" if overall_status == "FAIL" else "INCONCLUSIVE"),
            "requestedSamples": 3,
            "sampleCount": 3,
            "mismatchCount": 3 if overall_status == "FAIL" else 0,
            "missingKeyCount": 0,
            "invalidCount": 0,
            "negativeCount": 0,
            "errorCount": 0,
        },
        "samplesDetail": [
            {
                "sampleIndex": 1,
                "collectedAt": "2026-12-23T06:30:00Z",
                "redisStatus": "PRESENT" if redis_rem is not None else "ERROR",
                "redisRemaining": redis_rem,
                "dbCounterRemaining": 80,
                "actualRemaining": 80,
                "comparisonStatus": "MATCH" if redis_rem == 80 else "MISMATCH",
                "difference": (redis_rem - 80) if redis_rem is not None else None,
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
        "checks": [],
        "suggestedActions": [],
        "verifiedAt": "2026-12-23T06:30:00Z",
    }


async def _run_graph_with_handler(handler, *, template_no: str = "T202601", max_steps: int = 3, model=None):
    async with CampusCouponClient(
        "http://java.test:8080",
        "secret-key",
        transport=httpx.MockTransport(handler),
        retry_delays=(0.0,),
    ) as client:
        registry = ToolRegistry()
        register_http_diagnosis_tools(registry, client, create_default_invariant_registry())
        graph = build_diagnosis_graph(harness_runner=HarnessRunner(registry), chat_model=model)
        svc = DiagnosisService(graph)
        return await svc.start_diagnosis(
            user_request=f"排查 {template_no}",
            template_no=template_no,
            trace_id="diag-m5-01",
            max_steps=max_steps,
        )


@pytest.mark.asyncio
async def test_repeat_replay_preserves_evidence_and_stops():
    from unittest.mock import Mock
    from langchain_core.messages import AIMessage

    model = Mock()
    model.invoke.return_value = AIMessage(content=(
        '{"next_tools":[{"name":"verify_invariants","args":{"template_no":"T202601","interval_ms":0}}],'
        '"hypothesis":"重复补偿"}'
    ))
    handler = Mock(return_value=httpx.Response(
        200, json=_verify_json("T202601", "INCONCLUSIVE", ["SAMPLING_INCONCLUSIVE"], None)
    ))
    result = await _run_graph_with_handler(handler, model=model)
    assert handler.call_count == len(result["execution_trace"]) == 1
    assert model.invoke.call_count == 3
    assert result["final_status"] == "INCONCLUSIVE"
    assert len(result["evidence"]) == 1
    assert result["final_report"]["hypotheses"][0]["verification_status"] == "UNVERIFIED"
    assert not result["final_report"]["confirmed_root_causes"]


@pytest.mark.asyncio
async def test_rule_first_and_failed_verification_retry():
    from unittest.mock import Mock
    from langchain_core.messages import AIMessage

    model = Mock()
    model.invoke.return_value = AIMessage(content=(
        '{"next_tools":[{"name":"verify_invariants","args":{"template_no":"T202601","interval_ms":0}}]}'
    ))

    def handler(request):
        if not model.invoke.called:
            raise httpx.ConnectError("offline", request=request)
        return httpx.Response(200, json=_verify_json("T202601", "PASS", [], 80))

    result = await _run_graph_with_handler(handler, model=model)
    assert result["final_status"] == "HEALTHY"
    assert [t["status"] for t in result["execution_trace"]] == ["FAILED", "SUCCESS"]
    assert model.invoke.call_count == 1


@pytest.mark.asyncio
async def test_diagnosis_graph_all_four_paths():
    # 1. Healthy PASS -> HEALTHY report
    def healthy_handler(req: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=_verify_json("T202601", "PASS", [], 80))

    res_ok = await _run_graph_with_handler(healthy_handler)
    assert res_ok["final_status"] == "HEALTHY"
    assert res_ok["final_report"]["confirmed_root_causes"] == []
    assert res_ok["evidence"][0]["evidence_id"] == "E001"

    # 2. FAIL anomaly -> attributed & proposal slot reached
    def fail_handler(req: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=_verify_json("T202601", "FAIL", ["REDIS_PRE_DEDUCT_LEAK"], 75))

    res_fail = await _run_graph_with_handler(fail_handler)
    assert res_fail["diagnosis_plan"]["recommended_action"] == "ALIGN_REDIS_STOCK"
    assert res_fail["hypotheses"][0]["verification_status"] == "SUPPORTED"
    assert res_fail["hypotheses"][0]["supporting_evidence_ids"] == ["E001"]

    # 3. Persistent INCONCLUSIVE -> hits max_steps -> INCONCLUSIVE terminal
    def inconc_handler(req: httpx.Request) -> httpx.Response:
        if "verify" in req.url.path:
            return httpx.Response(200, json=_verify_json("T202601", "INCONCLUSIVE", ["SAMPLING_INCONCLUSIVE"], None))
        if "logs" in req.url.path:
            return httpx.Response(200, json={"traceId": "diag-m5-01", "from": "2026-12-22T06:30:00Z", "to": "2026-12-23T06:30:00Z", "total": 0, "hasMore": False, "truncated": False, "logs": []})
        if "issuance" in req.url.path:
            return httpx.Response(200, json={"templateNo": "T202601", "status": "CONSISTENT", "templateTotalQuantity": 100, "templateIssuedQuantity": 20, "actualIssuedCount": 20, "unusedCount": 20, "lockedCount": 0, "redeemedCount": 0, "otherStatusCount": 0, "issuanceDiff": 0, "actualRemaining": 80, "isOversold": False, "duplicateUserTemplateGroups": 0, "page": 1, "pageSize": 20, "totalAnomalies": 0, "hasMore": False, "anomalyItems": [], "auditedAt": "2026-12-23T06:30:00Z"})
        empty = {"count": 0, "hasMore": False, "items": []}
        return httpx.Response(200, json={"templateNo": "T202601", "status": "CONSISTENT", "zombieLockedCoupons": empty, "unlockedActiveOrderCoupons": empty, "paidNotRedeemedCoupons": empty, "redeemedWithoutPaidOrder": empty, "duplicateBoundCoupons": empty, "userMismatchItems": empty, "expiredCreatedOrders": empty, "auditedAt": "2026-12-23T06:30:00Z"})

    res_inc = await _run_graph_with_handler(inconc_handler, max_steps=2)
    assert res_inc["final_status"] == "INCONCLUSIVE"
    assert res_inc["step_count"] == 2

    # 4. Java 503 degradation -> terminates cleanly as INCONCLUSIVE without crash
    def down_handler(req: httpx.Request) -> httpx.Response:
        return httpx.Response(503, json={"code": "MYSQL_UNAVAILABLE", "message": "db down", "traceId": "t"})

    res_down = await _run_graph_with_handler(down_handler, max_steps=1)
    assert res_down["final_status"] == "INCONCLUSIVE"
    assert res_down["error_message"] is not None
