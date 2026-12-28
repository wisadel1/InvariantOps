import asyncio
from datetime import datetime, timezone
from typing import Any
from uuid import uuid4

from langgraph.types import Command

from app.agent.state import DiagnosisState
from app.clients.campus_coupon import CampusCouponClient
from app.services.incident_store import SQLiteIncidentStore


class DiagnosisNotFoundError(LookupError):
    """Raised when a requested diagnosis_id has no persisted graph state."""


class DiagnosisConflictError(RuntimeError):
    """Raised when resume is attempted before authoritative Java state is ready."""


def extract_pending_interrupt_stage(snapshot: Any) -> str | None:
    if snapshot is None:
        return None
    for task in getattr(snapshot, "tasks", None) or ():
        for intr in getattr(task, "interrupts", None) or ():
            val = getattr(intr, "value", None)
            if isinstance(val, dict) and isinstance(val.get("stage"), str):
                return val["stage"]
    return None


def derive_investigation_status(snapshot: Any, values: dict[str, Any]) -> str:
    stage = extract_pending_interrupt_stage(snapshot)
    if stage == "AWAITING_APPROVAL":
        return "WAITING_FOR_HUMAN_REVIEW"
    if stage == "AWAITING_HUMAN_EXECUTION":
        return "WAITING_FOR_HUMAN_EXECUTION"
    if values.get("final_report") is not None or values.get("final_status") is not None:
        if not getattr(snapshot, "next", ()):
            return "COMPLETED"
    return "RUNNING"


