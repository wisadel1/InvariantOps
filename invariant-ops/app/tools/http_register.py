from app.clients.campus_coupon import CampusCouponClient
from app.harness.registry import ToolRegistry
from app.invariants.registry import InvariantRegistry
from app.schemas.tool_args import (
    AuditIssuanceArgs,
    AuditOrdersArgs,
    GetStockSnapshotArgs,
    ListInvariantsArgs,
    ProposeRepairArgs,
    ReverifyInvariantsArgs,
    SearchLogsArgs,
    VerifyInvariantsArgs,
)
from app.tools.handlers.http_tools import (
    create_audit_issuance_handler,
    create_audit_orders_handler,
    create_get_stock_snapshot_handler,
    create_http_list_invariants_handler,
    create_propose_repair_handler,
    create_reverify_invariants_handler,
    create_search_logs_handler,
    create_verify_invariants_http_handler,
)


READ_ONLY_TOOL_NAMES = {
    "list_invariants",
    "get_stock_snapshot",
    "verify_invariants",
    "audit_issuance",
    "audit_orders",
    "search_logs",
}

DIAGNOSIS_ALLOWED_TOOL_NAMES = READ_ONLY_TOOL_NAMES | {"propose_repair"}
REVERIFY_ALLOWED_TOOL_NAMES = {"reverify_invariants"}


def register_http_diagnosis_tools(
    registry: ToolRegistry,
    client: CampusCouponClient,
    invariant_registry: InvariantRegistry,
) -> None:
    """Register all 8 V1 HTTP-backed tools. Zero business write tools are registered."""
    registry.register(
        "list_invariants",
        create_http_list_invariants_handler(invariant_registry),
        ListInvariantsArgs,
        "列出系统支持的只读业务不变量规则元数据（标准 ID、公式、收敛窗口与排查工具）。",
        risk_level="READ_ONLY",
        timeout_seconds=5.0,
        max_response_bytes=64 * 1024,
    )
    registry.register(
        "get_stock_snapshot",
        create_get_stock_snapshot_handler(client),
        GetStockSnapshotArgs,
        "通过 Java Agent API 获取指定优惠券模板的单次库存快照（零业务写入）。",
        risk_level="READ_ONLY",
        timeout_seconds=5.0,
        max_response_bytes=64 * 1024,
    )
    registry.register(
        "verify_invariants",
        create_verify_invariants_http_handler(client),
        VerifyInvariantsArgs,
        "调用 Java 确定性不变量验证 API（3~5 次采样），裁决 STOCK/ISSUANCE/ORDER 三条不变量。",
        risk_level="READ_ONLY",
        timeout_seconds=15.0,
        max_response_bytes=128 * 1024,
    )
    registry.register(
        "audit_issuance",
        create_audit_issuance_handler(client),
        AuditIssuanceArgs,
        "调用 Java 发券明细审计 API（COUNT(user_coupon) 双口径聚合与分页异常明细）。",
        risk_level="READ_ONLY",
        timeout_seconds=10.0,
        max_response_bytes=128 * 1024,
    )
    registry.register(
        "audit_orders",
        create_audit_orders_handler(client),
        AuditOrdersArgs,
        "调用 Java 订单与优惠券三态绑定审计 API（7 类异常计数与受限样本）。",
        risk_level="READ_ONLY",
        timeout_seconds=10.0,
        max_response_bytes=128 * 1024,
    )
    registry.register(
        "search_logs",
        create_search_logs_handler(client),
        SearchLogsArgs,
        "调用 Java 受控结构化 JSONL 日志检索 API（返回结果标记 untrusted_data=True）。",
        risk_level="READ_ONLY",
        timeout_seconds=10.0,
        max_response_bytes=256 * 1024,
    )
    registry.register(
        "propose_repair",
        create_propose_repair_handler(client),
        ProposeRepairArgs,
        "向 Java 管理面提交不可变修复提案（仅写入 PENDING_REVIEW，严禁执行任何业务写操作）。",
        risk_level="CONTROL_PLANE_WRITE",
        timeout_seconds=10.0,
        max_response_bytes=64 * 1024,
    )
    registry.register(
        "reverify_invariants",
        create_reverify_invariants_handler(client),
        ReverifyInvariantsArgs,
        "在独立复验阶段使用全新 reverify_trace_id 调用 Java 确定性验证 API。",
        risk_level="READ_ONLY",
        timeout_seconds=15.0,
        max_response_bytes=128 * 1024,
    )
