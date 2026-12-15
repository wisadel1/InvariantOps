from datetime import datetime
from typing import Generic, Literal, TypeVar

from pydantic import BaseModel, Field, computed_field


class UserCouponStats(BaseModel):
	template_id: int = Field(gt = 0)
	counts_by_status: dict[int, int] = Field(default_factory = dict)
	@computed_field
	@property
	def total_count(self) -> int:
		return sum(self.counts_by_status.values())
	
	@computed_field
	@property
	def unused_count(self) -> int:
		return self.counts_by_status.get(0, 0)
	
	@computed_field
	@property
	def locked_count(self) -> int:
		return self.counts_by_status.get(1, 0)
	
	@computed_field
	@property
	def other_status_count(self) -> int:
		return sum(
			cnt for status, cnt in self.counts_by_status.items()
			if status not in (0, 1)
		)
	
class ZombieLockedCouponItem(BaseModel):
	coupon_no: str
	order_no: str | None = None
	order_status: str | None = None

class UnlockedActiveOrderItem(BaseModel):
	order_no: str
	coupon_no: str
	order_status: str
	coupon_status: int | None
class ExpiredCreatedOrderItem(BaseModel):
	order_no: str
	coupon_no: str
	expire_time: datetime
	
T = TypeVar("T")
class AnomalySampleBatch(BaseModel, Generic[T]):
	items: list[T] = Field(default_factory = list)
	has_more: bool = False


class CouponIssuanceAuditResult(BaseModel):
	"""优惠券模板计数与 user_coupon 明细对账结果"""

	template_no: str
	status: Literal["CONSISTENT", "MISMATCH", "TEMPLATE_NOT_FOUND"]

	template_total_quantity: int | None = None
	template_issued_quantity: int | None = None
	actual_issued_count: int | None = None
	unused_count: int | None = None
	locked_count: int | None = None
	other_status_count: int | None = None
	issuance_diff: int | None = None
	actual_remaining_quantity: int | None = None


class OrderCouponAuditResult(BaseModel):
	"""优惠券与订单跨表状态一致性审计结果"""

	template_no: str
	status: Literal["CONSISTENT", "ANOMALY_DETECTED", "TEMPLATE_NOT_FOUND"]

	zombie_locked_coupons: AnomalySampleBatch[ZombieLockedCouponItem] = Field(
		default_factory = AnomalySampleBatch
	)
	unlocked_active_order_coupons: AnomalySampleBatch[UnlockedActiveOrderItem] = Field(
		default_factory = AnomalySampleBatch
	)
	expired_created_orders: AnomalySampleBatch[ExpiredCreatedOrderItem] = Field(
		default_factory = AnomalySampleBatch
	)
	