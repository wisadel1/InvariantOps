from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field

class StockStabilityResult(BaseModel):
	"""库存连续采样后的稳定性判断结果"""
	
	template_no: str
	
	status: Literal[
		"INSUFFICIENT_SAMPLES",
		"CONSISTENT",
		"CONVERGED",
		"PERSISTENT_MISMATCH",
		"PERSISTENT_REDIS_KEY_MISSING",
		"INCONCLUSIVE"
	]
	
	sample_count: int = Field(ge = 0)
	mismatch_count: int = Field(ge = 0)
	missing_key_count: int = Field(ge = 0)
	
	first_sample_at: datetime | None = None
	last_sample_at: datetime | None = None
	
	evaluated_at: datetime