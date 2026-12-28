import asyncio
import json

import httpx
import pytest
from langgraph.types import Command

from app.agent.checkpointer import SqliteCheckpointerManager
from app.agent.graph import build_diagnosis_graph
from app.clients.campus_coupon import CampusCouponClient
from app.harness.registry import ToolRegistry
from app.harness.runner import HarnessRunner
from app.invariants.registry import create_default_invariant_registry
from app.services.diagnosis_service import DiagnosisConflictError, DiagnosisService
from app.tools.http_register import register_http_diagnosis_tools
from tests.agent.test_diagnosis_graph import _verify_json


class FakeJavaControlPlane:
    """In-memory mock of Java control plane for two-stage HITL tests."""

    def __init__(self, *, reverify_status: str = "PASS") -> None:
        self.proposals: dict[str, dict] = {}
        self.reverify_status = reverify_status
        self.reverify_calls: list[str] = []
        self.submitted_reverifications: list[dict] = []
        self.verify_call_count = 0

    def handler(self, req: httpx.Request) -> httpx.Response:
        path = req.url.path
        if req.method == "GET" and path.startswith("/api/agent/invariants/verify/"):
            self.verify_call_count += 1
            trace = req.headers.get("X-Trace-Id", "")
            if self.verify_call_count == 1:
                return httpx.Response(
                    200, json=_verify_json("T202601", "FAIL", ["REDIS_PRE_DEDUCT_LEAK"], 75)
                )
            self.reverify_calls.append(trace)
            root_causes = [] if self.reverify_status == "PASS" else ["REDIS_PRE_DEDUCT_LEAK"]
            redis_rem = 80 if self.reverify_status == "PASS" else 75
            payload = _verify_json("T202601", self.reverify_status, root_causes, redis_rem)
            payload["verificationId"] = f"ver_rv_{len(self.reverify_calls)}"
            payload["traceId"] = trace
            return httpx.Response(200, json=payload)

        if req.method == "POST" and path == "/api/agent/proposals":
            body = json.loads(req.content.decode("utf-8"))
            pid = f"prop_{len(self.proposals) + 1:03d}"
            prop = {
                "proposalId": pid,
                "diagnosisId": body["diagnosisId"],
                "traceId": body["traceId"],
                "templateNo": body["templateNo"],
                "invariantId": body["invariantId"],
                "actionType": body["actionType"],
                "status": "PENDING_REVIEW",
                "proposalVersion": 1,
                "proposalHash": "sha256:fixedhash001",
                "observedRedisRemaining": body.get("observedRedisRemaining"),
                "observedDbCounterRemaining": body.get("observedDbCounterRemaining"),
                "observedActualRemaining": body.get("observedActualRemaining"),
                "recommendedTargetValue": body.get("recommendedTargetValue"),
                "rootCauseCodes": body["rootCauseCodes"],
                "evidenceIds": body["evidenceIds"],
                "riskLevel": body["riskLevel"],
                "riskSummary": body["riskSummary"],
                "prohibitedActions": body["prohibitedActions"],
                "precheckChecklist": body["precheckChecklist"],
                "expiresAt": body["expiresAt"],
                "createdAt": "2026-12-23T06:30:00Z",
                "updatedAt": "2026-12-23T06:30:00Z",
                "approvalRecord": None,
                "executionRecord": None,
                "latestReverification": None,
                "reverificationHistory": [],
            }
            self.proposals[pid] = prop
            return httpx.Response(201, json=prop)

        if req.method == "GET" and path.startswith("/api/agent/proposals/"):
            pid = path.rsplit("/", 1)[-1]
            if pid not in self.proposals:
                return httpx.Response(404, json={"code": "NOT_FOUND", "message": "not found"})
            return httpx.Response(200, json=self.proposals[pid])

        if req.method == "POST" and path.endswith("/reverification"):
            pid = path.split("/")[-2]
            body = json.loads(req.content.decode("utf-8"))
            self.submitted_reverifications.append(body)
            prop = self.proposals[pid]
            prop["status"] = body["verdict"]
            rec = {
                "reverificationId": f"rev_{len(self.submitted_reverifications)}",
                "proposalId": pid,
                "verificationId": body["verificationId"],
                "originalDiagnosisId": prop["diagnosisId"],
                "originalTraceId": prop["traceId"],
                "reverifyTraceId": body["reverifyTraceId"],
                "verdict": body["verdict"],
                "beforeSnapshot": body["beforeSnapshot"],
                "afterSnapshot": body["afterSnapshot"],
                "evidenceIds": body["evidenceIds"],
                "summary": body["summary"],
                "verifiedAt": body["verifiedAt"],
                "createdAt": "2026-12-23T06:40:00Z",
            }
            prop["latestReverification"] = rec
            prop["reverificationHistory"] = [rec]
            return httpx.Response(200, json=rec)

        return httpx.Response(404, json={"code": "UNKNOWN_PATH", "message": path})

    def set_decision(self, pid: str, status: str, *, decision: str = "APPROVE", hash_override: str | None = None) -> None:
        prop = self.proposals[pid]
        prop["status"] = status
        if hash_override is not None:
            prop["proposalHash"] = hash_override
        prop["approvalRecord"] = {
            "approvalId": "apr_001",
            "proposalId": pid,
            "decision": decision,
            "expectedProposalHash": prop["proposalHash"],
            "approver": "admin_alice",
            "comment": "reviewed",
            "decidedAt": "2026-12-23T06:32:00Z",
        }

    def set_execution(self, pid: str, status: str, reported_status: str, *, hash_override: str | None = None) -> None:
        prop = self.proposals[pid]
        prop["status"] = status
        if hash_override is not None:
            prop["proposalHash"] = hash_override
        prop["executionRecord"] = {
            "executionId": "exe_001",
            "proposalId": pid,
            "diagnosisId": prop["diagnosisId"],
            "expectedProposalHash": prop["proposalHash"],
            "executor": "ops_bob",
            "executionChannel": "OPS_RUNBOOK",
            "externalTicketId": "CHG-1001",
            "reportedStatus": reported_status,
            "executedActionSummary": "set redis key to 80",
            "executedAt": "2026-12-23T06:35:00Z",
            "reportedAt": "2026-12-23T06:36:00Z",
        }


