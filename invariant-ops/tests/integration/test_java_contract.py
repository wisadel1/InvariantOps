"""Live Java <-> Python CampusCouponClient contract test (TASK-303).

Run only when a live campus-coupon server (with MySQL/Redis) is running:
    RUN_LIVE_JAVA_CONTRACT=1 JAVA_API_BASE_URL=http://localhost:8080 \
    JAVA_AGENT_API_KEY=<key> JAVA_TEST_TEMPLATE_NO=<templateNo> \
    pytest -m integration tests/integration/test_java_contract.py
"""

import os
import uuid
from datetime import datetime, timedelta, timezone

import pytest

from app.clients.campus_coupon import (
    CampusCouponAuthError,
    CampusCouponClient,
    CampusCouponConflictError,
    CampusCouponNotFoundError,
)
from app.clients.campus_coupon.schemas import (
    CreateProposalRequestDTO,
    SubmitReverificationRequestDTO,
)


pytestmark = pytest.mark.integration


def _require_live_env() -> tuple[str, str, str]:
    if os.getenv("RUN_LIVE_JAVA_CONTRACT") != "1":
        pytest.skip("BLOCKED: RUN_LIVE_JAVA_CONTRACT!=1 (no live Java service configured)")
    base_url = os.environ["JAVA_API_BASE_URL"]
    api_key = os.environ["JAVA_AGENT_API_KEY"]
    template_no = os.environ["JAVA_TEST_TEMPLATE_NO"]
    return base_url, api_key, template_no


@pytest.mark.asyncio
async def test_live_java_contract_all_nine_endpoints_and_errors():
    base_url, api_key, template_no = _require_live_env()
    run_id = uuid.uuid4().hex[:8]
    trace_id = f"contract-m3-{run_id}"

    async with CampusCouponClient(base_url, api_key) as client:
        # 1. health
        health = await client.health(trace_id=trace_id)
        assert health.status == "ok"

        # 2. stock snapshot
        snap = await client.get_stock_snapshot(template_no, trace_id=trace_id)
        assert snap.template_no == template_no

        # 3. verify invariants
        ver = await client.verify_invariants(template_no, trace_id=trace_id, samples=3, interval_ms=0)
        assert ver.trace_id == trace_id

        # 4. issuance audit
        issuance = await client.audit_issuance(template_no, trace_id=trace_id)
        assert issuance.template_no == template_no

        # 5. order audit
        orders = await client.audit_orders(template_no, trace_id=trace_id)
        assert orders.template_no == template_no

        # 6. logs
        logs = await client.search_logs(trace_id=trace_id, filter_trace_id=trace_id, limit=10)
        assert logs.total <= 10

        # 7. create proposal (NO_ACTION for safe smoke test)
        expires = (datetime.now(timezone.utc) + timedelta(hours=1)).strftime("%Y-%m-%dT%H:%M:%SZ")
        created = await client.create_proposal(
            CreateProposalRequestDTO(
                idempotency_key=f"contract-{trace_id}",
                diagnosis_id=f"diag-{trace_id}",
                trace_id=trace_id,
                template_no=template_no,
                invariant_id="STOCK_CONSISTENCY",
                action_type="NO_ACTION",
                root_cause_codes=[],
                evidence_ids=["E001"],
                risk_level="LOW",
                risk_summary="contract smoke test",
                prohibited_actions=[],
                precheck_checklist=[],
                expires_at=expires,
            ),
            trace_id=trace_id,
        )
        # 8. get proposal
        fetched = await client.get_proposal(created.proposal_id, trace_id=trace_id)
        assert fetched.proposal_id == created.proposal_id

        # 9. submit_reverification expects 409 conflict on PENDING_REVIEW (validates contract wire format)
        with pytest.raises(CampusCouponConflictError):
            await client.submit_reverification(
                created.proposal_id,
                SubmitReverificationRequestDTO(
                    idempotency_key=f"rev-{trace_id}",
                    verification_id=ver.verification_id,
                    reverify_trace_id=f"{trace_id}-rev",
                    verdict="VERIFIED_INCONCLUSIVE",
                    before_snapshot={},
                    after_snapshot={},
                    evidence_ids=["E101"],
                    summary="contract check",
                    verified_at=datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
                ),
                trace_id=f"{trace_id}-rev",
            )

        # 404 check
        with pytest.raises(CampusCouponNotFoundError):
            await client.get_stock_snapshot("NO_SUCH_TEMPLATE_CONTRACT", trace_id=trace_id)

    # 401 check
    async with CampusCouponClient(base_url, "invalid-agent-key") as bad_client:
        with pytest.raises(CampusCouponAuthError):
            await bad_client.health(trace_id=trace_id)
