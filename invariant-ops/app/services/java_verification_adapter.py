from datetime import datetime, timezone
from uuid import uuid4

from app.clients.campus_coupon import CampusCouponClient
from app.clients.campus_coupon.schemas import InvariantVerificationDTO
from app.schemas.invariant import InvariantCheckResult, InvariantVerificationReport


def dto_to_verification_report(dto: InvariantVerificationDTO) -> InvariantVerificationReport:
    """Adapt Java InvariantVerificationDTO to legacy InvariantVerificationReport for AlertIncidentService."""
    checks: list[InvariantCheckResult] = []
    for item in dto.checks:
        severity = item.severity if item.severity in ("CRITICAL", "HIGH", "MEDIUM") else "MEDIUM"
        checks.append(
            InvariantCheckResult(
                invariant_id=item.invariant_id,
                name=item.name,
                status=item.status,
                severity=severity,
                root_causes=list(item.root_cause_codes),
                summary=item.summary,
                evidence=dict(item.evidence),
            )
        )
    try:
        verified_at = datetime.fromisoformat(dto.verified_at.replace("Z", "+00:00"))
    except ValueError:
        verified_at = datetime.now(timezone.utc)

    return InvariantVerificationReport(
        template_no=dto.template_no,
        status=dto.overall_status,
        checks=checks,
        violated_invariants=list(dto.violated_invariants),
        root_causes=list(dto.root_cause_codes),
        suggested_actions=list(dto.suggested_actions),
        verified_at=verified_at,
    )


class JavaInvariantVerificationAdapter:
    """HTTP-backed verification facade replacing direct MySQL/Redis verification in app.main."""

    def __init__(self, client: CampusCouponClient) -> None:
        self._client = client

    async def verify_template(
        self,
        template_no: str,
        trace_id: str | None = None,
    ) -> InvariantVerificationReport:
        effective_trace_id = trace_id or f"alert-{uuid4().hex[:12]}"
        dto = await self._client.verify_invariants(
            template_no,
            trace_id=effective_trace_id,
        )
        return dto_to_verification_report(dto)
