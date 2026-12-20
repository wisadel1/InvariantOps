import asyncio
from collections import deque
from datetime import datetime, timezone
import logging
import time
import uuid

from app.schemas.alert import (
    AlertWebhookRequest,
    IncidentListResponse,
    IncidentRecord,
)
from app.services.incident_store import SQLiteIncidentStore
from app.services.invariant_verification_service import (
    InvariantVerificationService,
)

logger = logging.getLogger(__name__)


class AlertIncidentService:
    """接收业务告警，执行冷却窗节流、确定性不变量诊断及可选 SQLite 持久化。"""

    def __init__(
        self,
        verification_service: InvariantVerificationService,
        cooldown_seconds: float = 30.0,
        max_records: int = 100,
        store: SQLiteIncidentStore | None = None,
    ):
        self.verification_service = verification_service
        self.cooldown_seconds = max(0.0, cooldown_seconds)
        self.store = store
        self._records: deque[IncidentRecord] = deque(maxlen=max_records)
        self._records_by_id: dict[str, IncidentRecord] = {}
        self._last_by_key: dict[tuple[str, str], tuple[float, str]] = {}
        self._key_locks: dict[tuple[str, str], asyncio.Lock] = {}

    async def handle_alert(
        self,
        alert: AlertWebhookRequest,
        trace_id: str | None = None,
    ) -> IncidentRecord:
        dedup_key = (alert.template_no, alert.anomaly_type)
        lock = self._key_locks.setdefault(dedup_key, asyncio.Lock())

        async with lock:
            now_mono = time.monotonic()
            cached = self._get_valid_cooldown_record(dedup_key, now_mono)
            if cached is not None:
                logger.info(
                    "告警命中冷却窗，复用已有工单：trace_id=%s, template_no=%s, anomaly_type=%s, incident_id=%s",
                    trace_id,
                    alert.template_no,
                    alert.anomaly_type,
                    cached.incident_id,
                )
                return cached.model_copy(update={"deduplicated": True})

            record = await self._verify_and_create_record(alert, trace_id=trace_id)
            self._store_record(record, dedup_key, time.monotonic())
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
            for record in reversed(self._records)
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
        now_mono: float,
    ) -> IncidentRecord | None:
        if self.cooldown_seconds <= 0:
            return None
        entry = self._last_by_key.get(dedup_key)
        if entry is None:
            return None
        last_mono, incident_id = entry
        if now_mono - last_mono >= self.cooldown_seconds:
            return None
        return self.get_incident(incident_id)

    async def _verify_and_create_record(
        self,
        alert: AlertWebhookRequest,
        trace_id: str | None = None,
    ) -> IncidentRecord:
        incident_id = f"inc_{uuid.uuid4().hex[:12]}"
        created_at = datetime.now(timezone.utc)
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

    def _store_record(
        self,
        record: IncidentRecord,
        dedup_key: tuple[str, str],
        recorded_mono: float,
    ) -> None:
        if self.store is not None:
            self.store.save(record)
        else:
            if self._records.maxlen and len(self._records) == self._records.maxlen:
                evicted = self._records[0]
                self._records_by_id.pop(evicted.incident_id, None)
            self._records.append(record)
            self._records_by_id[record.incident_id] = record
        self._last_by_key[dedup_key] = (recorded_mono, record.incident_id)
