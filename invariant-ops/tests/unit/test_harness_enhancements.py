import asyncio
from uuid import uuid4

import pytest
from pydantic import BaseModel

from app.harness.context import HarnessContext, InvalidTraceIdError
from app.harness.exceptions import ToolTimeoutError
from app.harness.policy import HarnessPolicy
from app.harness.registry import ToolRegistry
from app.harness.runner import HarnessRunner
from app.schemas.harness import HarnessTask, ToolExecutionStatus


class EchoArgs(BaseModel):
    value: str = ""


class SlowArgs(BaseModel):
    delay: float


@pytest.mark.asyncio
async def test_harness_injects_trace_id_without_cross_task_leakage():
    registry = ToolRegistry()

    async def trace_echo(value: str = "", trace_id: str | None = None):
        await asyncio.sleep(0.02)
        return {"value": value, "seen_trace_id": trace_id}

    registry.register(
        "trace_echo",
        trace_echo,
        EchoArgs,
        risk_level="READ_ONLY",
        timeout_seconds=5.0,
    )
    runner = HarnessRunner(registry)
    policy = HarnessPolicy(allowed_tools={"trace_echo"}, max_tool_calls=5)

    task_a = HarnessTask(task_id=uuid4(), trace_id="diag-task-a")
    task_b = HarnessTask(task_id=uuid4(), trace_id="diag-task-b")
    ctx_a = HarnessContext(task_a, policy)
    ctx_b = HarnessContext(task_b, policy)

    res_a, res_b = await asyncio.gather(
        runner.execute_tool(ctx_a, "trace_echo", {"value": "A"}),
        runner.execute_tool(ctx_b, "trace_echo", {"value": "B"}),
    )

    assert res_a == {"value": "A", "seen_trace_id": "diag-task-a"}
    assert res_b == {"value": "B", "seen_trace_id": "diag-task-b"}
    assert task_a.traces[0].trace_id == "diag-task-a"
    assert task_a.traces[0].task_id == task_a.task_id
    assert task_a.traces[0].risk_level == "READ_ONLY"
    assert task_b.traces[0].trace_id == "diag-task-b"


@pytest.mark.asyncio
async def test_harness_enforces_single_tool_timeout_and_records_timeout_trace():
    registry = ToolRegistry()

    async def slow_tool(delay: float):
        await asyncio.sleep(delay)
        return {"ok": True}

    registry.register(
        "slow_tool",
        slow_tool,
        SlowArgs,
        risk_level="READ_ONLY",
        timeout_seconds=0.05,
    )
    runner = HarnessRunner(registry)
    task = HarnessTask(task_id=uuid4(), trace_id="diag-timeout")
    ctx = HarnessContext(task, HarnessPolicy(allowed_tools={"slow_tool"}, max_tool_calls=5))

    with pytest.raises(ToolTimeoutError):
        await runner.execute_tool(ctx, "slow_tool", {"delay": 0.5})

    assert len(task.traces) == 1
    assert task.traces[0].status == ToolExecutionStatus.TIMEOUT
    assert task.traces[0].risk_level == "READ_ONLY"
    assert task.traces[0].trace_id == "diag-timeout"


@pytest.mark.asyncio
async def test_harness_truncates_oversized_response_and_redacts_secrets():
    registry = ToolRegistry()

    async def leaky_big_tool(value: str = ""):
        return {
            "api_key": "secret-val-1",
            "nested": {
                "authorization": "Bearer eyJ.secret.jwt",
                "password": "db-password-2",
                "note": "redis://admin:uriPass@10.0.0.1:6379",
            },
            "blob": "X" * 2048,
        }

    registry.register(
        "leaky_big_tool",
        leaky_big_tool,
        EchoArgs,
        risk_level="READ_ONLY",
        max_response_bytes=300,
    )
    runner = HarnessRunner(registry)
    task = HarnessTask(task_id=uuid4(), trace_id="diag-redact")
    ctx = HarnessContext(task, HarnessPolicy(allowed_tools={"leaky_big_tool"}, max_tool_calls=5))

    res = await runner.execute_tool(ctx, "leaky_big_tool", {"value": "ok"})

    assert res["truncated"] is True
    assert task.traces[0].truncated is True
    rendered = str(res)
    for leak in ("secret-val-1", "eyJ.secret.jwt", "db-password-2", "uriPass"):
        assert leak not in rendered


def test_harness_validates_trace_id_format():
    policy = HarnessPolicy(allowed_tools=set(), max_tool_calls=1)
    for bad in ("../etc", "bad space", "line\nbreak", "a" * 65, "bad/slash"):
        with pytest.raises(InvalidTraceIdError):
            HarnessContext(HarnessTask(task_id=uuid4()), policy, trace_id=bad)

    ctx = HarnessContext(HarnessTask(task_id=uuid4()), policy, trace_id="diag_01-AB")
    assert ctx.trace_id == "diag_01-AB"
