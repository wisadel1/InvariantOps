from app.schemas.invariant import InvariantDefinition


class InvariantRegistryError(Exception):
    """不变量注册表异常"""


class InvariantAlreadyRegisteredError(InvariantRegistryError):
    """不变量重复注册"""


class InvariantNotFoundError(InvariantRegistryError):
    """不变量不存在"""


class InvariantRegistry:
    """管理业务不变量定义的只读注册表。"""

    def __init__(self):
        self._invariants: dict[str, InvariantDefinition] = {}

    def register(self, invariant: InvariantDefinition) -> None:
        if invariant.invariant_id in self._invariants:
            raise InvariantAlreadyRegisteredError(
                f"不变量已注册: {invariant.invariant_id}"
            )
        self._invariants[invariant.invariant_id] = invariant

    def get(self, invariant_id: str) -> InvariantDefinition:
        invariant = self._invariants.get(invariant_id)
        if invariant is None:
            raise InvariantNotFoundError(f"不变量不存在: {invariant_id}")
        return invariant

    def list_all(self) -> list[InvariantDefinition]:
        return list(self._invariants.values())

    def list_by_domain(self, domain: str) -> list[InvariantDefinition]:
        return [
            item
            for item in self._invariants.values()
            if item.domain == domain
        ]


DEFAULT_COUPON_INVARIANTS = [
    InvariantDefinition(
        invariant_id="STOCK_CONSISTENCY",
        name="缓存与数据库库存一致性",
        domain="coupon",
        description=(
            "优惠券模板在 Redis 中的剩余库存应与 MySQL 真实剩余库存保持一致；"
            "允许高并发预扣与落库之间存在短暂收敛窗口，但多次采样后不应持续偏离或丢失 Key。"
        ),
        expression="redis_remaining == total_quantity - actual_issued_count",
        convergence_window_seconds=3.0,
        severity="CRITICAL",
        related_tools=["get_stock_snapshot", "verify_invariants", "audit_issuance"],
    ),
    InvariantDefinition(
        invariant_id="ISSUANCE_CONSISTENCY",
        name="发券计数与明细账实一致性",
        domain="coupon",
        description=(
            "coupon_template.issued_quantity 必须等于 user_coupon 明细表的实际发放行数，"
            "且实际发放总数不得超过 total_quantity。"
        ),
        expression="issued_quantity == COUNT(user_coupon) AND COUNT(user_coupon) <= total_quantity",
        convergence_window_seconds=0.0,
        severity="CRITICAL",
        related_tools=["audit_issuance", "verify_invariants"],
    ),
    InvariantDefinition(
        invariant_id="ORDER_COUPON_BINDING",
        name="优惠券与订单状态绑定一致性",
        domain="coupon",
        description=(
            "CREATED 订单须绑定 status=1 券；PAID 订单须绑定 status=2 已核销券；"
            "CANCELLED 订单不得仍占用或核销券；不应存在已过期的 CREATED 超时未关订单。"
        ),
        expression="CREATED<->status=1 AND PAID<->status=2 AND NOT expired(CREATED)",
        convergence_window_seconds=0.0,
        severity="HIGH",
        related_tools=["audit_orders", "verify_invariants"],
    ),
]


def create_default_invariant_registry() -> InvariantRegistry:
    registry = InvariantRegistry()
    for invariant in DEFAULT_COUPON_INVARIANTS:
        registry.register(invariant)
    return registry
