import pytest
from app.evaluation.direction import prepare, validate, schedule, estimate


@pytest.mark.asyncio
async def test_balanced_synthetic_inputs():
    jobs = list(schedule())
    assert len(jobs) == 18 and all(jobs.count(j) == 2 for j in jobs)
    assert sum(estimate(mode, 1500, 2048 if mode=="flash_think" else 1024)
               for case, mode in jobs) < .44
    for case, diff in [("high", 5), ("low", -5), ("settled", 0)]:
        messages, refs = await prepare(case)
        import json
        payload = json.loads(messages[1]["content"])
        assert payload["observations"][-1]["facts"]["difference"] == diff
        assert len(refs) == 4 and len(payload["claim_flow"]["facts"]) == 9
        current, visible = await prepare(case, legacy=False)
        assert visible == refs
        body = json.loads(current[1]["content"])
        check = body["claim_flow"]["direction_check"]
        assert check["redis_minus_db_remaining"] == diff
        assert check["compatible_with_pending_reservations_alone"] is (diff < 0)
        assert check["evidence_id"] == body["observations"][-1]["evidence_id"]


def test_rejection_diagnostics():
    good = dict(category="OTHER", description="test", supporting_evidence_ids=["E001"],
                missing_evidence=["test"])
    items, reasons = validate({"hypotheses":[good, dict(good, category="BAD"),
                                             dict(good, supporting_evidence_ids=["E099"])]}, {"E001"})
    assert len(items) == 1 and reasons == ["category:literal_error","invalid_reference"]
    assert validate({"hypotheses":[]}, set()) == ([], [])
