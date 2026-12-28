import asyncio
import inspect
import json
import logging
import re
import time
from collections.abc import Awaitable, Callable
from datetime import datetime, timezone
from typing import Any

from pydantic import ValidationError

from app.harness.context import (
    HarnessContext,
    InvalidTraceIdError,
    ToolCallBudgetExceededError,
    ToolNotAllowedError,
    validate_trace_id,
)
from app.harness.exceptions import (
    ToolArgumentsError,
    ToolExecutionError,
    ToolTimeoutError,
)
from app.harness.policy import HarnessPolicy
from app.harness.registry import (
    ToolNotFoundError,
    ToolRegistry,
)
from app.schemas.harness import (
    HarnessTask,
    HarnessTaskStatus,
    ToolExecutionStatus,
    ToolExecutionTrace,
    ToolRiskLevel,
)

logger = logging.getLogger(__name__)

_SENSITIVE_KEY_NAMES = {
    "api_key",
    "api-key",
    "x-agent-api-key",
    "x-admin-api-key",
    "x-api-key",
    "authorization",
    "password",
    "token",
    "secret",
}
_URI_CREDENTIALS = re.compile(r"://[^@/\s]+@")
_BEARER_PATTERN = re.compile(r"(?i)(Bearer\s+)[A-Za-z0-9._~+/=-]+")
_KV_SENSITIVE = re.compile(
    r"(?i)((?:X-Agent-Api-Key|X-Admin-Api-Key|X-Api-Key|api[-_]?key|authorization|password|secret|token)\s*[:=]\s*)([^\s,;\"'&\]})]+)"
)


def redact_sensitive(value: Any) -> Any:
    """Recursively redact sensitive dictionary keys and credential patterns."""
    if isinstance(value, dict):
        redacted: dict[Any, Any] = {}
        for k, v in value.items():
            if isinstance(k, str) and k.strip().lower() in _SENSITIVE_KEY_NAMES:
                redacted[k] = "***"
            else:
                redacted[k] = redact_sensitive(v)
        return redacted
    if isinstance(value, list):
        return [redact_sensitive(item) for item in value]
    if isinstance(value, tuple):
        return tuple(redact_sensitive(item) for item in value)
    if isinstance(value, str):
        return redact_text(value)
    return value


def redact_text(text: str) -> str:
    if not text:
        return text
    masked = _URI_CREDENTIALS.sub("://***@", text)
    masked = _BEARER_PATTERN.sub(r"\1***", masked)
    masked = _KV_SENSITIVE.sub(r"\1***", masked)
    return masked


def truncate_response(result: Any, max_bytes: int) -> tuple[Any, bool]:
    """Serialize-check response size and safely truncate when exceeding max_bytes."""
    try:
        encoded = json.dumps(result, ensure_ascii=False, default=str).encode("utf-8")
    except (TypeError, ValueError):
        encoded = str(result).encode("utf-8")

    if len(encoded) <= max_bytes:
        return result, False

    reserve = 128
    preview_budget = max(32, max_bytes - reserve)
    preview = encoded[:preview_budget].decode("utf-8", errors="ignore")
    return (
        {
            "truncated": True,
            "original_bytes": len(encoded),
            "max_bytes": max_bytes,
            "preview": preview,
        },
        True,
    )