class DiagnosisService:
    """Entry facade running and resuming the compiled LangGraph diagnosis workflow (TASK-504 / TASK-604)."""

    def __init__(
        self,
        graph: Any,
        *,
        campus_coupon_client: CampusCouponClient | None = None,
        incident_store: SQLiteIncidentStore | None = None,
    ) -> None:
        self.graph = graph
        self.campus_coupon_client = campus_coupon_client
        self.incident_store = incident_store
        self._locks: dict[str, asyncio.Lock] = {}

    def _get_lock(self, diagnosis_id: str) -> asyncio.Lock:
        lock = self._locks.get(diagnosis_id)
        if lock is None:
            lock = asyncio.Lock()
            self._locks[diagnosis_id] = lock
        return lock

    def _config(self, diagnosis_id: str) -> dict[str, Any]:
        return {"configurable": {"thread_id": diagnosis_id}}

    def _record_run(
        self,
        diagnosis_id: str,
        status: str,
        values: dict[str, Any],
    ) -> None:
        if self.incident_store is None:
            return
        self.incident_store.save_investigation_run(
            diagnosis_id=diagnosis_id,
            trace_id=str(values.get("trace_id") or ""),
            template_no=values.get("template_no") or None,
            status=status,
            proposal_id=values.get("proposal_id"),
            final_status=values.get("final_status"),
            report=values.get("final_report"),
            updated_at=datetime.now(timezone.utc),
        )

    async def start_diagnosis(
        self,
        *,
        user_request: str,
        template_no: str | None = None,
        trace_id: str | None = None,
        diagnosis_id: str | None = None,
        trigger_source: str = "MANUAL",
        max_steps: int = 8,
    ) -> dict[str, Any]:
        resolved_diagnosis_id = diagnosis_id or f"diag_{uuid4().hex[:12]}"
        resolved_trace_id = trace_id or f"diag-{uuid4().hex[:12]}"

        initial_state: DiagnosisState = {
            "diagnosis_id": resolved_diagnosis_id,
            "trace_id": resolved_trace_id,
            "reverify_trace_id": None,
            "template_no": (template_no or "").strip(),
            "trigger_source": trigger_source,
            "user_request": user_request,
            "diagnosis_plan": None,
            "step_count": 0,
            "max_steps": max_steps,
            "budget_exhausted": False,
            "evidence": [],
            "reverify_evidence": [],
            "hypotheses": [],
            "diagnosis_result": None,
            "proposal_id": None,
            "proposal_hash": None,
            "proposal_status": None,
            "approval_record": None,
            "execution_record": None,
            "reverification_result": None,
            "final_status": None,
            "final_report": None,
            "execution_trace": [],
            "error_message": None,
        }
        async with self._get_lock(resolved_diagnosis_id):
            result = await self.graph.ainvoke(initial_state, config=self._config(resolved_diagnosis_id))
            snapshot = await self.get_snapshot(resolved_diagnosis_id)
            if snapshot is not None:
                status = derive_investigation_status(snapshot, result)
                self._record_run(resolved_diagnosis_id, status, result)
            return result

    async def get_snapshot(self, diagnosis_id: str) -> Any | None:
        if not hasattr(self.graph, "aget_state"):
            return None
        try:
            snapshot = await self.graph.aget_state(config=self._config(diagnosis_id))
        except Exception:
            return None
        if snapshot is None or not getattr(snapshot, "values", None):
            return None
        return snapshot

    async def get_state(self, diagnosis_id: str) -> dict[str, Any] | None:
        snapshot = await self.get_snapshot(diagnosis_id)
        if snapshot is None:
            return None
        values = dict(snapshot.values)
        status = derive_investigation_status(snapshot, values)
        return self.format_view(values, status)

    async def resume_diagnosis(
        self,
        diagnosis_id: str,
        *,
        trace_id: str | None = None,
    ) -> dict[str, Any]:
        async with self._get_lock(diagnosis_id):
            snapshot = await self.get_snapshot(diagnosis_id)
            if snapshot is None:
                raise DiagnosisNotFoundError(f"未找到诊断任务：{diagnosis_id}")

            values = dict(snapshot.values)
            current_status = derive_investigation_status(snapshot, values)

            # Idempotent return when already in a terminal state (api-spec.md §5.3).
            if current_status == "COMPLETED":
                return self.format_view(values, current_status)

            stage = extract_pending_interrupt_stage(snapshot)
            proposal_id = values.get("proposal_id")
            lookup_trace_id = trace_id or values.get("trace_id") or f"res-{uuid4().hex[:10]}"

            if self.campus_coupon_client is not None and proposal_id:
                proposal = await self.campus_coupon_client.get_proposal(
                    proposal_id, trace_id=lookup_trace_id
                )
                if stage == "AWAITING_APPROVAL" and proposal.status == "PENDING_REVIEW":
                    raise DiagnosisConflictError(
                        "提案尚未审批（当前状态仍为 PENDING_REVIEW），请先在 Java Admin API 完成审批"
                    )
                if (
                    stage == "AWAITING_HUMAN_EXECUTION"
                    and proposal.status == "APPROVED_AWAITING_EXECUTION"
                ):
                    raise DiagnosisConflictError(
                        "人工运维尚未回报执行结果（当前状态仍为 APPROVED_AWAITING_EXECUTION）"
                    )

            updated_values = await self.graph.ainvoke(
                Command(resume={"resumed": True}),
                config=self._config(diagnosis_id),
            )
            after_snapshot = await self.get_snapshot(diagnosis_id)
            after_values = dict(after_snapshot.values) if after_snapshot is not None else dict(updated_values)
            after_status = (
                derive_investigation_status(after_snapshot, after_values)
                if after_snapshot is not None
                else "COMPLETED"
            )
            self._record_run(diagnosis_id, after_status, after_values)
            return self.format_view(after_values, after_status)

    @staticmethod
    def format_view(values: dict[str, Any], status: str) -> dict[str, Any]:
        return {
            "diagnosis_id": values.get("diagnosis_id"),
            "trace_id": values.get("trace_id"),
            "reverify_trace_id": values.get("reverify_trace_id"),
            "template_no": values.get("template_no"),
            "status": status,
            "proposal_id": values.get("proposal_id"),
            "proposal_hash": values.get("proposal_hash"),
            "proposal_status": values.get("proposal_status"),
            "final_status": values.get("final_status"),
            "report": values.get("final_report"),
            "updated_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        }
