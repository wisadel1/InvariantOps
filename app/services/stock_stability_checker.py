from datetime import datetime, timezone

from app.schemas.stock_comparison import StockComparison
from app.schemas.stock_stability import StockStabilityResult

class StockStabilityChecker:
	"""根据多次库存采样判断库存差异是否持续存在"""
	
	MIN_SAMPLE_COUNT = 3
	
	def evaluate(
		self,
	    template_no: str,
		comparisons: list[StockComparison],
	) -> StockStabilityResult:
		sample_count = len(comparisons)
		
		if any(
			item.template_no != template_no
			for item in comparisons
		):
			raise ValueError("采样结果包含不同的优惠券模板")
		
		mismatch_count = sum(
			item.status == "MISMATCH"
			for item in comparisons
		)
		
		missing_key_count = sum(
			item.status == "REDIS_KEY_MISSING"
			for item in comparisons
		)
		
		if sample_count < self.MIN_SAMPLE_COUNT:
			status = "INSUFFICIENT_SAMPLES"
		else:
			statuses = [
				item.status for item in comparisons
			]
			
			if all(s == "CONSISTENT" for s in statuses):
				status = "CONSISTENT"
			elif statuses[-2:] == ["CONSISTENT", "CONSISTENT"]:
				status = "CONVERGED"
			elif all(s == "MISMATCH" for s in statuses):
				status = "PERSISTENT_MISMATCH"
			elif all(s == "REDIS_KEY_MISSING" for s in statuses):
				status = "PERSISTENT_REDIS_KEY_MISSING"
			else:
				status = "INCONCLUSIVE"
			
		return StockStabilityResult(
			template_no = template_no,
			status = status,
			sample_count = sample_count,
			mismatch_count = mismatch_count,
			missing_key_count = missing_key_count,
			first_sample_at = (
				comparisons[0].compared_at
				if comparisons else None
			),
			last_sample_at = (
				comparisons[-1].compared_at
				if comparisons else None
			),
			evaluated_at = datetime.now(timezone.utc),
		)