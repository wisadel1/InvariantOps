from datetime import datetime, timezone
import json
from pathlib import Path
import sqlite3
import threading
from typing import Any
from uuid import uuid4

from app.schemas.history import HistoricalCase
from app.schemas.report import DiagnosisReport


def _to_utc_iso(dt: datetime) -> str:
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc).isoformat()


class HistoryService:
    """SQLite-backed historical case repository with pure substring similarity search (REQ-901).

    Stored in data/invariant_ops.db table `historical_cases`, strictly isolated from
    LangGraph `data/checkpoints.db`. No embeddings or vector store in V1.
    """

    def __init__(self, db_path: str = "data/invariant_ops.db") -> None:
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
                CREATE TABLE IF NOT EXISTS historical_cases (
                    case_id TEXT PRIMARY KEY,
                    diagnosis_id TEXT NOT NULL,
                    template_no TEXT NOT NULL,
                    invariant_id TEXT NOT NULL,
                    symptom TEXT NOT NULL,
                    root_cause_codes_json TEXT NOT NULL,
                    root_cause_confirmed INTEGER NOT NULL,
                    evidence_summary_json TEXT NOT NULL,
                    action_type TEXT,
                    execution_reported_status TEXT,
                    reverification_verdict TEXT,
                    created_at TEXT NOT NULL
                )
                """
            )
            self._conn.execute(
                """
                CREATE INDEX IF NOT EXISTS idx_historical_cases_invariant
                ON historical_cases (invariant_id, created_at DESC)
                """
            )
            self._conn.execute(
                """
                CREATE INDEX IF NOT EXISTS idx_historical_cases_diagnosis
                ON historical_cases (diagnosis_id)
                """
            )

    def record_case(
        self,
        *,
        diagnosis_id: str,
        template_no: str,
        invariant_id: str,
        symptom: str,
        root_cause_codes: list[str] | None = None,
        root_cause_confirmed: bool = False,
        evidence_summary: dict[str, Any] | None = None,
        action_type: str | None = None,
        execution_reported_status: str | None = None,
        reverification_verdict: str | None = None,
        created_at: datetime | None = None,
        case_id: str | None = None,
        deterministic_overall_status: str | None = None,
    ) -> HistoricalCase:
        """Persist a case while enforcing that unverified/INCONCLUSIVE results never get confirmed=True."""
        codes = [c for c in (root_cause_codes or []) if isinstance(c, str) and c and c != "SAMPLING_INCONCLUSIVE"]
        # Hard guard: when caller supplies deterministic status, ONLY FAIL allows confirmed=True.
        confirmed = bool(root_cause_confirmed)
        if deterministic_overall_status is not None and deterministic_overall_status != "FAIL":
            confirmed = False
        if confirmed and not codes:
            raise ValueError(
                "root_cause_confirmed=True requires non-empty confirmed root_cause_codes"
            )

        record = HistoricalCase(
            case_id=case_id or f"case_{uuid4().hex[:12]}",
            diagnosis_id=diagnosis_id,
            template_no=template_no,
            invariant_id=invariant_id,
            symptom=symptom,
            root_cause_codes=codes,
            root_cause_confirmed=confirmed,
            evidence_summary=dict(evidence_summary or {}),
            action_type=action_type,
            execution_reported_status=execution_reported_status,
            reverification_verdict=reverification_verdict,
            created_at=(created_at or datetime.now(timezone.utc)).astimezone(timezone.utc),
        )
        with self._lock, self._conn:
            self._conn.execute(
                """
                INSERT OR REPLACE INTO historical_cases (
                    case_id, diagnosis_id, template_no, invariant_id, symptom,
                    root_cause_codes_json, root_cause_confirmed, evidence_summary_json,
                    action_type, execution_reported_status, reverification_verdict,
                    created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    record.case_id,
                    record.diagnosis_id,
                    record.template_no,
                    record.invariant_id,
                    record.symptom,
                    json.dumps(record.root_cause_codes, ensure_ascii=False),
                    1 if record.root_cause_confirmed else 0,
                    json.dumps(record.evidence_summary, ensure_ascii=False, default=str),
                    record.action_type,
                    record.execution_reported_status,
                    record.reverification_verdict,
                    _to_utc_iso(record.created_at),
                ),
            )
        return record

    def record_from_report(
        self,
        report: DiagnosisReport,
        *,
        symptom: str | None = None,
    ) -> HistoricalCase | None:
        """Persist a completed DiagnosisReport strictly when deterministic verification or reverification exists."""
        det = report.deterministic_verification or {}
        overall_status = det.get("overall_status") if isinstance(det, dict) else None
        rev = report.reverification or {}
        rev_verdict = rev.get("verdict") if isinstance(rev, dict) else None

        if overall_status is None and rev_verdict is None:
            return None

        violated = list(det.get("violated_invariants") or []) if isinstance(det, dict) else []
        invariant_id = violated[0] if violated else (
            (report.repair_proposal or {}).get("invariant_id") or "STOCK_CONSISTENCY"
        )
        confirmed_codes = list(report.confirmed_root_causes or [])
        human_approved = (
            isinstance(report.approval_record, dict)
            and report.approval_record.get("decision") == "APPROVE"
        )
        confirmed = (
            overall_status == "FAIL"
            and len(confirmed_codes) > 0
            and (rev_verdict is not None or human_approved)
        )

        exec_status = None
        if report.execution_record is not None and isinstance(report.execution_record.record, dict):
            exec_status = report.execution_record.record.get("reported_status")

        action_type = (report.repair_proposal or {}).get("action_type")
        evidence_summary = {
            "overall_status": overall_status,
            "final_status": report.metadata.final_status,
            "evidence_count": len(report.evidence),
            "evidence_types": sorted({e.evidence_type for e in report.evidence}),
            "evidence_ids": [e.evidence_id for e in report.evidence],
        }
        resolved_symptom = (
            symptom
            or (
                f"{report.metadata.template_no} {overall_status or report.metadata.final_status} "
                f"{','.join(confirmed_codes) if confirmed_codes else report.metadata.final_status}"
            )
        )
        return self.record_case(
            case_id=f"case_{report.metadata.diagnosis_id}",
            diagnosis_id=report.metadata.diagnosis_id,
            template_no=report.metadata.template_no or "UNKNOWN",
            invariant_id=invariant_id,
            symptom=resolved_symptom,
            root_cause_codes=confirmed_codes,
            root_cause_confirmed=confirmed,
            deterministic_overall_status=overall_status,
            evidence_summary=evidence_summary,
            action_type=action_type,
            execution_reported_status=exec_status,
            reverification_verdict=rev_verdict,
            created_at=report.metadata.finished_at,
        )

    def search_cases(
        self,
        *,
        invariant_id: str | None = None,
        root_cause_code: str | None = None,
        keyword: str | None = None,
        limit: int = 20,
    ) -> tuple[int, list[HistoricalCase]]:
        safe_limit = max(1, min(limit, 100))
        inv_filter = invariant_id.strip() if isinstance(invariant_id, str) and invariant_id.strip() else None
        rc_filter = root_cause_code.strip() if isinstance(root_cause_code, str) and root_cause_code.strip() else None
        kw_filter = keyword.strip().lower() if isinstance(keyword, str) and keyword.strip() else None

        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM historical_cases ORDER BY created_at DESC"
            ).fetchall()

        scored: list[tuple[int, int, str, HistoricalCase]] = []
        for row in rows:
            item = self._row_to_case(row)
            score = 0

            if inv_filter is not None:
                if item.invariant_id != inv_filter:
                    continue
                score += 4

            if rc_filter is not None:
                if rc_filter not in item.root_cause_codes:
                    continue
                score += 4

            if kw_filter is not None:
                haystack = " ".join(
                    [
                        item.symptom,
                        item.template_no,
                        item.invariant_id,
                        " ".join(item.root_cause_codes),
                        item.action_type or "",
                        json.dumps(item.evidence_summary, ensure_ascii=False),
                    ]
                ).lower()
                if kw_filter not in haystack:
                    continue
                score += 2
                if kw_filter in item.symptom.lower():
                    score += 1

            scored.append(
                (
                    score,
                    1 if item.root_cause_confirmed else 0,
                    _to_utc_iso(item.created_at),
                    item,
                )
            )

        scored.sort(key=lambda entry: (entry[0], entry[1], entry[2]), reverse=True)
        total = len(scored)
        items = [entry[3] for entry in scored[:safe_limit]]
        return total, items

    def get_case(self, case_id: str) -> HistoricalCase | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM historical_cases WHERE case_id = ?",
                (case_id,),
            ).fetchone()
        return self._row_to_case(row) if row is not None else None

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    @staticmethod
    def _row_to_case(row: sqlite3.Row) -> HistoricalCase:
        return HistoricalCase(
            case_id=row["case_id"],
            diagnosis_id=row["diagnosis_id"],
            template_no=row["template_no"],
            invariant_id=row["invariant_id"],
            symptom=row["symptom"],
            root_cause_codes=json.loads(row["root_cause_codes_json"]),
            root_cause_confirmed=bool(row["root_cause_confirmed"]),
            evidence_summary=json.loads(row["evidence_summary_json"]),
            action_type=row["action_type"],
            execution_reported_status=row["execution_reported_status"],
            reverification_verdict=row["reverification_verdict"],
            created_at=row["created_at"],
        )
