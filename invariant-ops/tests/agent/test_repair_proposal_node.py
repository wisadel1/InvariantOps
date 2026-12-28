import json

import httpx
import pytest

from app.agent.nodes.repair_proposal import make_create_repair_proposal_node
from app.clients.campus_coupon import CampusCouponClient
from app.harness.registry import ToolRegistry
from app.harness.runner import HarnessRunner
from app.invariants.registry import create_default_invariant_registry
from app.tools.http_register import register_http_diagnosis_tools


def _make_proposal_response(req_body: dict, *, proposal_id: str = "prop_001") -> dict:
    return {
        "proposalId": proposal_id,
        "diagnosisId": req_body["diagnosisId"],
        "traceId": req_body["traceId"],
        "templateNo": req_body["templateNo"],
        "invariantId": req_body["invariantId"],
        "actionType": req_body["actionType"],
        "status": "PENDING_REVIEW",
        "proposalVersion": 1,
        "proposalHash": "sha256:abc123def456",
        "observedRedisRemaining": req_body.get("observedRedisRemaining"),
        "observedDbCounterRemaining": req_body.get("observedDbCounterRemaining"),
        "observedActualRemaining": req_body.get("observedActualRemaining"),
        "recommendedTargetValue": req_body.get("recommendedTargetValue"),
        "rootCauseCodes": req_body["rootCauseCodes"],
        "evidenceIds": req_body["evidenceIds"],
        "riskLevel": req_body["riskLevel"],
        "riskSummary": req_body["riskSummary"],
        "prohibitedActions": req_body["prohibitedActions"],
        "precheckChecklist": req_body["precheckChecklist"],
        "expiresAt": req_body["expiresAt"],
        "createdAt": "2026-12-23T06:30:00Z",
        "updatedAt": "2026-12-23T06:30:00Z",
    }


def _base_state(root_causes: list[str], redis_rem: int, db_rem: int, actual_rem: int, action: str = "NO_ACTION") -> dict:
    return {
        "diagnosis_id": "diag_prop_01",
        "trace_id": "tr-prop-01",
        "template_no": "T202601",
        "diagnosis_plan": {"recommended_action": action, "needs_proposal": True},
        "evidence": [{"evidence_id": "E001", "reliability": "DETERMINISTIC"}],
        "diagnosis_result": {
            "overall_status": "FAIL",
            "violated_invariants": ["STOCK_CONSISTENCY"],
            "root_cause_codes": root_causes,
            "samples_detail": [
                {
                    "redis_remaining": redis_rem,
                    "db_counter_remaining": db_rem,
                    "actual_remaining": actual_rem,
                }
            ],
        },
        "execution_trace": [],
    }


@pytest.mark.asyncio
async def test_redis_pre_deduct_leak_creates_align_redis_proposal_with_mq_precheck():
    captured: list[dict] = []

    def handler(req: httpx.Request) -> httpx.Response:
        body = json.loads(req.content.decode("utf-8"))
        captured.append(body)
        return httpx.Response(201, json=_make_proposal_response(body))

    async with CampusCouponClient(
        "http://java.test:8080", "secret", transport=httpx.MockTransport(handler), retry_delays=(0.0,)
    ) as client:
        registry = ToolRegistry()
        register_http_diagnosis_tools(registry, client, create_default_invariant_registry())
        node = make_create_repair_proposal_node(HarnessRunner(registry))
        out = await node(_base_state(["REDIS_PRE_DEDUCT_LEAK"], redis_rem=75, db_rem=80, actual_rem=80))

    assert out["proposal_id"] == "prop_001"
    assert out["proposal_hash"] == "sha256:abc123def456"
    assert out["proposal_status"] == "PENDING_REVIEW"
    assert len(captured) == 1
    body = captured[0]
    assert body["actionType"] == "ALIGN_REDIS_STOCK"
    assert body["recommendedTargetValue"] == 80
    assert body["observedRedisRemaining"] == 75
    assert body["observedDbCounterRemaining"] == 80
    assert body["observedActualRemaining"] == 80
    assert any("RabbitMQ" in item for item in body["precheckChecklist"])
    assert out["execution_trace"][0]["tool_name"] == "propose_repair"


