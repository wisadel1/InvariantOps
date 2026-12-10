import asyncio
import logging
from datetime import datetime, timezone

from torch.mtia import snapshot

from app.schemas.stock_diagnosis import StockDiagnosisResult
from app.services.stock_snapshot_service import StockSnapshotService
from app.services.stock_comparison_service import StockComparisonService
from app.services.stock_stability_checker import StockStabilityChecker

logger = logging.getLogger(__name__)

class StockDiagnosisService:
	"""编排完整的库存诊断流程"""
	
	def __init__(
		self,
		snapshot_service: StockSnapshotService,
		comparison_service: StockComparisonService,
		stability_checker: StockStabilityChecker,
		sample_count: int = 3,
		sample_interval_seconds: float = 1.0,
	):
		if sample_count < StockStabilityChecker.MIN_SAMPLE_COUNT:
			raise ValueError("采样次数过少")
		
		if sample_interval_seconds < 0:
			raise ValueError("采样间隔不能小于0")
		
		self.snapshot_service = snapshot_service
		self.comparison_service = comparison_service
		self.stability_checker = stability_checker
		
		self.sample_count = sample_count
		self.sample_interval_seconds = sample_interval_seconds
		
	async def diagnose(
		self,
	    template_no: str
	) -> StockDiagnosisResult:
		started_at = datetime.now(timezone.utc)
		comparisons = []
		
		try:
			for index in range(self.sample_count):
				snapshot = await self.snapshot_service.collect(template_no)
				
				if snapshot is None:
					return self._build_result(
						template_no = template_no,
						status = "TEMPLATE_NOT_FOUND",
						comparisons = comparisons,
						started_at = started_at,
					)
				comparison = self.comparison_service.compare(snapshot)
				
				comparisons.append(comparison)
				
				if index < self.sample_count - 1:
					await asyncio.sleep(self.sample_interval_seconds)
		except Exception as exc:
			logger.exception(
				"库存执行失败，template_no = %s",
				template_no,
			)
			return self._build_result(
				template_no = template_no,
				status = "FAILED",
				comparisons = comparisons,
				started_at = started_at,
				error_type = type(exc).__name__,
				error_message = "库存采样或差异计算过程中发生异常",
			)
		
		stability = self.stability_checker.evaluate(template_no, comparisons,)
		
		return self._build_result(
			template_no = template_no,
			status = "COMPLETED",
			comparisons = comparisons,
			started_at = started_at,
			stability = stability,
		)
	
	def _build_result(
		self,
		template_no: str,
		status: str,
		comparisons: list,
		started_at: datetime,
		stability = None,
		error_type: str | None = None,
		error_message: str | None = None,
	) -> StockDiagnosisResult:
		return StockDiagnosisResult(
			template_no = template_no,
			status = status,
			requested_sample_count = self.sample_count,
			sample_count = len(comparisons),
			sample_interval_seconds = self.sample_interval_seconds,
			comparisons = comparisons,
			stability = stability,
			error_type = error_type,
			error_message = error_message,
			started_at = started_at,
			finished_at = datetime.now(timezone.utc),
		)
		
			