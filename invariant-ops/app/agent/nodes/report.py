from typing import Any

from app.agent.state import DiagnosisState
from app.clients.campus_coupon import CampusCouponClient, CampusCouponError
from app.services.history_service import HistoryService
from app.services.incident_store import SQLiteIncidentStore
from app.services.report_service import ReportService


def make_generate_report_node(
    *,
    report_service: ReportService | None = None,
    incident_store: SQLiteIncidentStore | None = None,
    history_service: HistoryService | None = None,
    campus_coupon_client: CampusCouponClient | None = None,
):
    """Build 6-layer DiagnosisReport and persist summary to SQLite investigation_runs (TASK-702)."""
    svc = report_service or ReportService()

    async def generate_report_node(state: DiagnosisState) -> dict[str, Any]:
        proposal_dict: dict[str, Any] | None = None
        proposal_id = state.get("proposal_id")
        if campus_coupon_client is not None and proposal_id and state.get("trace_id"):
            try:
                dto = await campus_coupon_client.get_proposal(
                    proposal_id, trace_id=state["trace_id"]
                )
                proposal_dict = dto.model_dump(mode="json")
            except CampusCouponError:
                proposal_dict = None

        report = svc.build_report(state, proposal=proposal_dict)
        report_dict = report.model_dump(mode="json")

        if incident_store is not None:
            incident_store.save_investigation_run(
                diagnosis_id=report.metadata.diagnosis_id,
                trace_id=report.metadata.original_trace_id,
                template_no=report.metadata.template_no or None,
                status="COMPLETED",
                proposal_id=proposal_id,
                final_status=report.metadata.final_status,
                report=report_dict,
                updated_at=report.metadata.finished_at,
            )

        if history_service is not None:
            history_service.record_from_report(
                report,
                symptom=state.get("user_request") or None,
            )

        return {
            "final_status": report.metadata.final_status,
            "final_report": report_dict,
        }

    return generate_report_node
