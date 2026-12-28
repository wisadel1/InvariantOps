from typing import Any

from langgraph.types import interrupt

from app.agent.state import DiagnosisState
from app.clients.campus_coupon import CampusCouponClient


def make_await_approval_node(client: CampusCouponClient):
    """Stage-1 HITL interrupt waiting for authoritative Java approval (TASK-602 / ADR-007)."""

    async def await_approval_node(state: DiagnosisState) -> dict[str, Any]:
        proposal_id = state.get("proposal_id")
        expected_hash = state.get("proposal_hash")

        interrupt(
            {
                "stage": "AWAITING_APPROVAL",
                "diagnosis_id": state.get("diagnosis_id"),
                "proposal_id": proposal_id,
                "proposal_hash": expected_hash,
                "proposal_status": state.get("proposal_status"),
            }
        )

        # Always re-fetch authoritative state from Java after resume.
        proposal = await client.get_proposal(proposal_id, trace_id=state["trace_id"])
        if proposal.proposal_hash != expected_hash:
            return {
                "proposal_status": proposal.status,
                "final_status": "PROPOSAL_HASH_MISMATCH",
                "error_message": "提案 proposal_hash 与 Checkpoint 记录不一致，已中止后续流程",
            }

        approval = (
            proposal.approval_record.model_dump(mode="json")
            if proposal.approval_record is not None
            else None
        )
        status = proposal.status

        if status == "REJECTED":
            return {
                "proposal_status": status,
                "approval_record": approval,
                "final_status": "REJECTED",
            }
        if status == "EXPIRED":
            return {
                "proposal_status": status,
                "approval_record": approval,
                "final_status": "EXPIRED",
            }
        if status == "APPROVED_AWAITING_EXECUTION":
            return {
                "proposal_status": status,
                "approval_record": approval,
            }
        return {
            "proposal_status": status,
            "approval_record": approval,
            "final_status": "INCONCLUSIVE",
            "error_message": f"审批恢复时提案状态非预期：{status}",
        }

    return await_approval_node


def make_await_human_execution_node(client: CampusCouponClient):
    """Stage-2 HITL interrupt waiting for manual execution report from Java Admin API."""

    async def await_human_execution_node(state: DiagnosisState) -> dict[str, Any]:
        proposal_id = state.get("proposal_id")
        expected_hash = state.get("proposal_hash")

        interrupt(
            {
                "stage": "AWAITING_HUMAN_EXECUTION",
                "diagnosis_id": state.get("diagnosis_id"),
                "proposal_id": proposal_id,
                "proposal_hash": expected_hash,
                "proposal_status": state.get("proposal_status"),
            }
        )

        proposal = await client.get_proposal(proposal_id, trace_id=state["trace_id"])
        if proposal.proposal_hash != expected_hash:
            return {
                "proposal_status": proposal.status,
                "final_status": "PROPOSAL_HASH_MISMATCH",
                "error_message": "执行回报阶段 proposal_hash 与 Checkpoint 记录不一致，已中止复验",
            }

        execution = (
            proposal.execution_record.model_dump(mode="json")
            if proposal.execution_record is not None
            else None
        )
        status = proposal.status

        if status == "EXPIRED":
            return {
                "proposal_status": status,
                "execution_record": execution,
                "final_status": "EXPIRED",
            }
        if status == "ABORTED":
            return {
                "proposal_status": status,
                "execution_record": execution,
                "final_status": "ABORTED",
            }
        if status == "EXECUTION_REPORTED_FAILED":
            return {
                "proposal_status": status,
                "execution_record": execution,
                "final_status": "EXECUTION_FAILED",
            }
        if status == "EXECUTION_REPORTED_SUCCESS":
            return {
                "proposal_status": status,
                "execution_record": execution,
            }
        return {
            "proposal_status": status,
            "execution_record": execution,
            "final_status": "INCONCLUSIVE",
            "error_message": f"执行恢复时提案状态非预期：{status}",
        }

    return await_human_execution_node
