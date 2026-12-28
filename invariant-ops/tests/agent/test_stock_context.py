import pytest
from pydantic import ValidationError

from app.agent.nodes.plan import eligible_refs
from app.agent.planner_memory import MAX_BYTES, build_memory
from app.agent.stock_context import stock_context
from app.schemas.hypothesis import OpenCandidate
from test_planner_memory import snapshot, state
from test_terminal_summary import candidate


@pytest.mark.parametrize("qty", [94, 99, 104, None])
def test_latest_direction(qty):
    data = state(*(snapshot(100, i) for i in range(1, 25)), snapshot(qty, 25))
    memory = build_memory(data, 12, named=True)
    assert len(memory.model_dump_json().encode()) <= MAX_BYTES
    facts = [dict(event="reserve", redis=-1, actual=0, evidence="none")]
    flow = stock_context(facts, memory, data, eligible_refs(memory, data))["claim_flow"]
    if qty is None:
        assert "direction_check" not in flow
    else:
        check = flow["direction_check"]
        assert check["evidence_id"] == "E025"
        assert check["redis_minus_db_remaining"] == qty - 99
        assert check["compatible_with_pending_reservations_alone"] is (qty < 99)


def test_discard_only_presentation_strings():
    base = candidate()
    extra = dict(title="a", explanation="b", reason="c", summary="d")
    assert OpenCandidate.model_validate(dict(base, **extra)) == OpenCandidate.model_validate(base)
    for invalid in [dict(title=[]), dict(verification_status="SUPPORTED"), dict(unknown="x"),
                    dict(category="OTHER_BAD"), dict(supporting_evidence_ids=[])]:
        with pytest.raises(ValidationError):
            OpenCandidate.model_validate({**base, **extra, **invalid})
