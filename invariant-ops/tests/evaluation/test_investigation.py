import pytest

from app.evaluation.investigation import run


@pytest.mark.asyncio
async def test_isolated_read_only_investigation():
    result = await run(False)
    assert [t["tool_name"] for t in result["execution_trace"]] == [
        "verify_invariants", "get_stock_snapshot", "audit_issuance"]
    assert all(t["status"] == "SUCCESS" for t in result["execution_trace"])
    assert [e["method"] for e in result["events"] if "method" in e] == ["GET"] * 3
    assert [e["evidence_id"] for e in result["evidence"]] == ["E001", "E002", "E003"]
    assert result["events"][-1]["model_output"] == {"hypotheses": []}
    report = result["final_report"]
    assert report["metadata"]["final_status"] == "INCONCLUSIVE"
    assert not report["confirmed_root_causes"]
    assert not report["repair_proposal"]
