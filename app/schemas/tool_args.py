from pydantic import BaseModel, ConfigDict, Field


class EmptyToolArgs(BaseModel):
	"""空参数工具"""
	model_config = ConfigDict(extra = "forbid")


class TemplateNoArgs(BaseModel):
	"""按优惠券模板编号查询的通用入参"""
	template_no: str = Field(min_length = 1, description = "优惠券模板编号")
	model_config = ConfigDict(extra = "forbid", str_strip_whitespace = True)


class DiagnoseStockArgs(TemplateNoArgs):
	"""诊断库存工具"""


class InspectCouponIssuanceArgs(TemplateNoArgs):
	"""核对发券明细工具"""


class InspectOrderCouponArgs(TemplateNoArgs):
	"""核对订单与优惠券关联一致性工具"""


class VerifyCouponInvariantsArgs(TemplateNoArgs):
	"""确定性不变量全量验证工具"""