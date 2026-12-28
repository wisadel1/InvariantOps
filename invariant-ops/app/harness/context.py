import re

from app.harness.policy import HarnessPolicy
from app.schemas.harness import (
    HarnessTask,
    ToolExecutionTrace,
)

SAFE_TRACE_ID_PATTERN = re.compile(r"^[A-Za-z0-9_-]{1,64}$")


class HarnessContextError(Exception):
    """Harness 上下文执行异常"""


class ToolNotAllowedError(HarnessContextError):
    """工具不允许"""


class ToolCallBudgetExceededError(HarnessContextError):
    """工具调用次数过多"""


class InvalidTraceIdError(HarnessContextError):
    """TraceId 格式非法（需匹配 ^[A-Za-z0-9_-]{1,64}$）"""


def validate_trace_id(trace_id: str | None) -> str | None:
    if trace_id is None:
        return None
    if not isinstance(trace_id, str) or not SAFE_TRACE_ID_PATTERN.fullmatch(trace_id):
        raise InvalidTraceIdError("trace_id 格式非法，需匹配 ^[A-Za-z0-9_-]{1,64}$")
    return trace_id


class HarnessContext:
    def __init__(
        self,
        task: HarnessTask,
        policy: HarnessPolicy,
        trace_id: str | None = None,
    ):
        resolved_trace_id = trace_id if trace_id is not None else task.trace_id
        validate_trace_id(resolved_trace_id)
        if resolved_trace_id is not None and task.trace_id is None:
            task.trace_id = resolved_trace_id
        self.task = task
        self.policy = policy
        self._trace_id = resolved_trace_id

    @property
    def task_id(self):
        """获取当前任务 ID"""
        return self.task.task_id

    @property
    def trace_id(self) -> str | None:
        """获取当前任务 Trace ID"""
        return self._trace_id

    @property
    def tool_call_count(self) -> int:
        """获取当前工具调用次数"""
        return self.task.tool_call_count

    def authorize_tool_call(self, tool_name: str) -> None:
        """
        检查工具是否允许调用，并消耗调用预算，
        全部通过检查才增加调用次数
        """

        if tool_name not in self.policy.allowed_tools:
            raise ToolNotAllowedError(f"不允许调用工具：{tool_name}")
        if self.task.tool_call_count >= self.policy.max_tool_calls:
            raise ToolCallBudgetExceededError("工具调用次数已达上限")

        self.task.tool_call_count += 1

    def add_trace(self, trace: ToolExecutionTrace) -> None:
        """添加一次工具调用执行轨迹"""
        self.task.traces.append(trace)