async def _make_env(db_file, fake: FakeJavaControlPlane):
    client = CampusCouponClient(
        "http://java.test:8080", "secret", transport=httpx.MockTransport(fake.handler), retry_delays=(0.0,)
    )
    registry = ToolRegistry()
    register_http_diagnosis_tools(registry, client, create_default_invariant_registry())
    runner = HarnessRunner(registry)
    return client, runner


@pytest.mark.asyncio
async def test_two_stage_hitl_survives_restart_across_both_interrupts(tmp_path):
    db_file = tmp_path / "hitl_restart.db"
    fake = FakeJavaControlPlane(reverify_status="PASS")

    # Session 1: start -> interrupt #1 (await_approval)
    client1, runner1 = await _make_env(db_file, fake)
    async with client1, SqliteCheckpointerManager(db_file) as saver1:
        graph1 = build_diagnosis_graph(
            harness_runner=runner1, checkpointer=saver1, campus_coupon_client=client1
        )
        svc1 = DiagnosisService(graph1, campus_coupon_client=client1)
        await svc1.start_diagnosis(user_request="排查 T202601", template_no="T202601", diagnosis_id="diag_r1", trace_id="tr-r1")
        st1 = await svc1.get_state("diag_r1")
        assert st1["status"] == "WAITING_FOR_HUMAN_REVIEW"
        assert st1["proposal_id"] == "prop_001"
        assert fake.verify_call_count == 1  # NO premature reverify

    # Session 2 (restart!): early resume rejected (409), then approve -> interrupt #2 (await_human_execution)
    client2, runner2 = await _make_env(db_file, fake)
    async with client2, SqliteCheckpointerManager(db_file) as saver2:
        graph2 = build_diagnosis_graph(
            harness_runner=runner2, checkpointer=saver2, campus_coupon_client=client2
        )
        svc2 = DiagnosisService(graph2, campus_coupon_client=client2)
        with pytest.raises(DiagnosisConflictError):
            await svc2.resume_diagnosis("diag_r1")

        fake.set_decision("prop_001", "APPROVED_AWAITING_EXECUTION", decision="APPROVE")
        st2 = await svc2.resume_diagnosis("diag_r1")
        assert st2["status"] == "WAITING_FOR_HUMAN_EXECUTION"
        assert fake.verify_call_count == 1  # Still NO premature reverify

        # Early resume at stage 2 also rejected (409)
        with pytest.raises(DiagnosisConflictError):
            await svc2.resume_diagnosis("diag_r1")

    # Session 3 (restart #2!): operator reports SUCCESS -> independent reverify -> VERIFIED_RECOVERED
    client3, runner3 = await _make_env(db_file, fake)
    async with client3, SqliteCheckpointerManager(db_file) as saver3:
        graph3 = build_diagnosis_graph(
            harness_runner=runner3, checkpointer=saver3, campus_coupon_client=client3
        )
        svc3 = DiagnosisService(graph3, campus_coupon_client=client3)
        fake.set_execution("prop_001", "EXECUTION_REPORTED_SUCCESS", "SUCCESS")
        st3 = await svc3.resume_diagnosis("diag_r1")
        assert st3["status"] == "COMPLETED"
        assert st3["final_status"] == "VERIFIED_RECOVERED"
        assert st3["reverify_trace_id"] is not None
        assert st3["reverify_trace_id"] != "tr-r1"
        assert fake.verify_call_count == 2
        assert len(fake.submitted_reverifications) == 1
        assert st3["report"]["execution_record"]["source_nature"] == "OPERATOR_CLAIM"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "decision_status,hash_override,expected_final",
    [
        ("REJECTED", None, "REJECTED"),
        ("EXPIRED", None, "EXPIRED"),
        ("APPROVED_AWAITING_EXECUTION", "sha256:tampered", "PROPOSAL_HASH_MISMATCH"),
    ],
)
async def test_stage1_approval_terminal_branches_skip_execution_and_reverify(
    tmp_path, decision_status, hash_override, expected_final
):
    db_file = tmp_path / f"s1_{expected_final}.db"
    fake = FakeJavaControlPlane()
    client, runner = await _make_env(db_file, fake)
    async with client, SqliteCheckpointerManager(db_file) as saver:
        graph = build_diagnosis_graph(
            harness_runner=runner, checkpointer=saver, campus_coupon_client=client
        )
        svc = DiagnosisService(graph, campus_coupon_client=client)
        await svc.start_diagnosis(user_request="check", template_no="T202601", diagnosis_id="diag_s1", trace_id="tr-s1")
        fake.set_decision(
            "prop_001",
            decision_status,
            decision="REJECT" if decision_status == "REJECTED" else "APPROVE",
            hash_override=hash_override,
        )
        st = await svc.resume_diagnosis("diag_s1")
        assert st["status"] == "COMPLETED"
        assert st["final_status"] == expected_final
        assert fake.verify_call_count == 1
        assert fake.reverify_calls == []


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "exec_status,reported,hash_override,expected_final",
    [
        ("ABORTED", "ABORTED", None, "ABORTED"),
        ("EXECUTION_REPORTED_FAILED", "FAILED", None, "EXECUTION_FAILED"),
        ("EXPIRED", "ABORTED", None, "EXPIRED"),
        ("EXECUTION_REPORTED_SUCCESS", "SUCCESS", "sha256:tampered_stage2", "PROPOSAL_HASH_MISMATCH"),
    ],
)
async def test_stage2_execution_terminal_branches_skip_reverify(
    tmp_path, exec_status, reported, hash_override, expected_final
):
    db_file = tmp_path / f"s2_{expected_final}.db"
    fake = FakeJavaControlPlane()
    client, runner = await _make_env(db_file, fake)
    async with client, SqliteCheckpointerManager(db_file) as saver:
        graph = build_diagnosis_graph(
            harness_runner=runner, checkpointer=saver, campus_coupon_client=client
        )
        svc = DiagnosisService(graph, campus_coupon_client=client)
        await svc.start_diagnosis(user_request="check", template_no="T202601", diagnosis_id="diag_s2", trace_id="tr-s2")
        fake.set_decision("prop_001", "APPROVED_AWAITING_EXECUTION", decision="APPROVE")
        await svc.resume_diagnosis("diag_s2")
        fake.set_execution("prop_001", exec_status, reported, hash_override=hash_override)
        st = await svc.resume_diagnosis("diag_s2")
        assert st["status"] == "COMPLETED"
        assert st["final_status"] == expected_final
        assert fake.verify_call_count == 1
        assert fake.reverify_calls == []


