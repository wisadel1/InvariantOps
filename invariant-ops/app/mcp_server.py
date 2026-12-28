"""LEGACY optional MCP Server adapter (non-core in V1; see TASK-1001).

Uses legacy direct MySQL/Redis read-only adapters and is NOT required or mounted by
the V1 FastAPI runtime (which accesses Java strictly via CampusCouponClient HTTP API).
"""

from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass
from typing import Any

from mcp.server.mcpserver import MCPServer

from app.adapters.mysql.client import MySQLReadOnlyClient
from app.adapters.redis.client import RedisReadOnlyClient
from app.config import settings
from app.invariants.registry import InvariantRegistry, create_default_invariant_registry
from app.services.coupon_audit_service import CouponAuditService
from app.services.incident_store import SQLiteIncidentStore
from app.services.invariant_verification_service import InvariantVerificationService
from app.services.stock_comparison_service import StockComparisonService
from app.services.stock_diagnosis_service import StockDiagnosisService
from app.services.stock_snapshot_service import StockSnapshotService
from app.services.stock_stability_checker import StockStabilityChecker
from app.verifiers.coupon_verifier import CouponInvariantVerifier


@dataclass
class InvariantOpsRuntime:
    """MCP Server 运行时共享的只读诊断服务与工单仓库。"""

    invariant_registry: InvariantRegistry
    stock_diagnosis_service: StockDiagnosisService
    coupon_audit_service: CouponAuditService
    invariant_verification_service: InvariantVerificationService
    incident_store: SQLiteIncidentStore


@asynccontextmanager
async def default_runtime_lifespan() -> AsyncIterator[InvariantOpsRuntime]:
    redis_client = RedisReadOnlyClient(settings.redis_url)
    mysql_client = MySQLReadOnlyClient(
        host=settings.mysql_host,
        port=settings.mysql_port,
        user=settings.mysql_user,
        password=settings.mysql_password,
        database=settings.mysql_database,
    )
    stock_snapshot_service = StockSnapshotService(mysql_client, redis_client)
    stock_diagnosis_service = StockDiagnosisService(
        stock_snapshot_service,
        StockComparisonService(),
        StockStabilityChecker(),
    )
    coupon_audit_service = CouponAuditService(mysql_client)
    invariant_registry = create_default_invariant_registry()
    coupon_verifier = CouponInvariantVerifier(invariant_registry)
    invariant_verification_service = InvariantVerificationService(
        stock_diagnosis_service,
        coupon_audit_service,
        coupon_verifier,
    )
    incident_store = SQLiteIncidentStore(settings.incident_db_path)

    await mysql_client.connect()
    try:
        yield InvariantOpsRuntime(
            invariant_registry=invariant_registry,
            stock_diagnosis_service=stock_diagnosis_service,
            coupon_audit_service=coupon_audit_service,
            invariant_verification_service=invariant_verification_service,
            incident_store=incident_store,
        )
    finally:
        incident_store.close()
        await mysql_client.close()
        await redis_client.close()


def create_mcp_server(
    runtime: InvariantOpsRuntime | None = None,
    runtime_lifespan_factory: Callable[[], Any] | None = None,
) -> MCPServer:
    """构建复用现有确定性诊断服务的标准 MCP Server（mcp 2.x MCPServer）。"""

    holder: dict[str, InvariantOpsRuntime] = {}
    if runtime is not None:
        holder["current"] = runtime

    @asynccontextmanager
    async def server_lifespan(_server: MCPServer) -> AsyncIterator[None]:
        if runtime is not None:
            yield
            return
        factory = runtime_lifespan_factory or default_runtime_lifespan
        async with factory() as active_runtime:
            holder["current"] = active_runtime
            try:
                yield
            finally:
                holder.pop("current", None)

    def _rt() -> InvariantOpsRuntime:
        active = holder.get("current")
        if active is None:
            raise RuntimeError("InvariantOps MCP runtime 尚未初始化")
        return active

    server = MCPServer(
        name="InvariantOps",
        description="优惠券与订单业务不变量只读诊断 MCP 服务",
        lifespan=server_lifespan,
    )

    @server.tool(
        name="list_invariants",
        description="列出当前系统登记的全部只读业务不变量规则（表达式、收敛窗口、严重级及关联工具）。",
    )
    async def list_invariants() -> dict[str, Any]:
        items = [item.model_dump(mode="json") for item in _rt().invariant_registry.list_all()]
        return {"total": len(items), "items": items}

    @server.tool(
        name="diagnose_stock",
        description="对指定优惠券模板执行多次采样，诊断 Redis 与 MySQL 剩余库存一致性及稳定性。",
    )
    async def diagnose_stock(template_no: str) -> dict[str, Any]:
        result = await _rt().stock_diagnosis_service.diagnose(template_no)
        return result.model_dump(mode="json")

    @server.tool(
        name="inspect_coupon_issuance",
        description="核对指定模板的 coupon_template.issued_quantity 与 user_coupon 明细总数及状态分布。",
    )
    async def inspect_coupon_issuance(template_no: str) -> dict[str, Any]:
        result = await _rt().coupon_audit_service.inspect_issuance(template_no)
        return result.model_dump(mode="json")

    @server.tool(
        name="inspect_order_coupon_consistency",
        description="排查指定模板下 user_coupon 与 orders 之间的跨表异常（僵尸锁定、未锁定有效单、超时未关单）。",
    )
    async def inspect_order_coupon_consistency(template_no: str) -> dict[str, Any]:
        result = await _rt().coupon_audit_service.inspect_order_coupon_consistency(template_no)
        return result.model_dump(mode="json")

    @server.tool(
        name="verify_coupon_invariants",
        description="对指定模板执行全量确定性业务不变量验证，返回 PASS/FAIL/INCONCLUSIVE、根因代码与修复建议。",
    )
    async def verify_coupon_invariants(template_no: str) -> dict[str, Any]:
        report = await _rt().invariant_verification_service.verify_template(template_no)
        return report.model_dump(mode="json")

    @server.tool(
        name="list_recent_incidents",
        description="查询 SQLite 中持久化的历史告警工单及自动诊断报告，支持按 template_no 过滤。",
    )
    async def list_recent_incidents(
        template_no: str | None = None,
        limit: int = 20,
    ) -> dict[str, Any]:
        safe_limit = max(1, min(limit, 100))
        total, items = _rt().incident_store.list(template_no=template_no, limit=safe_limit)
        return {
            "total": total,
            "items": [item.model_dump(mode="json") for item in items],
        }

    return server


if __name__ == "__main__":
    create_mcp_server().run(transport="stdio")
