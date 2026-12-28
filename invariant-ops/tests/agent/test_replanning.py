import json
from unittest.mock import Mock

from langchain_core.messages import AIMessage

from app.agent.nodes.plan import make_plan_investigation_node
from app.agent.nodes.inconclusive import mark_inconclusive_node
from app.agent.routing import route_after_analyze


def audit(**args):
    return {"name": "audit_issuance", "args": {"template_no": "T1", **args}}


def reply(*tools):
    return AIMessage(content=json.dumps({"next_tools": tools, "hypothesis": "重复补偿"}))


def recent():
    from app.agent.plan_guard import fingerprint
    return {"template_no": "T1", "execution_trace": [{}],
            "diagnosis_plan": {"successful_calls": {fingerprint(audit()): 100.0}}}


def test_stop_and_keep_unverified(monkeypatch):
    monkeypatch.setattr("app.agent.nodes.plan.time.time", lambda: 101)
    model = Mock()
    model.invoke.return_value = reply(audit(page=1))
    state = recent()
    state.update(make_plan_investigation_node(model, max_tool_calls=2)(state))
    assert model.invoke.call_count == 3
    assert state["diagnosis_plan"]["next_tools"] == []
    assert state["diagnosis_plan"]["replans_used"] == 2
    assert route_after_analyze(state) == "mark_inconclusive"
    assert "recent_success" in model.invoke.call_args.args[0][1].content
    assert state["step_count"] == 1 and len(state["execution_trace"]) == 1
    state.update(mark_inconclusive_node(state))
    assert state["final_status"] == "INCONCLUSIVE"
    assert state["hypotheses"][0]["verification_status"] == "UNVERIFIED"
    assert state["hypotheses"][0]["description"] == "重复补偿"


def test_recovery_and_shared_retry_limit(monkeypatch):
    monkeypatch.setattr("app.agent.nodes.plan.time.time", lambda: 101)
    model = Mock()
    model.invoke.side_effect = [reply(audit()), reply(audit(), audit(page=2), audit(page=2)),
                                reply(audit()), reply(audit())]
    plan = make_plan_investigation_node(model, max_tool_calls=2)
    state = recent()
    state.update(plan(state))
    assert state["diagnosis_plan"]["next_tools"] == [audit(page=2)]
    assert state["diagnosis_plan"]["replans_used"] == 1
    state.update(plan(state))
    assert model.invoke.call_count == 4
    assert state["diagnosis_plan"]["replans_used"] == 2


def test_resample_at_boundary(monkeypatch):
    monkeypatch.setattr("app.agent.nodes.plan.time.time", lambda: 110)
    model = Mock()
    model.invoke.return_value = reply(audit())
    assert make_plan_investigation_node(model)(recent())["diagnosis_plan"]["next_tools"] == [audit()]


def test_invalid_actions_get_safe_feedback():
    model = Mock()
    model.invoke.side_effect = [
        reply({"name": "propose_repair", "args": {"secret": "private"}}),
        reply(audit(page=0)), reply(audit(page=2)),
    ]
    plan = make_plan_investigation_node(model)(recent())["diagnosis_plan"]
    assert plan["next_tools"] == [audit(page=2)]
    assert plan["replans_used"] == 2
    assert "private" not in str(model.invoke.call_args_list)
    assert "invalid_arguments" in model.invoke.call_args.args[0][1].content
