class HarnessError(Exception):
    """Harness 层异常基类"""


class ToolArgumentsError(HarnessError):
    """工具参数校验失败"""


class ToolExecutionError(HarnessError):
    """工具执行失败"""


class ToolTimeoutError(ToolExecutionError):
    """单次工具调用超时"""
