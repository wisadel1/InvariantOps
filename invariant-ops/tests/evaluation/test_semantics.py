import json
import pytest

from app.evaluation.direction import prepare
from app.evaluation.semantics import variant, jobs


@pytest.mark.asyncio
@pytest.mark.parametrize("case,gap", [("high",5), ("low",-5), ("settled",0)])
async def test_semantics(case, gap):
    original, _ = await prepare(case)
    before = json.dumps(original)
    a,b,c,d = [variant(original, k) for k in "ABCD"]
    assert a == original and json.dumps(original) == before
    assert a[0] == b[0] == c[0] == d[0]
    pa,pb,pc,pd = [json.loads(x[1]["content"]) for x in [a,b,c,d]]
    assert pd.pop("direction_check")["redis_minus_db_remaining"] == gap
    assert pd == pc
    assert pc.pop("definitions") and pc == pb
    assert pb["observations"][1]["facts"]["issued_rows_minus_counter"] == 0
    assert pb["observations"][3]["facts"]["redis_minus_db_remaining"] == gap
    for left,right in zip(pa["observations"],pb["observations"]):
        assert left["evidence_id"] == right["evidence_id"]
        assert list(left["facts"].values()) == list(right["facts"].values())
    assert pb["claim_flow"]["facts"][0]["delta_db_remaining"] == 0
    assert pb["claim_flow"]["facts"][1]["available_log_type"] == "failed"
    assert len(jobs()) == 24 and all(jobs().count((case,g)) == 2 for g in "ABCD")
