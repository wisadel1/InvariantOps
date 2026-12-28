from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import sqlite3
import threading
from typing import Any

from app.schemas.alert import SEVERITY_RANK, AlertWebhookRequest, IncidentRecord
from app.schemas.invariant import InvariantVerificationReport


def _to_utc_iso(dt: datetime) -> str:
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc).isoformat()


def _parse_utc(raw: str) -> datetime:
    dt = datetime.fromisoformat(raw.replace("Z", "+00:00"))
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


class SQLiteIncidentStore:
    """基于本地 SQLite（data/invariant_ops.db）的轻量级工单、冷却窗与诊断索引持久化仓库。

    不写入业务 MySQL，且与 LangGraph data/checkpoints.db 严格分离（data-model.md §3）。
    注：旧路径 data/incidents.db 仅属过渡期历史文件，V1.3 统一切换至 data/invariant_ops.db。
    """

    def __init__(self, db_path: str = "data/invariant_ops.db"):
        self.db_path = db_path
        if db_path != ":memory:":
            Path(db_path).parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._conn = sqlite3.connect(db_path, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        try:
            if db_path != ":memory:":
                self._conn.execute("PRAGMA journal_mode=WAL;")
            self._conn.execute("PRAGMA busy_timeout=5000;")
            self._init_schema()
        except Exception:
            self._conn.close()
            raise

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
                    diagnosis_id TEXT,
                    proposal_id TEXT,
                    alert_json TEXT NOT NULL,
                    verification_json TEXT,
                    error_message TEXT,
                    created_at TEXT NOT NULL
                )
                """
            )
            # Safe additive migration for pre-V1.3 SQLite files missing new link columns.
            existing_cols = {
                row["name"]
                for row in self._conn.execute("PRAGMA table_info(incidents)").fetchall()
            }
            if "diagnosis_id" not in existing_cols:
                self._conn.execute("ALTER TABLE incidents ADD COLUMN diagnosis_id TEXT")
            if "proposal_id" not in existing_cols:
                self._conn.execute("ALTER TABLE incidents ADD COLUMN proposal_id TEXT")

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
            self._conn.execute(
                """
                CREATE TABLE IF NOT EXISTS alert_cooldowns (
                    template_no TEXT NOT NULL,
                    anomaly_type TEXT NOT NULL,
                    last_incident_id TEXT NOT NULL,
                    expires_at TEXT NOT NULL,
                    PRIMARY KEY (template_no, anomaly_type)
                )
                """
            )
            self._conn.execute(
                """
                CREATE TABLE IF NOT EXISTS investigation_runs (
                    diagnosis_id TEXT PRIMARY KEY,
                    trace_id TEXT NOT NULL,
                    template_no TEXT,
                    status TEXT NOT NULL,
                    proposal_id TEXT,
                    final_status TEXT,
                    report_json TEXT,
                    updated_at TEXT NOT NULL
                )
                """
            )
            self._conn.execute(
                """
                CREATE INDEX IF NOT EXISTS idx_investigation_runs_updated
                ON investigation_runs (updated_at DESC)
                """
            )

    def save(self, record: IncidentRecord, *, cooldown: timedelta | None = None) -> None:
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
                    status, trace_id, diagnosis_id, proposal_id, alert_json,
                    verification_json, error_message, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    record.incident_id,
                    record.alert.template_no,
                    record.alert.anomaly_type,
                    record.alert.source,
                    record.alert.severity,
                    record.status,
                    record.trace_id,
                    record.diagnosis_id,
                    record.proposal_id,
                    record.alert.model_dump_json(),
                    verification_json,
                    record.error_message,
                    _to_utc_iso(record.created_at),
                ),
            )

            if cooldown is not None and cooldown.total_seconds() > 0:
                key = (record.alert.template_no, record.alert.anomaly_type)
                now = datetime.now(timezone.utc)
                current = self._conn.execute(
                    """SELECT i.severity, c.expires_at FROM alert_cooldowns c
                       JOIN incidents i ON i.incident_id = c.last_incident_id
                       WHERE c.template_no = ? AND c.anomaly_type = ?""", key
                ).fetchone()
                if (current and _parse_utc(current["expires_at"]) > now
                        and SEVERITY_RANK[current["severity"]] > SEVERITY_RANK[record.alert.severity]):
                    return
                self._write_cooldown(*key, record.incident_id, now + cooldown)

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

    def get_active_cooldown(
        self,
        template_no: str,
        anomaly_type: str,
        *,
        now_utc: datetime | None = None,
    ) -> str | None:
        now = (now_utc or datetime.now(timezone.utc)).astimezone(timezone.utc)
        with self._lock:
            row = self._conn.execute(
                """
                SELECT last_incident_id, expires_at
                FROM alert_cooldowns
                WHERE template_no = ? AND anomaly_type = ?
                """,
                (template_no, anomaly_type),
            ).fetchone()
        if row is None:
            return None
        expires_at = _parse_utc(row["expires_at"])
        if now >= expires_at:
            return None
        return str(row["last_incident_id"])

    def set_cooldown(
        self,
        template_no: str,
        anomaly_type: str,
        incident_id: str,
        expires_at: datetime,
    ) -> None:
        with self._lock, self._conn:
            self._write_cooldown(template_no, anomaly_type, incident_id, expires_at)

    def _write_cooldown(
        self, template_no: str, anomaly_type: str, incident_id: str, expires_at: datetime
    ) -> None:
        self._conn.execute(
            """
            INSERT OR REPLACE INTO alert_cooldowns (
                template_no, anomaly_type, last_incident_id, expires_at
            ) VALUES (?, ?, ?, ?)
            """,
            (template_no, anomaly_type, incident_id, _to_utc_iso(expires_at)),
        )

    def reserve_summary(self, diagnosis_id: str, trace_id: str, template_no: str) -> bool:
        """Only the first caller may summarize. Normal report saving replaces RUNNING."""
        with self._lock, self._conn:
            cursor = self._conn.execute(
                """INSERT OR IGNORE INTO investigation_runs
                   (diagnosis_id, trace_id, template_no, status, updated_at)
                   VALUES (?, ?, ?, 'RUNNING', ?)""",
                (diagnosis_id, trace_id, template_no, _to_utc_iso(datetime.now(timezone.utc))),
            )
            return cursor.rowcount == 1

    def save_investigation_run(
        self,
        *,
        diagnosis_id: str,
        trace_id: str,
        template_no: str | None,
        status: str,
        proposal_id: str | None = None,
        final_status: str | None = None,
        report: dict[str, Any] | None = None,
        updated_at: datetime | None = None,
    ) -> None:
        ts = _to_utc_iso(updated_at or datetime.now(timezone.utc))
        report_json = json.dumps(report, ensure_ascii=False, default=str) if report is not None else None
        with self._lock, self._conn:
            self._conn.execute(
                """
                INSERT OR REPLACE INTO investigation_runs (
                    diagnosis_id, trace_id, template_no, status,
                    proposal_id, final_status, report_json, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    diagnosis_id,
                    trace_id,
                    template_no,
                    status,
                    proposal_id,
                    final_status,
                    report_json,
                    ts,
                ),
            )

    def get_investigation_run(self, diagnosis_id: str) -> dict[str, Any] | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM investigation_runs WHERE diagnosis_id = ?",
                (diagnosis_id,),
            ).fetchone()
        if row is None:
            return None
        return {
            "diagnosis_id": row["diagnosis_id"],
            "trace_id": row["trace_id"],
            "template_no": row["template_no"],
            "status": row["status"],
            "proposal_id": row["proposal_id"],
            "final_status": row["final_status"],
            "report": json.loads(row["report_json"]) if row["report_json"] else None,
            "updated_at": row["updated_at"],
        }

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
        col_names = row.keys()
        diagnosis_id = row["diagnosis_id"] if "diagnosis_id" in col_names else None
        proposal_id = row["proposal_id"] if "proposal_id" in col_names else None
        return IncidentRecord(
            incident_id=row["incident_id"],
            status=row["status"],
            deduplicated=False,
            trace_id=row["trace_id"],
            diagnosis_id=diagnosis_id,
            proposal_id=proposal_id,
            alert=AlertWebhookRequest.model_validate_json(row["alert_json"]),
            verification=verification,
            error_message=row["error_message"],
            created_at=row["created_at"],
        )
