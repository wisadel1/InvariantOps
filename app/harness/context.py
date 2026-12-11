
from app.harness.policy import HarnessPolicy
from app.schemas.harness import (
    HarnessTask,
    ToolExecutionTrace,
)

class HarnessContextError(Exception):
	"""Harness 上下文执行异常"""
class ToolNotAllowedError(HarnessContextError):
	"""工具不允许"""
class ToolCallBudgetExceededError(HarnessContextError):
	"""工具调用次数过多"""

class HarnessContext:
	def __init__(
		self,
		task: HarnessTask,
		policy: HarnessPolicy,
	):
		self.task = task
		self.policy = policy
		
	@property
	def task_id(self):
		"""获取当前任务 ID"""
		return self.task.task_id
	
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
			raise ToolNotAllowedError(
				f"不允许调用工具：{tool_name}"
			)
		if self.task.tool_call_count >= self.policy.max_tool_calls:
			raise ToolCallBudgetExceededError(f"工具调用次数已达上限")
		
		self.task.tool_call_count += 1
		
	def add_trace(self, trace: ToolExecutionTrace) -> None:
		"""添加一次工具调用执行轨迹"""
		self.task.traces.append(trace)