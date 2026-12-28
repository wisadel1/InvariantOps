from app.harness.registry import ToolRegistry
from app.invariants.registry import InvariantRegistry
from app.schemas.tool_args import (
    DiagnoseStockArgs,
    EmptyToolArgs,
    InspectCouponIssuanceArgs,
    InspectOrderCouponArgs,
    VerifyCouponInvariantsArgs,
)
from app.services.coupon_audit_service import CouponAuditService
from app.services.invariant_verification_service import (
    InvariantVerificationService,
)
from app.services.stock_diagnosis_service import StockDiagnosisService
from app.tools.handlers.coupon_audit import (
    create_inspect_coupon_issuance_handler,
    create_inspect_order_coupon_handler,
)
from app.tools.handlers.invariants import (
    create_list_invariants_handler,
    create_verify_invariants_handler,
)
from app.tools.handlers.stock import create_diagnose_stock_handler
from app.tools.schemas import (
    DIAGNOSE_STOCK_TOOL,
    INSPECT_COUPON_ISSUANCE_TOOL,
    INSPECT_ORDER_COUPON_CONSISTENCY_TOOL,
    LIST_INVARIANTS_TOOL,
    VERIFY_COUPON_INVARIANTS_TOOL,
)


def register_stock_tools(
    registry: ToolRegistry,
    diagnosis_service: StockDiagnosisService,
) -> None:
    handler = create_diagnose_stock_handler(diagnosis_service)
    registry.register(
        DIAGNOSE_STOCK_TOOL["name"],
        handler,
        DiagnoseStockArgs,
        DIAGNOSE_STOCK_TOOL["description"],
    )


def register_coupon_audit_tools(
    registry: ToolRegistry,
    audit_service: CouponAuditService,
) -> None:
    registry.register(
        INSPECT_COUPON_ISSUANCE_TOOL["name"],
        create_inspect_coupon_issuance_handler(audit_service),
        InspectCouponIssuanceArgs,
        INSPECT_COUPON_ISSUANCE_TOOL["description"],
    )
    registry.register(
        INSPECT_ORDER_COUPON_CONSISTENCY_TOOL["name"],
        create_inspect_order_coupon_handler(audit_service),
        InspectOrderCouponArgs,
        INSPECT_ORDER_COUPON_CONSISTENCY_TOOL["description"],
    )


def register_invariant_tools(
    registry: ToolRegistry,
    invariant_registry: InvariantRegistry,
    verification_service: InvariantVerificationService,
) -> None:
    registry.register(
        LIST_INVARIANTS_TOOL["name"],
        create_list_invariants_handler(invariant_registry),
        EmptyToolArgs,
        LIST_INVARIANTS_TOOL["description"],
    )
    registry.register(
        VERIFY_COUPON_INVARIANTS_TOOL["name"],
        create_verify_invariants_handler(verification_service),
        VerifyCouponInvariantsArgs,
        VERIFY_COUPON_INVARIANTS_TOOL["description"],
    )
