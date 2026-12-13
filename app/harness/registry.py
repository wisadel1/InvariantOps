import inspect
from collections.abc import Callable
from dataclasses import dataclass
import re
from typing import Any

from pydantic import BaseModel


class ToolRegistryError(Exception):
    """工具注册表异常。"""


class ToolAlreadyRegisteredError(ToolRegistryError):
    """工具重复注册。"""


class ToolNotFoundError(ToolRegistryError):
    """工具不存在。"""


@dataclass(frozen=True)
class ToolDefinition:
    """工具定义。"""

    name: str
    description: str
    handler: Callable[..., Any]
    args_model: type[BaseModel]


class ToolRegistry:
    """管理 Harness 允许使用的工具。"""

    def __init__(self):
        self._tools: dict[str, ToolDefinition] = {}

    def register(
        self,
        name: str,
        handler: Callable[..., Any],
        args_model: type[BaseModel],
        description: str = "",
    ) -> None:
        """注册一个工具。"""

        if not isinstance(name, str) or not re.fullmatch(
            r"[a-zA-Z][a-zA-Z0-9_]*", name
        ):
            raise ValueError("工具名称格式不合法")

        if not callable(handler):
            raise ValueError("工具处理函数必须可调用")

        if not inspect.isclass(args_model) or not issubclass(args_model, BaseModel)\
                or args_model is BaseModel:
            raise TypeError("传入的参数模型必须是BaseModel子类")

        if name in self._tools:
            raise ToolAlreadyRegisteredError(
                f"工具已经注册: {name}"
            )

        self._tools[name] = ToolDefinition(
            name=name,
            description=description,
            handler=handler,
            args_model = args_model,
        )

    def get(self, name: str) -> ToolDefinition:
        """根据名称获取工具定义。"""

        tool = self._tools.get(name)

        if tool is None:
            raise ToolNotFoundError(
                f"工具不存在: {name}"
            )

        return tool

    def contains(self, name: str) -> bool:
        """检查工具是否已经注册。"""
        return name in self._tools

    def list_tools(self) -> list[ToolDefinition]:
        """获取所有已注册工具。"""
        return list(self._tools.values())

    def list_names(self) -> set[str]:
        """获取所有已注册工具名称。"""
        return set(self._tools.keys())
