from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field

from app.schemas.stock_comparison import StockComparison
from app.schemas.stock_stability import StockStabilityResult

class StockDiagnosisResult(BaseModel):
	"""一次完整库存诊断任务的结果"""
	template_no: str
	
	status: Literal[
		"COMPLETED",
		"TEMPLATE_NOT_FOUND",
		"FAILED",
	]
	
	requested_sample_count: int = Field(gt = 0)
	sample_count: int = Field(ge = 0)
	sample_interval_seconds: float = Field(ge = 0)
	
	comparisons: list[StockComparison] = Field(
		default_factory = list
	)
	
	stability: StockStabilityResult | None = None
	
	error_type: str | None = None
	error_message: str | None = None
	
	started_at: datetime
	finished_at: datetime