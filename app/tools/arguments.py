from pydantic import BaseModel, ConfigDict, Field


class GetCouponStockArgs(BaseModel):
	model_config = ConfigDict(extra = "forbid")
	
	template_no: str = Field(
		min_length = 1,
		description = "优惠券模板编号"
	)
	