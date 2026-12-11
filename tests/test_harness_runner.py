
import asyncio
import threading
from uuid import uuid4

import pytest

from app.harness.exceptions import ToolExecutionError
from app.harness.policy import HarnessPolicy
from app.harness.registry import ToolRegistry, ToolNotFoundError
from app.harness.runner import HarnessRunner
from app.schemas.harness import (
    HarnessTask,
    HarnessTaskStatus,
    ToolExecutionStatus,
)


def make_task():
    return HarnessTask(task_id=uuid4())


def run_async(coro):
    return asyncio.run(coro)


# 1. 同步工具在线程中执行
def test_sync_tool_runs_in_thread():
    async def scenario():
        registry = ToolRegistry()

        main_thread_id = threading.get_ident()

        def sync_tool():
            return threading.get_ident()

        registry.register("sync_tool", sync_tool)

        runner = HarnessRunner(registry)
        task = make_task()
        context = __import__(
            "app.harness.context",
            fromlist=["HarnessContext"],
        ).HarnessContext(
            task,
            HarnessPolicy(allowed_tools={"sync_tool"}),
        )

        result = await runner.execute_tool(
            context,
            "sync_tool",
            {},
        )

        assert result != main_thread_id
        assert len(task.traces) == 1
        assert task.traces[0].status == ToolExecutionStatus.SUCCESS

    run_async(scenario())


# 2. 异步工具正常执行
def test_async_tool_execution():
    async def scenario():
        registry = ToolRegistry()

        async def async_tool(value):
            await asyncio.sleep(0.01)
            return value * 2

        registry.register("async_tool", async_tool)

        runner = HarnessRunner(registry)
        task = make_task()

        from app.harness.context import HarnessContext

        context = HarnessContext(
            task,
            HarnessPolicy(allowed_tools={"async_tool"}),
        )

        result = await runner.execute_tool(
            context,
            "async_tool",
            {"value": 10},
        )

        assert result == 20
        assert task.traces[0].status == ToolExecutionStatus.SUCCESS

    run_async(scenario())


# 3. 工具未注册
def test_unregistered_tool_rejected():
    async def scenario():
        registry = ToolRegistry()
        runner = HarnessRunner(registry)
        task = make_task()

        from app.harness.context import HarnessContext

        context = HarnessContext(
            task,
            HarnessPolicy(allowed_tools={"unknown_tool"}),
        )

        with pytest.raises(ToolNotFoundError):
            await runner.execute_tool(
                context,
                "unknown_tool",
                {},
            )

        assert len(task.traces) == 1
        assert task.traces[0].status == ToolExecutionStatus.REJECTED
        assert task.tool_call_count == 0

    run_async(scenario())


# 4. 工具未授权
def test_tool_not_allowed():
    async def scenario():
        registry = ToolRegistry()
        registry.register("query_stock", lambda: 100)

        runner = HarnessRunner(registry)
        task = make_task()

        from app.harness.context import HarnessContext

        context = HarnessContext(
            task,
            HarnessPolicy(allowed_tools=set()),
        )

        with pytest.raises(Exception):
            await runner.execute_tool(
                context,
                "query_stock",
                {},
            )

        assert task.traces[0].status == ToolExecutionStatus.REJECTED
        assert task.tool_call_count == 0

    run_async(scenario())


# 5. 工具调用预算耗尽
def test_tool_call_budget_exceeded():
    async def scenario():
        registry = ToolRegistry()
        registry.register("query_stock", lambda: 100)

        runner = HarnessRunner(registry)
        task = make_task()

        from app.harness.context import HarnessContext

        context = HarnessContext(
            task,
            HarnessPolicy(
                allowed_tools={"query_stock"},
                max_tool_calls=1,
            ),
        )

        first = await runner.execute_tool(
            context,
            "query_stock",
            {},
        )
        assert first == 100

        with pytest.raises(Exception):
            await runner.execute_tool(
                context,
                "query_stock",
                {},
            )

        assert task.tool_call_count == 1
        assert len(task.traces) == 2
        assert task.traces[0].status == ToolExecutionStatus.SUCCESS
        assert task.traces[1].status == ToolExecutionStatus.REJECTED

    run_async(scenario())


# 6. 工具执行异常
def test_tool_execution_failure():
    async def scenario():
        registry = ToolRegistry()

        def failing_tool():
            raise RuntimeError("database connection failed")

        registry.register("failing_tool", failing_tool)

        runner = HarnessRunner(registry)
        task = make_task()

        from app.harness.context import HarnessContext

        context = HarnessContext(
            task,
            HarnessPolicy(allowed_tools={"failing_tool"}),
        )

        with pytest.raises(ToolExecutionError):
            await runner.execute_tool(
                context,
                "failing_tool",
                {},
            )

        assert task.traces[0].status == ToolExecutionStatus.FAILED
        assert task.tool_call_count == 1

    run_async(scenario())


# 7. 整个任务正常完成
def test_run_task_completed():
    async def scenario():
        registry = ToolRegistry()
        registry.register("query_stock", lambda: 100)

        runner = HarnessRunner(registry)
        task = make_task()
        policy = HarnessPolicy(allowed_tools={"query_stock"})

        async def operation(context):
            return await runner.execute_tool(
                context,
                "query_stock",
                {},
            )

        result = await runner.run_task(
            task,
            policy,
            operation,
        )

        assert result.status == HarnessTaskStatus.COMPLETED
        assert result.result == 100
        assert result.started_at is not None
        assert result.finished_at is not None
        assert len(result.traces) == 1

    run_async(scenario())


# 8. 整个任务超时
def test_run_task_timeout():
    async def scenario():
        registry = ToolRegistry()

        async def slow_tool():
            await asyncio.sleep(1)

        registry.register("slow_tool", slow_tool)

        runner = HarnessRunner(registry)
        task = make_task()
        policy = HarnessPolicy(
            allowed_tools={"slow_tool"},
            timeout_seconds=0.05,
        )

        async def operation(context):
            return await runner.execute_tool(
                context,
                "slow_tool",
                {},
            )

        result = await runner.run_task(
            task,
            policy,
            operation,
        )

        assert result.status == HarnessTaskStatus.TIMEOUT
        assert result.finished_at is not None
        assert result.traces[0].status == ToolExecutionStatus.CANCELLED

    run_async(scenario())


# 9. 主动取消任务
def test_run_task_cancelled():
    async def scenario():
        registry = ToolRegistry()

        started = asyncio.Event()
        never_finish = asyncio.Event()

        async def waiting_tool():
            started.set()
            await never_finish.wait()

        registry.register("waiting_tool", waiting_tool)

        runner = HarnessRunner(registry)
        task = make_task()
        policy = HarnessPolicy(
            allowed_tools={"waiting_tool"},
            timeout_seconds=10,
        )

        async def operation(context):
            return await runner.execute_tool(
                context,
                "waiting_tool",
                {},
            )

        running_task = asyncio.create_task(
            runner.run_task(task, policy, operation)
        )

        await started.wait()
        running_task.cancel()

        result = await running_task

        assert result.status == HarnessTaskStatus.CANCELLED
        assert result.finished_at is not None
        assert result.traces[0].status == ToolExecutionStatus.CANCELLED

    run_async(scenario())


# 10. 已完成任务不能重复启动
def test_completed_task_cannot_run_again():
    async def scenario():
        registry = ToolRegistry()
        runner = HarnessRunner(registry)
        task = make_task()
        policy = HarnessPolicy()

        async def operation(context):
            return "done"

        await runner.run_task(task, policy, operation)

        with pytest.raises(ValueError):
            await runner.run_task(task, policy, operation)

    run_async(scenario())
