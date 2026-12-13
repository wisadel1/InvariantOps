class HarnessExecutionError(Exception):
	"""Harness 执行异常"""

class ToolExecutionError(HarnessExecutionError):
	"""工具执行失败"""
	
class HarnessTimeoutError(HarnessExecutionError):
	"""Harness 任务执行超时"""
	
class HarnessCancelledError(HarnessExecutionError):
	"""Harness 任务被取消"""
	
class ToolArgumentsError(HarnessExecutionError):
	"""工具参数校验失败"""