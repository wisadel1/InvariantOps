import asyncio
from collections import OrderedDict
from datetime import datetime, timedelta, timezone
import logging
import time
from typing import Any
import uuid

from app.clients.campus_coupon.schemas import InvariantVerificationDTO
from app.schemas.alert import (
    SEVERITY_RANK,
    AlertWebhookRequest,
    IncidentListResponse,
    IncidentRecord,
)
from app.services.incident_store import SQLiteIncidentStore
from app.services.java_verification_adapter import (
    JavaInvariantVerificationAdapter,
    dto_to_verification_report,
)

logger = logging.getLogger(__name__)


class AlertIncidentService:
    """接收业务告警，执行 SQLite 持久化冷却窗节流、触发诊断工作流与工单留存（TASK-703）。"""

    def __init__(
        self,
        verification_service: JavaInvariantVerificationAdapter,
        cooldown_seconds: float = 30.0,
        max_records: int = 100,
        store: SQLiteIncidentStore | None = None,
        diagnosis_service: Any | None = None,
    ):
        self.verification_service = verification_service
        self.cooldown_seconds = max(0.0, cooldown_seconds)
        self.store = store
        self.diagnosis_service = diagnosis_service
        self._max_records = max_records
        self._records_by_id: OrderedDict[str, IncidentRecord] = OrderedDict()
        # Fallback in-memory cooldown ONLY when no SQLite store is configured.
        self._last_by_key: dict[tuple[str, str], tuple[float, str]] = {}
        self._key_locks: dict[tuple[str, str, str], asyncio.Lock] = {}

    async def handle_alert(
        self,
        alert: AlertWebhookRequest,
        trace_id: str | None = None,
    ) -> IncidentRecord:
        dedup_key = (alert.template_no, alert.anomaly_type)
        lock = self._key_locks.setdefault((*dedup_key, alert.severity), asyncio.Lock())

        async with lock:
            now_utc = datetime.now(timezone.utc)
            now_mono = time.monotonic()
            cached = self._get_valid_cooldown_record(dedup_key, now_utc, now_mono)
            if cached is not None and SEVERITY_RANK[cached.alert.severity] >= SEVERITY_RANK[alert.severity]:
                logger.info(
                    "告警命中冷却窗，复用已有工单：trace_id=%s, template_no=%s, anomaly_type=%s, incident_id=%s",
                    trace_id,
                    alert.template_no,
                    alert.anomaly_type,
                    cached.incident_id,
                )
                return cached.model_copy(update={"deduplicated": True})

            incident_id = f"inc_{uuid.uuid4().hex[:12]}"
            created_at = datetime.now(timezone.utc)
            pending = None
            if alert.severity != "MEDIUM":
                pending = IncidentRecord(
                    incident_id=incident_id, created_at=created_at, alert=alert,
                    trace_id=trace_id, status="DIAGNOSING",
                )
                self._store_record(pending)

            run = (self._run_diagnosis_workflow if self.diagnosis_service is not None
                   else self._run_legacy_verification)
            try:
                record = await run(
                    incident_id=incident_id, created_at=created_at, alert=alert, trace_id=trace_id
                )
            except asyncio.CancelledError:
                if pending is not None:
                    try:
                        self._store_record(pending.model_copy(update={
                            "status": "VERIFY_FAILED", "error_message": "Diagnosis cancelled",
                        }))
                    except Exception:
                        logger.exception("Failed to save cancelled incident %s", incident_id)
                raise
            self._store_record(record, completed=True)
            return record

    def list_incidents(
        self,
        template_no: str | None = None,
        limit: int = 20,
    ) -> IncidentListResponse:
        if self.store is not None:
            total, items = self.store.list(template_no=template_no, limit=limit)
            return IncidentListResponse(total=total, items=items)

        items = [
            record
            for record in reversed(self._records_by_id.values())
            if template_no is None or record.alert.template_no == template_no
        ]
        sliced = items[: max(1, limit)]
        return IncidentListResponse(total=len(items), items=sliced)

    def get_incident(self, incident_id: str) -> IncidentRecord | None:
        if self.store is not None:
            return self.store.get(incident_id)
        return self._records_by_id.get(incident_id)

    def _get_valid_cooldown_record(
        self,
        dedup_key: tuple[str, str],
        now_utc: datetime,
        now_mono: float,
    ) -> IncidentRecord | None:
        if self.cooldown_seconds <= 0:
            return None
        if self.store is not None:
            incident_id = self.store.get_active_cooldown(
                dedup_key[0], dedup_key[1], now_utc=now_utc
            )
            if not incident_id:
                return None
            return self.get_incident(incident_id)

        entry = self._last_by_key.get(dedup_key)
        if entry is None:
            return None
        last_mono, incident_id = entry
        if now_mono - last_mono >= self.cooldown_seconds:
            return None
        return self.get_incident(incident_id)

    async def _run_diagnosis_workflow(
        self,
        *,
        incident_id: str,
        created_at: datetime,
        alert: AlertWebhookRequest,
        trace_id: str | None,
    ) -> IncidentRecord:
        user_request = (
            f"告警触发排查 [{alert.source}/{alert.anomaly_type}]: "
            f"模板 {alert.template_no} - {alert.message}"
        )
        try:
            state = await self.diagnosis_service.start_diagnosis(
                user_request=user_request,
                template_no=alert.template_no,
                trace_id=trace_id,
                trigger_source="ALERT_WEBHOOK",
            )
            diagnosis_id = state.get("diagnosis_id")
            proposal_id = state.get("proposal_id")
            resolved_trace_id = state.get("trace_id") or trace_id
            raw_result = state.get("diagnosis_result")

            if isinstance(raw_result, dict):
                report = dto_to_verification_report(
                    InvariantVerificationDTO.model_validate(raw_result)
                )
                logger.info(
                    "告警自动诊断完成：trace_id=%s, incident_id=%s, diagnosis_id=%s, proposal_id=%s, status=%s",
                    resolved_trace_id,
                    incident_id,
                    diagnosis_id,
                    proposal_id,
                    report.status,
                )
                return IncidentRecord(
                    incident_id=incident_id,
                    status="VERIFIED",
                    deduplicated=False,
                    trace_id=resolved_trace_id,
                    diagnosis_id=diagnosis_id,
                    proposal_id=proposal_id,
                    alert=alert,
                    verification=report,
                    error_message=None,
                    created_at=created_at,
                )

            error_message = state.get("error_message") or "诊断工作流未能获取确定性不变量结果"
            return IncidentRecord(
                incident_id=incident_id,
                status="VERIFY_FAILED",
                deduplicated=False,
                trace_id=resolved_trace_id,
                diagnosis_id=diagnosis_id,
                proposal_id=proposal_id,
                alert=alert,
                verification=None,
                error_message=error_message,
                created_at=created_at,
            )
        except Exception as exc:
            logger.exception(
                "告警自动诊断工作流失败：trace_id=%s, incident_id=%s, template_no=%s, anomaly_type=%s",
                trace_id,
                incident_id,
                alert.template_no,
                alert.anomaly_type,
            )
            return IncidentRecord(
                incident_id=incident_id,
                status="VERIFY_FAILED",
                deduplicated=False,
                trace_id=trace_id,
                diagnosis_id=None,
                proposal_id=None,
                alert=alert,
                verification=None,
                error_message=str(exc),
                created_at=created_at,
            )

    async def _run_legacy_verification(
        self,
        *,
        incident_id: str,
        created_at: datetime,
        alert: AlertWebhookRequest,
        trace_id: str | None,
    ) -> IncidentRecord:
        try:
            report = await self.verification_service.verify_template(alert.template_no)
            logger.info(
                "告警自动不变量排查完成：trace_id=%s, incident_id=%s, template_no=%s, status=%s",
                trace_id,
                incident_id,
                alert.template_no,
                report.status,
            )
            return IncidentRecord(
                incident_id=incident_id,
                status="VERIFIED",
                deduplicated=False,
                trace_id=trace_id,
                alert=alert,
                verification=report,
                error_message=None,
                created_at=created_at,
            )
        except Exception as exc:
            logger.exception(
                "告警自动不变量排查失败：trace_id=%s, incident_id=%s, template_no=%s, anomaly_type=%s",
                trace_id,
                incident_id,
                alert.template_no,
                alert.anomaly_type,
            )
            return IncidentRecord(
                incident_id=incident_id,
                status="VERIFY_FAILED",
                deduplicated=False,
                trace_id=trace_id,
                alert=alert,
                verification=None,
                error_message=str(exc),
                created_at=created_at,
            )

    def _store_record(self, record: IncidentRecord, *, completed: bool = False) -> None:
        if self.store is not None:
            cooldown = timedelta(seconds=self.cooldown_seconds) if completed else None
            self.store.save(record, cooldown=cooldown)
            return

        key = (record.alert.template_no, record.alert.anomaly_type)
        now = time.monotonic()
        if completed and self.cooldown_seconds > 0:
            current = self._get_valid_cooldown_record(key, datetime.now(timezone.utc), now)
            if current is None or SEVERITY_RANK[current.alert.severity] <= SEVERITY_RANK[record.alert.severity]:
                self._last_by_key[key] = (now, record.incident_id)
        self._records_by_id[record.incident_id] = record
        if len(self._records_by_id) > self._max_records:
            self._records_by_id.popitem(last=False)
