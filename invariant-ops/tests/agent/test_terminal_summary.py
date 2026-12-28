import json
import time
from unittest.mock import AsyncMock

import pytest
from langchain_core.messages import AIMessage

from app.agent.nodes.inconclusive import make_inconclusive_node
from test_planner_memory import snapshot, state as initial
from app.services.incident_store import SQLiteIncidentStore

pytestmark = pytest.mark.asyncio


@pytest.mark.parametrize("source, elapsed, expected", [
    ("MANUAL", 2, 20), ("ALERT_WEBHOOK", 2, 10), ("unknown", 2, 10), (None, 2, 10),
    ("MANUAL", 53, 7), ("ALERT_WEBHOOK", 55, 5),
])
async def test_summary_deadline(monkeypatch, source, elapsed, expected):
    from app.agent.nodes import inconclusive
    from types import SimpleNamespace

    data = state(snapshot(103))
    if source is not None:
        data["trigger_source"] = source
    start = data["diagnosis_plan"]["started_at"]
    monkeypatch.setattr(inconclusive, "time", SimpleNamespace(time=lambda: start+elapsed))
    waits = []

    async def capture(call, timeout):
        waits.append(timeout)
        return await call

    monkeypatch.setattr(inconclusive, "asyncio", SimpleNamespace(wait_for=capture))
    model = AsyncMock()
    payload = dict(candidate(), description="甲"*260)
    model.ainvoke.return_value = AIMessage(content=json.dumps({"hypotheses": [payload]}))
    result = await make_inconclusive_node(model)(data)
    assert waits == [expected]
    assert result["hypotheses"][0]["description"] == payload["description"]
    model.ainvoke.assert_awaited_once()


def state(*items):
    return dict(initial(*items), diagnosis_plan={"started_at": time.time()})


def candidate(ref="E001"):
    return dict(category="OTHER", description="旧库存可能被重新写入",
                supporting_evidence_ids=[ref], missing_evidence=["核查库存写入时间"])


async def test_one_summary_preserves_existing_and_filters():
    data = state(snapshot(103))
    data["diagnosis_plan"] = {"started_at": time.time(), "pending_labels": ["消费延迟"]}
    model = AsyncMock()
    model.ainvoke.return_value = AIMessage(content=json.dumps({
        "hypotheses": [candidate("E999"), candidate(), candidate()]}))
    out = await make_inconclusive_node(model)(data)
    model.ainvoke.assert_called_once()
    assert out["final_status"] == "INCONCLUSIVE"
    first, second = out["hypotheses"]
    assert first["description"] == "消费延迟"
    assert second["verification_status"] == "UNVERIFIED" and not second["root_cause_code"]
    assert second["missing_evidence"] == ["核查库存写入时间"]
    assert "next_tools" not in out


@pytest.mark.parametrize("payload", [
    "invalid", '{"hypotheses":[]}', '{"hypotheses": [], "next_tools": [{}]}',
    json.dumps({"hypotheses": [dict(candidate(), verification_status="SUPPORTED")]}),
])
async def test_abstain(payload):
    model = AsyncMock()
    model.ainvoke.return_value = AIMessage(content=payload)
    out = await make_inconclusive_node(model)(state(snapshot(103)))
    assert not out["hypotheses"] and out["final_status"] == "INCONCLUSIVE"


async def test_skip_and_timeout():
    model = AsyncMock()
    node = make_inconclusive_node(model)
    await node(state())
    await node(dict(state(snapshot(1)), diagnosis_plan={"started_at": time.time(), "pending_labels": ["人工修改","消费延迟","初始化错误"]}))
    await node(dict(state(snapshot(1)), diagnosis_result={"overall_status":"PASS"}))
    model.ainvoke.assert_not_called()
    model.ainvoke.side_effect = TimeoutError
    out = await node(dict(state(snapshot(1)), budget_exhausted=True))
    model.ainvoke.assert_called_once()
    assert out["final_status"] == "INCONCLUSIVE" and "预算" in out["error_message"]


async def test_restart_and_deadline(tmp_path):
    model = AsyncMock()
    model.ainvoke.return_value = AIMessage(content='{"hypotheses":[]}')
    data = state(snapshot(101))
    for _ in range(2):
        store = SQLiteIncidentStore(str(tmp_path / "test.db"))
        try:
            await make_inconclusive_node(model, store=store)(data)
            assert store.get_investigation_run("D1")["status"] == "RUNNING"
        finally:
            store.close()
    data["diagnosis_plan"]["started_at"] -= 61
    await make_inconclusive_node(model)(data)
    await make_inconclusive_node(model)(initial(snapshot(101)))
    model.ainvoke.assert_awaited_once()


@pytest.mark.parametrize("url, structured", [
    ("https://api.siliconflow.cn/v1", True), ("https://example.org/v1", False),
])
async def test_summary_wire_format(url, structured):
    import httpx
    from langchain_openai import ChatOpenAI

    sent = []

    def respond(request):
        sent.append(json.loads(request.content))
        content = json.dumps({"hypotheses": [candidate("E099"), candidate()]})
        return httpx.Response(200, json={
            "id": "test", "object": "chat.completion", "created": 1, "model": "test",
            "choices": [{"index": 0, "finish_reason": "stop",
                         "message": {"role": "assistant", "content": content}}],
        })

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
        model = ChatOpenAI(model="deepseek-ai/DeepSeek-V4.1-Flash", api_key="test",
                           base_url=url, http_async_client=client)
        data = state(snapshot(101))
        data["hypotheses"] = [{"description": "existing"}]
        result = await make_inconclusive_node(model)(data)
    assert len(sent) == 1
    assert ("response_format" in sent[0]) == structured
    if structured:
        fmt = sent[0]["response_format"]
        assert fmt["type"] == "json_schema" and fmt["json_schema"]["strict"]
        array = fmt["json_schema"]["schema"]["properties"]["hypotheses"]
        assert array["maxItems"] == 2
        item = array["items"]
        assert not item["additionalProperties"]
        assert set(item["required"]) == set(item["properties"])
        for key in ("supporting_evidence_ids", "opposing_evidence_ids"):
            assert item["properties"][key]["items"]["enum"] == ["E001"]
    assert result["final_status"] == "INCONCLUSIVE"
    assert len(result["hypotheses"]) == 2
    assert result["hypotheses"][-1]["supporting_evidence_ids"] == ["E001"]
