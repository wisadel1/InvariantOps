import json

import httpx
from langchain_openai import ChatOpenAI

from app.agent.nodes.plan import make_plan_investigation_node
from app.tools.http_register import READ_ONLY_TOOL_NAMES
from test_planner_memory import snapshot, state


def run(data, tools, budget=2, url="https://api.siliconflow.cn/v1", fail=False):
    sent = []

    def respond(request):
        sent.append(json.loads(request.content))
        if fail:
            return httpx.Response(400, json={"error": {"message": "unsupported"}})
        content = json.dumps({"next_tools": tools, "hypothesis": None})
        return httpx.Response(200, json={
            "id": "test", "object": "chat.completion", "created": 1, "model": "test",
            "choices": [{"index": 0, "finish_reason": "stop",
                         "message": {"role": "assistant", "content": content}}],
        })

    with httpx.Client(transport=httpx.MockTransport(respond)) as client:
        model = ChatOpenAI(model="deepseek-ai/DeepSeek-V4.1-Flash", api_key="test",
                           base_url=url, http_client=client)
        result = make_plan_investigation_node(model, max_tool_calls=budget)(data)
    return sent, result["diagnosis_plan"]


def test_plan_wire_and_local_guard():
    good = dict(name="audit_orders", args=dict(template_no="T202601"))
    sent, plan = run(state(snapshot(101)), [
        dict(name="propose_repair", args={}), dict(good, args=dict(template_no="other")), good, good])
    assert plan["next_tools"] == [good]
    fmt = sent[0]["response_format"]
    assert fmt["type"] == "json_schema" and fmt["json_schema"]["strict"]
    fields = fmt["json_schema"]["schema"]["properties"]
    assert fields["next_tools"]["maxItems"] == 2
    variants = fields["next_tools"]["items"]["anyOf"]
    assert {v["properties"]["name"]["enum"][0] for v in variants} == READ_ONLY_TOOL_NAMES
    for v in variants:
        args = v["properties"]["args"]
        assert set(args["required"]) == set(args["properties"])
        if "template_no" in args["properties"]:
            assert args["properties"]["template_no"]["enum"] == ["T202601"]
    assert fields["hypothesis"]["anyOf"][-1]["properties"]["supporting_evidence_ids"]["items"]["enum"] == ["E001"]


def test_empty_refs_budget_and_fallback():
    sent, _ = run(state(), [])
    fields = sent[0]["response_format"]["json_schema"]["schema"]["properties"]
    assert len(fields["hypothesis"]["anyOf"]) == 2
    assert not run(state(), [], budget=0)[0]
    assert "response_format" not in run(state(), [], url="https://example.org/v1")[0][0]
    sent, plan = run(state(), [], fail=True)
    assert len(sent) == 1 and plan["reason"] == "deterministic_initial_verify"
