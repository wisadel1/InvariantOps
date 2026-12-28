import asyncio

from app.schemas.invariant import InvariantVerificationReport
from app.services.coupon_audit_service import CouponAuditService
from app.services.stock_diagnosis_service import StockDiagnosisService
from app.verifiers.coupon_verifier import CouponInvariantVerifier


class InvariantVerificationService:
    """编排多源只读证据采集并调用确定性验证器出具报告。"""

    def __init__(
        self,
        stock_diagnosis_service: StockDiagnosisService,
        coupon_audit_service: CouponAuditService,
        verifier: CouponInvariantVerifier,
    ):
        self.stock_diagnosis_service = stock_diagnosis_service
        self.coupon_audit_service = coupon_audit_service
        self.verifier = verifier

    async def verify_template(
        self,
        template_no: str,
    ) -> InvariantVerificationReport:
        stock_result, issuance_result, order_result = await asyncio.gather(
            self.stock_diagnosis_service.diagnose(template_no),
            self.coupon_audit_service.inspect_issuance(template_no),
            self.coupon_audit_service.inspect_order_coupon_consistency(
                template_no
            ),
        )

        if stock_result.status == "FAILED":
            raise RuntimeError(
                stock_result.error_message or "库存采样诊断执行失败"
            )

        return self.verifier.verify(
            template_no=template_no,
            stock_diagnosis=stock_result,
            issuance_audit=issuance_result,
            order_audit=order_result,
        )
