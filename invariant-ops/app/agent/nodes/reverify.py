from datetime import datetime, timezone
from typing import Any
from uuid import uuid4

from app.agent.state import DiagnosisState
from app.clients.campus_coupon import CampusCouponClient, CampusCouponConflictError, CampusCouponError
from app.clients.campus_coupon.schemas import SubmitReverificationRequestDTO
from app.harness.context import HarnessContext
from app.harness.exceptions import ToolExecutionError
from app.harness.policy import HarnessPolicy
from app.harness.runner import HarnessRunner
from app.schemas.harness import HarnessTask
from app.services.evidence_service import EvidenceService


def _build_reverify_trace_id(original_trace_id: str) -> str:
    suffix = f"-rv-{uuid4().hex[:8]}"
    base = original_trace_id[: max(1, 64 - len(suffix))]
    return f"{base}{suffix}"


def _snapshot_summary(result: dict[str, Any] | None) -> dict[str, Any]:
    if not isinstance(result, dict):
        return {}
    samples = result.get("samples_detail") or []
    latest = samples[-1] if samples and isinstance(samples[-1], dict) else {}
    return {
        "overallStatus": result.get("overall_status"),
        "verificationId": result.get("verification_id"),
        "redisRemaining": latest.get("redis_remaining"),
        "dbCounterRemaining": latest.get("db_counter_remaining"),
        "actualRemaining": latest.get("actual_remaining"),
        "rootCauseCodes": list(result.get("root_cause_codes") or []),
    }


def make_independent_reverify_node(
    harness_runner: HarnessRunner,
    *,
    samples: int = 3,
    interval_ms: int = 0,
):
    """Independent reverification node (TASK-603 / workflow-spec.md §5).

    Guarantees:
    - Generates a fresh reverify_trace_id != original trace_id.
    - Uses a brand-new HarnessContext (reverify_invariants only, max 5 calls, 30s timeout).
    - NEVER reads state["evidence"] or execution_record.reported_status for verdicts.
    """

    async def independent_reverify_node(state: DiagnosisState) -> dict[str, Any]:
        template_no = state["template_no"]
        reverify_trace_id = _build_reverify_trace_id(state["trace_id"])

        policy = HarnessPolicy(
            allowed_tools={"reverify_invariants"},
            max_tool_calls=5,
            timeout_seconds=30.0,
        )
        task = HarnessTask(task_id=uuid4(), trace_id=reverify_trace_id)
        context = HarnessContext(task, policy)
        execution_trace = list(state.get("execution_trace") or [])
        reverify_evidence_raw = list(state.get("reverify_evidence") or [])
        error_message = state.get("error_message")

        try:
            verify_out = await harness_runner.execute_tool(
                context,
                "reverify_invariants",
                {
                    "template_no": template_no,
                    "samples": samples,
                    "interval_ms": interval_ms,
                },
            )
            overall = verify_out.get("overall_status") if isinstance(verify_out, dict) else None
            if overall == "PASS":
                verdict = "VERIFIED_RECOVERED"
                summary = "独立复验全部通过，系统不变量已恢复一致"
            elif overall == "FAIL":
                verdict = "VERIFIED_STILL_FAILING"
                summary = "独立复验仍检出不变量违规，人工自报成功未通过验证"
            else:
                verdict = "VERIFIED_INCONCLUSIVE"
                summary = "独立复验结果不稳定或无法判定"

            ev, is_new = EvidenceService.create_from_tool_output(
                diagnosis_id=state["diagnosis_id"],
                trace_id=reverify_trace_id,
                tool_name="reverify_invariants",
                template_no=template_no,
                content=verify_out,
                existing_evidence=[],
                phase="REVERIFICATION",
            )
            if is_new and ev is not None:
                reverify_evidence_raw = EvidenceService.merge_deduplicated(
                    reverify_evidence_raw, [ev]
                )
        except (ToolExecutionError, Exception) as exc:
            verify_out = None
            verdict = "VERIFIED_INCONCLUSIVE"
            summary = f"独立复验执行失败：{exc}"
            error_message = summary

        execution_trace.extend(t.model_dump(mode="json") for t in task.traces)
        reverification_result = {
            "verdict": verdict,
            "summary": summary,
            "reverify_trace_id": reverify_trace_id,
            "verification_id": (verify_out or {}).get("verification_id") or f"ver_err_{uuid4().hex[:8]}",
            "verified_at": (verify_out or {}).get("verified_at")
            or datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "verification": verify_out,
            "evidence_ids": [e.get("evidence_id") for e in reverify_evidence_raw if e.get("evidence_id")],
        }
        return {
            "reverify_trace_id": reverify_trace_id,
            "reverify_evidence": reverify_evidence_raw,
            "reverification_result": reverification_result,
            "execution_trace": execution_trace,
            "final_status": verdict,
            "error_message": error_message,
        }

    return independent_reverify_node


def make_submit_reverification_node(client: CampusCouponClient):
    """Persist independent reverification result back to Java control plane."""

    async def submit_reverification_node(state: DiagnosisState) -> dict[str, Any]:
        proposal_id = state.get("proposal_id")
        rev = state.get("reverification_result") or {}
        verdict = rev.get("verdict") or "VERIFIED_INCONCLUSIVE"
        reverify_trace_id = rev.get("reverify_trace_id") or state.get("reverify_trace_id") or _build_reverify_trace_id(state["trace_id"])

        if not proposal_id:
            return {"final_status": verdict}

        req = SubmitReverificationRequestDTO(
            idempotency_key=f"rev-{proposal_id}-{reverify_trace_id}",
            verification_id=rev.get("verification_id") or f"ver_{uuid4().hex[:8]}",
            reverify_trace_id=reverify_trace_id,
            verdict=verdict,
            before_snapshot=_snapshot_summary(state.get("diagnosis_result")),
            after_snapshot=_snapshot_summary(rev.get("verification")),
            evidence_ids=list(rev.get("evidence_ids") or []),
            summary=rev.get("summary") or verdict,
            verified_at=rev.get("verified_at")
            or datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        )
        try:
            await client.submit_reverification(
                proposal_id,
                req,
                trace_id=reverify_trace_id,
            )
            return {
                "proposal_status": verdict,
                "final_status": verdict,
            }
        except CampusCouponConflictError as exc:
            return {
                "final_status": verdict,
                "error_message": f"复验回写冲突（保留真实复验结论 {verdict}）：{exc}",
            }
        except CampusCouponError as exc:
            return {
                "final_status": verdict,
                "error_message": f"复验回写失败（保留真实复验结论 {verdict}）：{exc}",
            }

    return submit_reverification_node
