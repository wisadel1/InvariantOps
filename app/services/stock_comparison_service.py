from datetime import datetime, timezone

from networkx.algorithms.operators.binary import difference
from torch.mtia import snapshot

from app.schemas.stock import StockSnapshot
from app.schemas.stock_comparison import StockComparison

class StockComparisonService:
	"""计算MYSQL与REDIS库存差异"""
	def compare(
		self,
	    snapshot: StockSnapshot,
	):
		mysql_remaining = snapshot.mysql.remaining_quantity
		redis_remaining = snapshot.redis.remaining_quantity
		
		if redis_remaining is None:
			difference = None
			status = "REDIS_KEY_MISSING"
		elif mysql_remaining == redis_remaining:
			difference = 0
			status = "CONSISTENT"
		else:
			difference = redis_remaining - mysql_remaining
			status = "MISMATCH"
		
		return StockComparison(
			template_no = snapshot.template_no,
			mysql_remaining_quantity = mysql_remaining,
			redis_remaining_quantity = redis_remaining,
			difference = difference,
			status = status,
			mysql_collected_at = snapshot.mysql_collected_at,
			redis_collected_at = snapshot.redis_collected_at,
			compared_at = datetime.now(timezone.utc),
		)