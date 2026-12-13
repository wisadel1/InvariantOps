import asyncio
import inspect
import logging
import time
from collections.abc import Awaitable, Callable
from datetime import datetime, timezone
from typing import Any

from pydantic import ValidationError

from app.harness.context import (
	HarnessContext,
	ToolCallBudgetExceededError,
	ToolNotAllowedError,
)
from app.harness.exceptions import ToolExecutionError, ToolArgumentsError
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
)

logger = logging.getLogger(__name__)

class HarnessRunner:
	def __init__(self, registry: ToolRegistry):
		self.registry = registry
		
	async def execute_tool(self, context: HarnessContext, tool_name: str, arguments: dict[str, Any],) -> Any:
		"""执行一次工具调用
		顺序：
		检查工具是否注册
		检查工具权限与调用预算
		执行工具
		记录执行轨迹
		"""
		
		started_at = datetime.now(timezone.utc)
		start_time = time.perf_counter()
		args_summary = self._build_args_summary(arguments)
		
		try:
			tool = self.registry.get(tool_name)
		except ToolNotFoundError as exc:
			self._add_trace(
				context = context,
				tool_name = tool_name,
				args_summary = args_summary,
				started_at = started_at,
				start_time = start_time,
				status = ToolExecutionStatus.REJECTED,
				error = exc,
			)
			raise
		
		try:
			context.authorize_tool_call(tool_name)
		except (ToolNotAllowedError, ToolCallBudgetExceededError) as exc:
			self._add_trace(
				context=context,
				tool_name=tool_name,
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
				context = context,
				tool_name = tool_name,
				args_summary = args_summary,
				started_at = started_at,
				start_time = start_time,
				status = ToolExecutionStatus.REJECTED,
				error = exc,
			)
			raise ToolArgumentsError(
				f"工具参数校验失败: {tool_name}"
			) from exc
		
		try:
			result = await self._invoke_handler(
				tool.handler,
				validated_args.model_dump(),
			)
		except asyncio.CancelledError:
			self._add_trace(
				context = context,
				tool_name = tool_name,
				args_summary = args_summary,
				started_at = started_at,
				start_time = start_time,
				status = ToolExecutionStatus.CANCELLED,
			)
			raise
		
		except Exception as exc:
			logger.exception("工具执行失败: %s", tool_name)
			
			self._add_trace(
				context = context,
				tool_name = tool_name,
				args_summary = args_summary,
				started_at = started_at,
				start_time = start_time,
				status = ToolExecutionStatus.FAILED,
				error = exc,
			)
			raise ToolExecutionError(
				f"工具执行失败: {tool_name}"
			) from exc
		
		self._add_trace(
			context = context,
			tool_name = tool_name,
			args_summary = args_summary,
			started_at = started_at,
			start_time = start_time,
			status = ToolExecutionStatus.SUCCESS,
		)
		
		return result
	
	async def run_task(
		self,
		task: HarnessTask,
		policy:HarnessPolicy,
		operation: Callable[
			[HarnessContext],
			Awaitable[Any],
		]
	) -> HarnessTask:
		"""执行一个完整的Harness任务"""
		if task.status != HarnessTaskStatus.PENDING:
			raise ValueError("任务状态不是PENDING")
		context = HarnessContext(task, policy)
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
		is_async = (
			inspect.iscoroutinefunction(handler)
			or inspect.iscoroutinefunction(
			getattr(handler, "__call__", None)
			)
		)
		
		if is_async:
			result = handler(**arguments)
		else:
			result = await asyncio.to_thread(
				handler,
				**arguments,
			)
		if inspect.isawaitable(result):
			result = await result
			
		return result
	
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
		args_summary: str,
		started_at: datetime,
		start_time: float,
		status: ToolExecutionStatus,
		error: Exception | None = None,
	) -> None:
		"""统一构建并记录执行轨迹"""
		finished_at = datetime.now(timezone.utc)
		duration_ms = (
			time.perf_counter() - start_time
		) * 1000
		
		trace = ToolExecutionTrace(
			tool_name = tool_name,
			args_summary = args_summary,
			started_at = started_at,
			finished_at = finished_at,
			duration_ms = duration_ms,
			status = status,
			error_type = (
				type(error).__name__ if error else None
			),
			error_message = (
				str(error)[:200] if error else None
			),
		)
		context.add_trace(trace)
