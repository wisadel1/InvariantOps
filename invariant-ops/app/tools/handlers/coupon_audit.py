from app.services.coupon_audit_service import CouponAuditService


def create_inspect_coupon_issuance_handler(audit_service: CouponAuditService):
    async def inspect_coupon_issuance(template_no: str) -> dict:
        result = await audit_service.inspect_issuance(template_no)
        return result.model_dump(mode="json")

    return inspect_coupon_issuance


def create_inspect_order_coupon_handler(audit_service: CouponAuditService):
    async def inspect_order_coupon_consistency(template_no: str) -> dict:
        result = await audit_service.inspect_order_coupon_consistency(
            template_no
        )
        return result.model_dump(mode="json")

    return inspect_order_coupon_consistency
