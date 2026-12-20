from pathlib import Path
import sqlite3
import threading

from app.schemas.alert import AlertWebhookRequest, IncidentRecord
from app.schemas.invariant import InvariantVerificationReport


class SQLiteIncidentStore:
    """基于本地 SQLite 的轻量级工单持久化仓库（不写入业务 MySQL）。"""

    def __init__(self, db_path: str = "data/incidents.db"):
        self.db_path = db_path
        if db_path != ":memory:":
            Path(db_path).parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._conn = sqlite3.connect(db_path, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._init_schema()

    def _init_schema(self) -> None:
        with self._lock, self._conn:
            self._conn.execute(
                """
                CREATE TABLE IF NOT EXISTS incidents (
                    incident_id TEXT PRIMARY KEY,
                    template_no TEXT NOT NULL,
                    anomaly_type TEXT NOT NULL,
                    source TEXT NOT NULL,
                    severity TEXT NOT NULL,
                    status TEXT NOT NULL,
                    trace_id TEXT,
                    alert_json TEXT NOT NULL,
                    verification_json TEXT,
                    error_message TEXT,
                    created_at TEXT NOT NULL
                )
                """
            )
            self._conn.execute(
                """
                CREATE INDEX IF NOT EXISTS idx_incidents_template_created
                ON incidents (template_no, created_at DESC)
                """
            )
            self._conn.execute(
                """
                CREATE INDEX IF NOT EXISTS idx_incidents_created
                ON incidents (created_at DESC)
                """
            )

    def save(self, record: IncidentRecord) -> None:
        verification_json = (
            record.verification.model_dump_json()
            if record.verification is not None
            else None
        )
        with self._lock, self._conn:
            self._conn.execute(
                """
                INSERT OR REPLACE INTO incidents (
                    incident_id, template_no, anomaly_type, source, severity,
                    status, trace_id, alert_json, verification_json,
                    error_message, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    record.incident_id,
                    record.alert.template_no,
                    record.alert.anomaly_type,
                    record.alert.source,
                    record.alert.severity,
                    record.status,
                    record.trace_id,
                    record.alert.model_dump_json(),
                    verification_json,
                    record.error_message,
                    record.created_at.isoformat(),
                ),
            )

    def get(self, incident_id: str) -> IncidentRecord | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM incidents WHERE incident_id = ?",
                (incident_id,),
            ).fetchone()
        return self._row_to_record(row) if row is not None else None

    def list(
        self,
        template_no: str | None = None,
        limit: int = 20,
    ) -> tuple[int, list[IncidentRecord]]:
        safe_limit = max(1, limit)
        with self._lock:
            if template_no is not None:
                total = self._conn.execute(
                    "SELECT COUNT(*) FROM incidents WHERE template_no = ?",
                    (template_no,),
                ).fetchone()[0]
                rows = self._conn.execute(
                    """
                    SELECT * FROM incidents
                    WHERE template_no = ?
                    ORDER BY created_at DESC
                    LIMIT ?
                    """,
                    (template_no, safe_limit),
                ).fetchall()
            else:
                total = self._conn.execute(
                    "SELECT COUNT(*) FROM incidents"
                ).fetchone()[0]
                rows = self._conn.execute(
                    """
                    SELECT * FROM incidents
                    ORDER BY created_at DESC
                    LIMIT ?
                    """,
                    (safe_limit,),
                ).fetchall()
        return int(total), [self._row_to_record(row) for row in rows]

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    @staticmethod
    def _row_to_record(row: sqlite3.Row) -> IncidentRecord:
        verification = (
            InvariantVerificationReport.model_validate_json(row["verification_json"])
            if row["verification_json"] is not None
            else None
        )
        return IncidentRecord(
            incident_id=row["incident_id"],
            status=row["status"],
            deduplicated=False,
            trace_id=row["trace_id"],
            alert=AlertWebhookRequest.model_validate_json(row["alert_json"]),
            verification=verification,
            error_message=row["error_message"],
            created_at=row["created_at"],
        )
