from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field

class StockComparison(BaseModel):
	"""库存差异计算结果"""
	template_no: str
	
	mysql_remaining_quantity: int = Field(ge = 0)
	redis_remaining_quantity: int | None = Field(
		default = None,
		ge = 0,
	)
	
	difference: int | None = None
	
	status: Literal[
		"CONSISTENT",
		"MISMATCH",
		"REDIS_KEY_MISSING",
	]
	
	mysql_collected_at: datetime
	redis_collected_at: datetime
	compared_at: datetime