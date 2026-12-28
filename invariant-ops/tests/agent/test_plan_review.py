import json
from unittest.mock import AsyncMock, Mock

import pytest
from langchain_core.messages import AIMessage

from app.agent.nodes.plan import make_plan_investigation_node
from app.agent.nodes.inconclusive import make_inconclusive_node
from app.evaluation.context_pair import state
from test_terminal_summary import candidate


def reply(label, tools=()):
    return AIMessage(content=json.dumps(dict(hypothesis=label, next_tools=tools)))


def test_empty_plan_reconsidered_only_with_gap():
    data = state()
    data["evidence"] = data["evidence"][:1]
    tool = dict(name="get_stock_snapshot", args={"template_no": data["template_no"]})
    model = Mock()
    model.invoke.side_effect = [reply(candidate()), reply(None, [tool])]
    plan = make_plan_investigation_node(model)(data)["diagnosis_plan"]
    assert plan["next_tools"] == [tool] and plan["replans_used"] == 1
    assert "missing_snapshot" in model.invoke.call_args.args[0][1].content
    for sample, label in [(state(), candidate()), (data, None)]:
        model.invoke.side_effect = [reply(label)]
        assert make_plan_investigation_node(model)(sample)["diagnosis_plan"]["replans_used"] == 0


@pytest.mark.asyncio
async def test_rejected_actions_do_not_fill_summary():
    data = state()
    model = Mock()
    model.invoke.side_effect = [reply(dict(candidate(), description=str(i)),
                                      [dict(name="audit_orders", args={"template_no": "other"})])
                                for i in range(3)]
    data.update(make_plan_investigation_node(model)(data))
    assert not data["diagnosis_plan"]["pending_labels"]
    assert data["diagnosis_plan"]["replans_used"] == 2
    summary = AsyncMock()
    summary.ainvoke.return_value = AIMessage(content='{"hypotheses":[]}')
    out = await make_inconclusive_node(summary)(data)
    payload = json.loads(summary.ainvoke.call_args.args[0][-1].content)
    assert payload["limit"] == 3 and payload["draft"]["description"] == "2"
    assert out["hypotheses"] == []
