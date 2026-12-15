import asyncio

from app.adapters.mysql.client import MySQLReadOnlyClient
from app.schemas.coupon_audit import (
    CouponIssuanceAuditResult,
    OrderCouponAuditResult,
)


class CouponAuditService:
    """针对优惠券明细表与订单表的只读深度审计服务。"""

    def __init__(self, mysql_client: MySQLReadOnlyClient):
        self.mysql_client = mysql_client

    async def inspect_issuance(
        self,
        template_no: str,
    ) -> CouponIssuanceAuditResult:
        """核对模板表已发数量与 user_coupon 实际发券明细是否一致。"""
        stock = await self.mysql_client.get_coupon_stock(template_no)
        if stock is None:
            return CouponIssuanceAuditResult(
                template_no=template_no,
                status="TEMPLATE_NOT_FOUND",
            )

        stats = await self.mysql_client.count_user_coupons_by_status(
            stock.template_id
        )

        issuance_diff = stats.total_count - stock.issued_quantity
        actual_remaining_quantity = stock.total_quantity - stats.total_count
        status = "CONSISTENT" if issuance_diff == 0 else "MISMATCH"

        return CouponIssuanceAuditResult(
            template_no=template_no,
            status=status,
            template_total_quantity=stock.total_quantity,
            template_issued_quantity=stock.issued_quantity,
            actual_issued_count=stats.total_count,
            unused_count=stats.unused_count,
            locked_count=stats.locked_count,
            other_status_count=stats.other_status_count,
            issuance_diff=issuance_diff,
            actual_remaining_quantity=actual_remaining_quantity,
        )

    async def inspect_order_coupon_consistency(
        self,
        template_no: str,
    ) -> OrderCouponAuditResult:
        """并发核对券与订单之间的僵尸占用、有效单未锁券与超时未关单异常。"""
        stock = await self.mysql_client.get_coupon_stock(template_no)
        if stock is None:
            return OrderCouponAuditResult(
                template_no=template_no,
                status="TEMPLATE_NOT_FOUND",
            )

        zombie, unlocked, expired = await asyncio.gather(
            self.mysql_client.list_zombie_locked_coupons(stock.template_id),
            self.mysql_client.list_unlocked_active_order_coupons(
                stock.template_id
            ),
            self.mysql_client.list_expired_created_orders(stock.template_id),
        )

        has_anomaly = bool(zombie.items or unlocked.items or expired.items)
        status = "ANOMALY_DETECTED" if has_anomaly else "CONSISTENT"

        return OrderCouponAuditResult(
            template_no=template_no,
            status=status,
            zombie_locked_coupons=zombie,
            unlocked_active_order_coupons=unlocked,
            expired_created_orders=expired,
        )
