import json

import pytest

from app.evaluation.comparison import compare


def test_gemini_blocks_do_not_trigger_rule_fallback():
    from unittest.mock import Mock
    from langchain_core.messages import AIMessage
    from app.agent.nodes.plan import make_plan_investigation_node

    model = Mock()
    model.invoke.return_value = AIMessage(content=[
        {"type": "text", "text": '```json\n{"next_tools": ['},
        {"type": "text", "text": '{"name":"list_invariants","args":{}}]}\n```'},
    ])
    plan = make_plan_investigation_node(model)({"template_no": "T1"})["diagnosis_plan"]
    assert plan["reason"] == "llm_plan"
    assert plan["next_tools"] == [{"name": "list_invariants", "args": {}}]


@pytest.mark.asyncio
async def test_offline_comparison(tmp_path):
    rows = await compare(tmp_path)
    assert len(rows) == 9 == len({r["id"] for r in rows})
    assert {r["group"] for r in rows} == {"A", "B", "C"}
    for r in rows:
        assert r["mode"] == "script" and r["tokens"] is None
        assert not r["errors"] and 0 < len(r["tools"]) <= 6
        assert not {"propose_repair", "reverify_invariants"}.intersection(r["tools"])
        if r["group"] == "A" or (r["group"] == "C" and not r["held_out"]):
            assert r["model_calls"] == 0
        assert r["verdict"] == r["expected"]
    cards = json.loads((tmp_path / "blind.json").read_text(encoding="utf8"))
    assert len(cards) == 3
    assert {c["id"] for c in cards} == {r["id"] for r in rows if r["held_out"]}
    assert all(set(c) == {"id", "evidence", "hypotheses"} for c in cards)
    assert sum(bool(c["hypotheses"]) for c in cards) == 2
    assert all(h["verification_status"] == "UNVERIFIED" for c in cards for h in c["hypotheses"])
