import copy
import json

import httpx
import pytest

from app.agent.nodes.reverify import (
    make_independent_reverify_node,
    make_submit_reverification_node,
)
from app.clients.campus_coupon import CampusCouponClient
from app.harness.registry import ToolRegistry
from app.harness.runner import HarnessRunner
from app.invariants.registry import create_default_invariant_registry
from app.tools.http_register import register_http_diagnosis_tools
from tests.agent.test_diagnosis_graph import _verify_json


def _initial_state() -> dict:
    return {
        "diagnosis_id": "diag_rv_01",
        "trace_id": "tr-orig-001",
        "template_no": "T202601",
        "proposal_id": "prop_rv_01",
        "evidence": [
            {
                "evidence_id": "E001",
                "diagnosis_id": "diag_rv_01",
                "trace_id": "tr-orig-001",
                "phase": "DIAGNOSIS",
                "source": "java:/api/agent/invariants/verify/T202601",
                "evidence_type": "INVARIANT_RESULT",
                "collected_at": "2026-12-23T06:30:00Z",
                "content": {"overall_status": "FAIL"},
                "reliability": "DETERMINISTIC",
                "related_entities": ["template:T202601"],
                "dedupe_key": "DIAGNOSIS:INVARIANT_RESULT:orig",
            }
        ],
        "reverify_evidence": [],
        "diagnosis_result": {
            "verification_id": "ver_orig_fail",
            "overall_status": "FAIL",
            "violated_invariants": ["STOCK_CONSISTENCY"],
            "root_cause_codes": ["REDIS_PRE_DEDUCT_LEAK"],
            "samples_detail": [
                {
                    "redis_remaining": 75,
                    "db_counter_remaining": 80,
                    "actual_remaining": 80,
                }
            ],
        },
        # Human OPERATOR claims SUCCESS!
        "execution_record": {
            "reported_status": "SUCCESS",
            "executor": "ops_bob",
            "executed_action_summary": "claimed aligned redis to 80",
        },
        "execution_trace": [],
    }


@pytest.mark.asyncio
async def test_operator_claims_success_but_java_still_fails_yields_verified_still_failing():
    captured_headers: list[str] = []
    submitted_payloads: list[dict] = []

    def handler(req: httpx.Request) -> httpx.Response:
        captured_headers.append(req.headers.get("X-Trace-Id", ""))
        if req.method == "GET" and "verify" in req.url.path:
            payload = _verify_json("T202601", "FAIL", ["REDIS_PRE_DEDUCT_LEAK"], 75)
            payload["verificationId"] = "ver_rv_fail"
            payload["traceId"] = req.headers.get("X-Trace-Id", "")
            return httpx.Response(200, json=payload)
        if req.method == "POST" and req.url.path.endswith("/reverification"):
            body = json.loads(req.content.decode("utf-8"))
            submitted_payloads.append(body)
            return httpx.Response(
                200,
                json={
                    "reverificationId": "rev_001",
                    "proposalId": "prop_rv_01",
                    "verificationId": body["verificationId"],
                    "originalDiagnosisId": "diag_rv_01",
                    "originalTraceId": "tr-orig-001",
                    "reverifyTraceId": body["reverifyTraceId"],
                    "verdict": body["verdict"],
                    "beforeSnapshot": body["beforeSnapshot"],
                    "afterSnapshot": body["afterSnapshot"],
                    "evidenceIds": body["evidenceIds"],
                    "summary": body["summary"],
                    "verifiedAt": body["verifiedAt"],
                    "createdAt": "2026-12-23T06:40:00Z",
                },
            )
        return httpx.Response(404, json={"code": "NOT_FOUND", "message": req.url.path})

    state = _initial_state()
    original_evidence_snapshot = copy.deepcopy(state["evidence"])

    async with CampusCouponClient(
        "http://java.test:8080", "secret", transport=httpx.MockTransport(handler), retry_delays=(0.0,)
    ) as client:
        registry = ToolRegistry()
        register_http_diagnosis_tools(registry, client, create_default_invariant_registry())
        rv_node = make_independent_reverify_node(HarnessRunner(registry))
        submit_node = make_submit_reverification_node(client)

        rv_out = await rv_node(state)
        assert rv_out["final_status"] == "VERIFIED_STILL_FAILING"
        assert rv_out["reverify_trace_id"] != "tr-orig-001"
        assert rv_out["reverify_trace_id"].startswith("tr-orig-001-rv-")
        assert captured_headers[0] == rv_out["reverify_trace_id"]
        assert rv_out["reverify_evidence"][0]["phase"] == "REVERIFICATION"
        assert rv_out["reverify_evidence"][0]["evidence_id"] == "E101"
        assert rv_out["execution_trace"][0]["tool_name"] == "reverify_invariants"
        assert state["evidence"] == original_evidence_snapshot

        merged_state = {**state, **rv_out}
        sub_out = await submit_node(merged_state)
        assert sub_out["final_status"] == "VERIFIED_STILL_FAILING"
        assert sub_out["proposal_status"] == "VERIFIED_STILL_FAILING"

    assert len(submitted_payloads) == 1
    assert submitted_payloads[0]["verdict"] == "VERIFIED_STILL_FAILING"
    assert submitted_payloads[0]["reverifyTraceId"] == rv_out["reverify_trace_id"]
    assert submitted_payloads[0]["beforeSnapshot"]["overallStatus"] == "FAIL"
    assert submitted_payloads[0]["afterSnapshot"]["overallStatus"] == "FAIL"


@pytest.mark.asyncio
async def test_reverify_error_and_submit_conflict_preserve_inconclusive_verdict():
    submitted_evidence_ids: list[list[str]] = []

    def handler(req: httpx.Request) -> httpx.Response:
        if req.method == "GET":
            return httpx.Response(503, json={"code": "REDIS_UNAVAILABLE", "message": "redis down"})
        body = json.loads(req.content.decode("utf-8"))
        submitted_evidence_ids.append(body["evidenceIds"])
        return httpx.Response(409, json={"code": "CONFLICT", "message": "already recovered"})

    state = _initial_state()
    async with CampusCouponClient(
        "http://java.test:8080", "secret", transport=httpx.MockTransport(handler), retry_delays=(0.0,)
    ) as client:
        registry = ToolRegistry()
        register_http_diagnosis_tools(registry, client, create_default_invariant_registry())
        rv_out = await make_independent_reverify_node(HarnessRunner(registry))(state)
        assert rv_out["final_status"] == "VERIFIED_INCONCLUSIVE"
        assert rv_out["reverify_trace_id"] != "tr-orig-001"
        assert rv_out["reverify_evidence"] == []

        sub_out = await make_submit_reverification_node(client)({**state, **rv_out})
        assert sub_out["final_status"] == "VERIFIED_INCONCLUSIVE"
        assert "VERIFIED_INCONCLUSIVE" in sub_out["error_message"]
        # M6-REV-003: never fabricate "E101" when reverification produced zero evidence.
        assert submitted_evidence_ids == [[]]
