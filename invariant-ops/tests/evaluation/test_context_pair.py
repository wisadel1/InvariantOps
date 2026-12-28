import json
from unittest.mock import AsyncMock

import pytest
from langchain_core.messages import AIMessage

from app.evaluation.context_pair import run_pairs


@pytest.mark.asyncio
async def test_siliconflow_pair(tmp_path):
    import httpx
    from app.evaluation.siliconflow_pair import SiliconFlow

    def reply(request):
        assert request.url == "https://api.siliconflow.cn/v1/chat/completions"
        assert request.headers["authorization"] == "Bearer test-only"
        body = json.loads(request.content)
        assert body["model"] == "deepseek-ai/DeepSeek-V4.1-Flash"
        assert [m["role"] for m in body["messages"]] == ["system", "user"]
        return httpx.Response(200, json={
            "choices": [{"message": {"content": '{"hypotheses":[]}', "reasoning_content": "private"}}],
            "usage": {"prompt_tokens": 42, "completion_tokens": 10, "total_tokens": 52},
        })

    async with httpx.AsyncClient(transport=httpx.MockTransport(reply)) as client:
        rows = await run_pairs(SiliconFlow(client, "test-only"), tmp_path)
    assert len(rows) == 8
    assert all(r["tokens"] == 52 and r["input_tokens"] == 42 and r["output_tokens"] == 10 for r in rows)
    assert "private" not in (tmp_path / "blind.json").read_text()


@pytest.mark.asyncio
async def test_inputs_differ_only_in_claim_context(tmp_path):
    model = AsyncMock()
    model.ainvoke.return_value = AIMessage(content='{"hypotheses":[]}')
    rows = await run_pairs(model, tmp_path)
    assert "".join(r["group"] for r in rows) == "ABBAABBA"
    assert len({r["observations_sha256"] for r in rows}) == 1
    assert model.ainvoke.await_count == 8
    baseline = None
    for call, row in zip(model.ainvoke.await_args_list, rows):
        system, user = call.args[0]
        payload = json.loads(user.content)
        context = payload.pop("claim_flow", None)
        if row["group"] == "B":
            assert len(context["facts"]) == 9
            assert all(set(f) == {"event", "delta_db_remaining", "delta_redis_remaining", "available_log_type"} for f in context["facts"])
        else:
            assert context is None
        assert len(payload["observations"]) == 4
        assert payload["observations"][-1]["facts"]["redis_minus_db_remaining"] == 5
        baseline = baseline or (system.content, payload)
        assert baseline == (system.content, payload)
        assert row["status"] == "abstained" and row["tokens"] is None


@pytest.mark.asyncio
async def test_failure_and_rejection_are_not_abstentions(tmp_path):
    model = AsyncMock()
    model.ainvoke.side_effect = [TimeoutError(), AIMessage(content='{"hypotheses":[{}]}')] * 4
    rows = await run_pairs(model, tmp_path)
    assert [r["status"] for r in rows] == ["TimeoutError", "rejected"] * 4