class HarnessRunner:
    def __init__(self, registry: ToolRegistry):
        self.registry = registry

    async def execute_tool(
        self,
        context: HarnessContext,
        tool_name: str,
        arguments: dict[str, Any],
    ) -> Any:
        """执行一次工具调用
        顺序：
        校验 trace_id
        检查工具是否注册
        检查工具权限与调用预算
        校验参数
        受控超时执行（注入 trace_id）并递归脱敏与截断
        记录执行轨迹
        """

        started_at = datetime.now(timezone.utc)
        start_time = time.perf_counter()
        args_summary = self._build_args_summary(arguments)

        try:
            validate_trace_id(context.trace_id)
        except InvalidTraceIdError as exc:
            self._add_trace(
                context=context,
                tool_name=tool_name,
                risk_level=None,
                args_summary=args_summary,
                started_at=started_at,
                start_time=start_time,
                status=ToolExecutionStatus.REJECTED,
                error=exc,
            )
            raise

        try:
            tool = self.registry.get(tool_name)
        except ToolNotFoundError as exc:
            self._add_trace(
                context=context,
                tool_name=tool_name,
                risk_level=None,
                args_summary=args_summary,
                started_at=started_at,
                start_time=start_time,
                status=ToolExecutionStatus.REJECTED,
                error=exc,
            )
            raise

        try:
            context.authorize_tool_call(tool_name)
        except (ToolNotAllowedError, ToolCallBudgetExceededError) as exc:
            self._add_trace(
                context=context,
                tool_name=tool_name,
                risk_level=tool.risk_level,
                args_summary=args_summary,
                started_at=started_at,
                start_time=start_time,
                status=ToolExecutionStatus.REJECTED,
                error=exc,
            )
            raise

        try:
            if not isinstance(arguments, dict):
                raise TypeError("工具参数必须是字典")
            validated_args = tool.args_model.model_validate(arguments)
        except (TypeError, ValidationError) as exc:
            self._add_trace(
                context=context,
                tool_name=tool_name,
                risk_level=tool.risk_level,
                args_summary=args_summary,
                started_at=started_at,
                start_time=start_time,
                status=ToolExecutionStatus.REJECTED,
                error=exc,
            )
            raise ToolArgumentsError(f"工具参数校验失败: {tool_name}") from exc

        handler_kwargs = validated_args.model_dump()
        if self._accepts_trace_id(tool.handler) and context.trace_id is not None:
            handler_kwargs["trace_id"] = context.trace_id

        try:
            async with asyncio.timeout(tool.timeout_seconds):
                raw_result = await self._invoke_handler(
                    tool.handler,
                    handler_kwargs,
                )
        except TimeoutError as exc:
            self._add_trace(
                context=context,
                tool_name=tool_name,
                risk_level=tool.risk_level,
                args_summary=args_summary,
                started_at=started_at,
                start_time=start_time,
                status=ToolExecutionStatus.TIMEOUT,
                error=exc,
            )
            raise ToolTimeoutError(f"工具执行超时: {tool_name}") from exc
        except asyncio.CancelledError:
            self._add_trace(
                context=context,
                tool_name=tool_name,
                risk_level=tool.risk_level,
                args_summary=args_summary,
                started_at=started_at,
                start_time=start_time,
                status=ToolExecutionStatus.CANCELLED,
            )
            raise
        except Exception as exc:
            logger.exception("工具执行失败: %s", tool_name)
            self._add_trace(
                context=context,
                tool_name=tool_name,
                risk_level=tool.risk_level,
                args_summary=args_summary,
                started_at=started_at,
                start_time=start_time,
                status=ToolExecutionStatus.FAILED,
                error=exc,
            )
            raise ToolExecutionError(f"工具执行失败: {tool_name}") from exc

        masked_result = redact_sensitive(raw_result)
        final_result, truncated = truncate_response(
            masked_result, tool.max_response_bytes
        )

        self._add_trace(
            context=context,
            tool_name=tool_name,
            risk_level=tool.risk_level,
            args_summary=args_summary,
            started_at=started_at,
            start_time=start_time,
            status=ToolExecutionStatus.SUCCESS,
            truncated=truncated,
        )

        return final_result

    async def run_task(
        self,
        task: HarnessTask,
        policy: HarnessPolicy,
        operation: Callable[[HarnessContext], Awaitable[Any]],
        trace_id: str | None = None,
    ) -> HarnessTask:
        """执行一个完整的Harness任务"""
        if task.status != HarnessTaskStatus.PENDING:
            raise ValueError("任务状态不是PENDING")
        context = HarnessContext(task, policy, trace_id=trace_id)
        task.status = HarnessTaskStatus.RUNNING
        task.started_at = datetime.now(timezone.utc)

        try:
            async with asyncio.timeout(policy.timeout_seconds):
                task.result = await operation(context)
            task.status = HarnessTaskStatus.COMPLETED
        except TimeoutError:
            task.status = HarnessTaskStatus.TIMEOUT
            task.error_type = "TimeoutError"
            task.error_message = "任务执行超时"
        except asyncio.CancelledError:
            task.status = HarnessTaskStatus.CANCELLED
            task.error_type = "CancelledError"
            task.error_message = "任务已取消"
        except Exception as exc:
            logger.exception("Harness 任务执行失败")
            task.status = HarnessTaskStatus.FAILED
            task.error_type = type(exc).__name__
            task.error_message = "任务执行失败"
        finally:
            task.finished_at = datetime.now(timezone.utc)

        return task

    async def _invoke_handler(
        self,
        handler: Callable[..., Any],
        arguments: dict[str, Any],
    ) -> Any:
        """兼容同步、异步工具处理函数"""
        is_async = inspect.iscoroutinefunction(handler) or inspect.iscoroutinefunction(
            getattr(handler, "__call__", None)
        )

        if is_async:
            result = handler(**arguments)
        else:
            result = await asyncio.to_thread(handler, **arguments)
        if inspect.isawaitable(result):
            result = await result

        return result

    @staticmethod
    def _accepts_trace_id(handler: Callable[..., Any]) -> bool:
        try:
            sig = inspect.signature(handler)
        except (TypeError, ValueError):
            return False
        return "trace_id" in sig.parameters

    @staticmethod
    def _build_args_summary(arguments: Any) -> str:
        """只记录参数名称，不记录参数值，避免信息泄露"""
        if not isinstance(arguments, dict):
            return f"<non-dict:{type(arguments).__name__}>"
        keys = sorted(str(key) for key in arguments.keys())
        summary = ",".join(keys)
        return summary[:200]

    @staticmethod
    def _add_trace(
        context: HarnessContext,
        tool_name: str,
        risk_level: ToolRiskLevel | None,
        args_summary: str,
        started_at: datetime,
        start_time: float,
        status: ToolExecutionStatus,
        error: Exception | None = None,
        truncated: bool = False,
    ) -> None:
        """统一构建并记录执行轨迹"""
        finished_at = datetime.now(timezone.utc)
        duration_ms = (time.perf_counter() - start_time) * 1000
        safe_error = redact_text(str(error))[:200] if error else None

        trace = ToolExecutionTrace(
            task_id=context.task_id,
            trace_id=context.trace_id,
            tool_name=tool_name,
            risk_level=risk_level,
            args_summary=args_summary,
            truncated=truncated,
            started_at=started_at,
            finished_at=finished_at,
            duration_ms=duration_ms,
            status=status,
            error_type=type(error).__name__ if error else None,
            error_message=safe_error,
        )
        context.add_trace(trace)
