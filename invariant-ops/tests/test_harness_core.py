
from datetime import datetime, timezone
from uuid import uuid4

import pytest
from pydantic import BaseModel, ConfigDict, ValidationError

from app.harness.context import (
    HarnessContext,
    ToolCallBudgetExceededError,
    ToolNotAllowedError,
)
from app.harness.policy import HarnessPolicy
from app.harness.registry import (
    ToolAlreadyRegisteredError,
    ToolNotFoundError,
    ToolRegistry,
)
from app.schemas.harness import (
    HarnessTask,
    HarnessTaskStatus,
    ToolExecutionStatus,
    ToolExecutionTrace,
)


# -------------------------
# HarnessTask 测试
# -------------------------

def test_harness_task_creation():
    task = HarnessTask(task_id=uuid4())

    assert task.status == HarnessTaskStatus.PENDING
    assert task.tool_call_count == 0
    assert task.result is None
    assert task.traces == []
    assert task.created_at.tzinfo is not None


def test_harness_task_with_trace():
    task = HarnessTask(task_id=uuid4())

    trace = ToolExecutionTrace(
        tool_name="diagnose_stock",
        args_summary="template_no=T202601",
        started_at=datetime.now(timezone.utc),
        status=ToolExecutionStatus.SUCCESS,
    )

    task.traces.append(trace)

    assert len(task.traces) == 1
    assert task.traces[0].tool_name == "diagnose_stock"


# -------------------------
# HarnessPolicy 测试
# -------------------------

def test_policy_creation():
    policy = HarnessPolicy(
        allowed_tools={"diagnose_stock", "get_coupon_template"},
        max_tool_calls=5,
        timeout_seconds=30,
    )

    assert "diagnose_stock" in policy.allowed_tools
    assert policy.max_tool_calls == 5
    assert policy.timeout_seconds == 30


def test_policy_rejects_invalid_max_tool_calls():
    with pytest.raises(ValidationError):
        HarnessPolicy(max_tool_calls=0)


def test_policy_rejects_invalid_timeout():
    with pytest.raises(ValidationError):
        HarnessPolicy(timeout_seconds=0)


def test_policy_rejects_empty_tool_name():
    with pytest.raises(ValidationError):
        HarnessPolicy(allowed_tools={" "})


# -------------------------
# HarnessContext 测试
# -------------------------

def test_context_authorize_allowed_tool():
    task = HarnessTask(task_id=uuid4())
    policy = HarnessPolicy(
        allowed_tools={"diagnose_stock"},
        max_tool_calls=3,
    )

    context = HarnessContext(task, policy)

    context.authorize_tool_call("diagnose_stock")

    assert context.tool_call_count == 1
    assert task.tool_call_count == 1


def test_context_rejects_disallowed_tool():
    task = HarnessTask(task_id=uuid4())
    policy = HarnessPolicy(
        allowed_tools={"diagnose_stock"},
        max_tool_calls=3,
    )

    context = HarnessContext(task, policy)

    with pytest.raises(ToolNotAllowedError):
        context.authorize_tool_call("execute_sql")

    assert context.tool_call_count == 0


def test_context_rejects_call_after_budget_exhausted():
    task = HarnessTask(task_id=uuid4())
    policy = HarnessPolicy(
        allowed_tools={"diagnose_stock"},
        max_tool_calls=2,
    )

    context = HarnessContext(task, policy)

    context.authorize_tool_call("diagnose_stock")
    context.authorize_tool_call("diagnose_stock")

    with pytest.raises(ToolCallBudgetExceededError):
        context.authorize_tool_call("diagnose_stock")

    assert context.tool_call_count == 2


def test_context_add_trace():
    task = HarnessTask(task_id=uuid4())
    policy = HarnessPolicy(allowed_tools={"diagnose_stock"})

    context = HarnessContext(task, policy)

    trace = ToolExecutionTrace(
        tool_name="diagnose_stock",
        started_at=datetime.now(timezone.utc),
        status=ToolExecutionStatus.SUCCESS,
    )

    context.add_trace(trace)

    assert len(task.traces) == 1
    assert task.traces[0] == trace


# -------------------------
# ToolRegistry 测试
# -------------------------


class EmptyArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")


class TemplateNoArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")
    template_no: str


def test_registry_register_and_get():
    registry = ToolRegistry()

    def diagnose_stock(template_no: str):
        return template_no

    registry.register(
        name="diagnose_stock",
        handler=diagnose_stock,
        args_model=TemplateNoArgs,
        description="库存一致性诊断",
    )

    tool = registry.get("diagnose_stock")

    assert tool.name == "diagnose_stock"
    assert tool.description == "库存一致性诊断"
    assert tool.args_model is TemplateNoArgs
    assert tool.handler("T202601") == "T202601"


def test_registry_rejects_duplicate_tool():
    registry = ToolRegistry()

    def handler():
        pass

    registry.register("diagnose_stock", handler, EmptyArgs)

    with pytest.raises(ToolAlreadyRegisteredError):
        registry.register("diagnose_stock", handler, EmptyArgs)


def test_registry_rejects_invalid_tool_name():
    registry = ToolRegistry()

    def handler():
        pass

    with pytest.raises(ValueError):
        registry.register("diagnose-stock", handler, EmptyArgs)


def test_registry_rejects_non_callable_handler():
    registry = ToolRegistry()

    with pytest.raises(ValueError):
        registry.register("diagnose_stock", "not a function", EmptyArgs)


@pytest.mark.parametrize("invalid_model", [None, int, BaseModel, "EmptyArgs"])
def test_registry_rejects_invalid_args_model(invalid_model):
    registry = ToolRegistry()

    def handler():
        pass

    with pytest.raises(TypeError):
        registry.register("diagnose_stock", handler, invalid_model)


def test_registry_get_unknown_tool():
    registry = ToolRegistry()

    with pytest.raises(ToolNotFoundError):
        registry.get("unknown_tool")


def test_registry_contains_and_list():
    registry = ToolRegistry()

    def handler():
        pass

    registry.register("diagnose_stock", handler, EmptyArgs)
    registry.register("get_coupon_template", handler, EmptyArgs)

    assert registry.contains("diagnose_stock")
    assert not registry.contains("unknown_tool")

    assert registry.list_names() == {
        "diagnose_stock",
        "get_coupon_template",
    }

    assert len(registry.list_tools()) == 2
