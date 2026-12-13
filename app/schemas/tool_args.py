

from pydantic import BaseModel, ConfigDict, Field


class EmptyToolArgs(BaseModel):
	"""空参数工具"""
	model_config = ConfigDict(extra = "forbid")
	
class DiagnoseStockArgs(BaseModel):
	"""诊断库存工具"""
	template_no: str = Field(min_length = 1)
	model_config = ConfigDict(extra = "forbid", str_strip_whitespace = True)