@pytest.mark.asyncio
async def test_db_issued_counter_drift_never_proposes_align_redis_stock():
    captured: list[dict] = []

    def handler(req: httpx.Request) -> httpx.Response:
        body = json.loads(req.content.decode("utf-8"))
        captured.append(body)
        return httpx.Response(201, json=_make_proposal_response(body, proposal_id="prop_db"))

    async with CampusCouponClient(
        "http://java.test:8080", "secret", transport=httpx.MockTransport(handler), retry_delays=(0.0,)
    ) as client:
        registry = ToolRegistry()
        register_http_diagnosis_tools(registry, client, create_default_invariant_registry())
        node = make_create_repair_proposal_node(HarnessRunner(registry))
        # Intentionally pass misleading plan action ALIGN_REDIS_STOCK to verify node overrides it!
        out = await node(
            _base_state(["DB_ISSUED_COUNTER_DRIFT"], redis_rem=80, db_rem=75, actual_rem=80, action="ALIGN_REDIS_STOCK")
        )

    assert out["proposal_id"] == "prop_db"
    assert captured[0]["actionType"] == "FIX_DB_ISSUED_COUNTER"
    assert captured[0]["recommendedTargetValue"] is None
    assert any("严禁调高或覆盖 Redis" in item for item in captured[0]["prohibitedActions"])


@pytest.mark.asyncio
async def test_oversold_and_over_allocated_force_critical_no_action():
    captured: list[dict] = []

    def handler(req: httpx.Request) -> httpx.Response:
        body = json.loads(req.content.decode("utf-8"))
        captured.append(body)
        return httpx.Response(201, json=_make_proposal_response(body))

    async with CampusCouponClient(
        "http://java.test:8080", "secret", transport=httpx.MockTransport(handler), retry_delays=(0.0,)
    ) as client:
        registry = ToolRegistry()
        register_http_diagnosis_tools(registry, client, create_default_invariant_registry())
        node = make_create_repair_proposal_node(HarnessRunner(registry))
        await node(_base_state(["REDIS_OVER_ALLOCATED_RISK"], redis_rem=85, db_rem=80, actual_rem=80))
        await node(_base_state(["COUPON_OVERSOLD"], redis_rem=0, db_rem=-2, actual_rem=-2))

    assert len(captured) == 2
    for body in captured:
        assert body["actionType"] == "NO_ACTION"
        assert body["riskLevel"] == "CRITICAL"


@pytest.mark.asyncio
async def test_java_proposal_failure_degrades_to_inconclusive():
    def handler(req: httpx.Request) -> httpx.Response:
        return httpx.Response(
            503,
            json={"code": "MYSQL_UNAVAILABLE", "message": "db down", "traceId": "tr-prop-01"},
        )

    async with CampusCouponClient(
        "http://java.test:8080", "secret", transport=httpx.MockTransport(handler), retry_delays=(0.0,)
    ) as client:
        registry = ToolRegistry()
        register_http_diagnosis_tools(registry, client, create_default_invariant_registry())
        node = make_create_repair_proposal_node(HarnessRunner(registry))
        out = await node(_base_state(["REDIS_PRE_DEDUCT_LEAK"], redis_rem=75, db_rem=80, actual_rem=80))

    assert out["final_status"] == "INCONCLUSIVE"
    assert out["proposal_status"] is None
    assert "创建修复提案失败" in out["error_message"]


@pytest.mark.asyncio
async def test_db_issued_counter_drift_with_missing_snapshot_falls_back_to_no_action_and_no_fake_evidence():
    captured: list[dict] = []

    def handler(req: httpx.Request) -> httpx.Response:
        body = json.loads(req.content.decode("utf-8"))
        captured.append(body)
        return httpx.Response(201, json=_make_proposal_response(body, proposal_id="prop_none"))

    async with CampusCouponClient(
        "http://java.test:8080", "secret", transport=httpx.MockTransport(handler), retry_delays=(0.0,)
    ) as client:
        registry = ToolRegistry()
        register_http_diagnosis_tools(registry, client, create_default_invariant_registry())
        node = make_create_repair_proposal_node(HarnessRunner(registry))
        # Both redis_remaining and actual_remaining are None (M6-REV-002), and evidence is empty (M6-REV-003).
        out = await node(
            {
                "diagnosis_id": "diag_none_01",
                "trace_id": "tr-none-01",
                "template_no": "T202601",
                "diagnosis_plan": {"recommended_action": "NO_ACTION", "needs_proposal": True},
                "evidence": [],
                "diagnosis_result": {
                    "overall_status": "FAIL",
                    "violated_invariants": ["ISSUANCE_CONSISTENCY"],
                    "root_cause_codes": ["DB_ISSUED_COUNTER_DRIFT"],
                    "samples_detail": [],
                },
                "execution_trace": [],
            }
        )

    assert out["proposal_id"] == "prop_none"
    assert captured[0]["actionType"] == "NO_ACTION"
    assert captured[0]["evidenceIds"] == []
