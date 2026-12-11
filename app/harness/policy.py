
from pydantic import BaseModel, Field, field_validator

class HarnessPolicy(BaseModel):
	"""Harness 单个任务执行策略"""
	
	allowed_tools: set[str] = Field(default_factory = set)
	max_tool_calls: int = Field(default = 10, ge = 1)
	timeout_seconds: float = Field(default = 60.0, gt = 0)
	
	@field_validator("allowed_tools")
	@classmethod
	def validate_allowed_tools(cls, tools: set[str]) -> set[str]:
		"""检查工具名称是否合法"""
		if any(not tool.strip() for tool in tools):
			raise ValueError("工具名称不能为空")
		
		return tools