@pytest.mark.asyncio
async def test_concurrent_resume_serialized_by_per_diagnosis_lock(tmp_path):
    db_file = tmp_path / "hitl_lock.db"
    fake = FakeJavaControlPlane(reverify_status="PASS")
    client, runner = await _make_env(db_file, fake)
    async with client, SqliteCheckpointerManager(db_file) as saver:
        graph = build_diagnosis_graph(
            harness_runner=runner, checkpointer=saver, campus_coupon_client=client
        )
        svc = DiagnosisService(graph, campus_coupon_client=client)
        await svc.start_diagnosis(
            user_request="check", template_no="T202601", diagnosis_id="diag_lock", trace_id="tr-lock"
        )
        fake.set_decision("prop_001", "APPROVED_AWAITING_EXECUTION", decision="APPROVE")
        await svc.resume_diagnosis("diag_lock")
        fake.set_execution("prop_001", "EXECUTION_REPORTED_SUCCESS", "SUCCESS")

        # Fire two concurrent resumes: lock serializes them; second sees COMPLETED and returns idempotently.
        res1, res2 = await asyncio.gather(
            svc.resume_diagnosis("diag_lock"),
            svc.resume_diagnosis("diag_lock"),
        )
        assert res1["status"] == "COMPLETED"
        assert res2["status"] == "COMPLETED"
        assert res1["final_status"] == "VERIFIED_RECOVERED"
        assert res2["final_status"] == "VERIFIED_RECOVERED"
        assert fake.verify_call_count == 2  # 1 initial + 1 reverify (never duplicated!)
        assert len(fake.submitted_reverifications) == 1
