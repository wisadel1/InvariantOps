import ast
from pathlib import Path
from uuid import uuid4

import httpx
import pytest

from app.clients.campus_coupon import CampusCouponClient
from app.harness.context import (
    HarnessContext,
    InvalidTraceIdError,
    ToolCallBudgetExceededError,
    ToolNotAllowedError,
)
from app.harness.exceptions import ToolExecutionError
from app.harness.policy import HarnessPolicy
from app.harness.registry import ToolNotFoundError, ToolRegistry
from app.harness.runner import HarnessRunner
from app.invariants.registry import create_default_invariant_registry
from app.schemas.harness import HarnessTask, ToolExecutionStatus
from app.tools.http_register import (
    READ_ONLY_TOOL_NAMES,
    register_http_diagnosis_tools,
)


def _setup():
    client = CampusCouponClient(
        "http://java.test:8080",
        "agent-key",
        transport=httpx.MockTransport(lambda req: httpx.Response(200, json={})),
    )
    registry = ToolRegistry()
    register_http_diagnosis_tools(registry, client, create_default_invariant_registry())
    return registry, client


@pytest.mark.asyncio
async def test_unregistered_tool_and_whitelist_and_budget_enforcement():
    registry, client = _setup()
    try:
        runner = HarnessRunner(registry)
        task = HarnessTask(task_id=uuid4(), trace_id="sec-01")
        ctx = HarnessContext(
            task,
            HarnessPolicy(allowed_tools=READ_ONLY_TOOL_NAMES, max_tool_calls=1),
        )

        # Unregistered business write tool rejected
        with pytest.raises(ToolNotFoundError):
            await runner.execute_tool(ctx, "repair_redis_stock", {"template_no": "T1"})

        # CONTROL_PLANE_WRITE tool rejected under read-only policy
        with pytest.raises(ToolNotAllowedError):
            await runner.execute_tool(ctx, "propose_repair", {"template_no": "T1"})

        # First allowed call consumes budget
        await runner.execute_tool(ctx, "list_invariants", {})
        assert ctx.tool_call_count == 1

        # Second call rejected by budget exhaustion
        with pytest.raises(ToolCallBudgetExceededError):
            await runner.execute_tool(ctx, "list_invariants", {})

        assert [t.status for t in task.traces] == [
            ToolExecutionStatus.REJECTED,
            ToolExecutionStatus.REJECTED,
            ToolExecutionStatus.SUCCESS,
            ToolExecutionStatus.REJECTED,
        ]
    finally:
        await client.close()


@pytest.mark.asyncio
async def test_sensitive_argument_values_never_enter_trace():
    registry, client = _setup()
    try:
        runner = HarnessRunner(registry)
        task = HarnessTask(task_id=uuid4(), trace_id="sec-02")
        ctx = HarnessContext(task, HarnessPolicy(allowed_tools={"search_logs"}, max_tool_calls=3))

        secret_value = "TOP_SECRET_KEYWORD_9988"
        with pytest.raises(ToolExecutionError):
            await runner.execute_tool(ctx, "search_logs", {"keyword": secret_value})

        assert secret_value not in task.traces[0].model_dump_json()
        assert "keyword" in task.traces[0].args_summary
    finally:
        await client.close()


def test_invalid_trace_id_rejected():
    for bad in ("../escape", "bad;id", "has space", "x" * 65, "a\nb"):
        with pytest.raises(InvalidTraceIdError):
            HarnessContext(
                HarnessTask(task_id=uuid4()),
                HarnessPolicy(allowed_tools=set(), max_tool_calls=1),
                trace_id=bad,
            )


def test_static_scan_zero_direct_db_or_redis_imports():
    app_root = Path(__file__).resolve().parents[2] / "app"
    targets = [
        app_root / "main.py",
        *sorted((app_root / "agent").rglob("*.py")),
        *sorted((app_root / "tools").rglob("*.py")),
    ]
    forbidden_modules = {"aiomysql", "redis", "pymysql"}
    forbidden_prefixes = ("app.adapters.mysql", "app.adapters.redis")

    violations: list[str] = []
    for path in targets:
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    top = alias.name.split(".")[0]
                    if top in forbidden_modules or alias.name.startswith(forbidden_prefixes):
                        violations.append(f"{path.name}: import {alias.name}")
            elif isinstance(node, ast.ImportFrom) and node.module:
                top = node.module.split(".")[0]
                if top in forbidden_modules or node.module.startswith(forbidden_prefixes):
                    violations.append(f"{path.name}: from {node.module} import ...")

    assert violations == [], f"Forbidden direct DB/Redis imports detected: {violations}"
