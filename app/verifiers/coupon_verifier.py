from datetime import datetime, timezone

from app.invariants.registry import (
    InvariantRegistry,
    create_default_invariant_registry,
)
from app.schemas.coupon_audit import (
    CouponIssuanceAuditResult,
    OrderCouponAuditResult,
)
from app.schemas.invariant import (
    InvariantCheckResult,
    InvariantVerificationReport,
    VerificationOverallStatus,
)
from app.schemas.stock_diagnosis import StockDiagnosisResult


class CouponInvariantVerifier:
    """基于多源客观证据与不变量注册表的纯确定性验证器。"""

    def __init__(self, registry: InvariantRegistry | None = None):
        self.registry = registry or create_default_invariant_registry()

    def verify(
        self,
        template_no: str,
        stock_diagnosis: StockDiagnosisResult,
        issuance_audit: CouponIssuanceAuditResult,
        order_audit: OrderCouponAuditResult,
    ) -> InvariantVerificationReport:
        verified_at = datetime.now(timezone.utc)

        if (
            stock_diagnosis.status == "TEMPLATE_NOT_FOUND"
            or issuance_audit.status == "TEMPLATE_NOT_FOUND"
            or order_audit.status == "TEMPLATE_NOT_FOUND"
        ):
            return InvariantVerificationReport(
                template_no=template_no,
                status="TEMPLATE_NOT_FOUND",
                stock_diagnosis=stock_diagnosis,
                issuance_audit=issuance_audit,
                order_audit=order_audit,
                verified_at=verified_at,
            )

        stock_check, stock_actions = self._check_stock_cache_invariant(
            stock_diagnosis,
            issuance_audit,
        )
        issuance_check, issuance_actions = self._check_issuance_ledger_invariant(
            issuance_audit
        )
        order_check, order_actions = self._check_order_coupon_invariant(
            order_audit
        )

        checks = [stock_check, issuance_check, order_check]
        overall_status = self._rollup_status(checks)
        violated_invariants = [
            check.invariant_id for check in checks if check.status == "FAIL"
        ]
        root_causes = self._dedupe_preserve_order(
            cause for check in checks for cause in check.root_causes
        )
        suggested_actions = self._dedupe_preserve_order(
            [*stock_actions, *issuance_actions, *order_actions]
        )

        return InvariantVerificationReport(
            template_no=template_no,
            status=overall_status,
            checks=checks,
            violated_invariants=violated_invariants,
            root_causes=root_causes,
            suggested_actions=suggested_actions,
            stock_diagnosis=stock_diagnosis,
            issuance_audit=issuance_audit,
            order_audit=order_audit,
            verified_at=verified_at,
        )

    def _check_stock_cache_invariant(
        self,
        stock_diagnosis: StockDiagnosisResult,
        issuance_audit: CouponIssuanceAuditResult,
    ) -> tuple[InvariantCheckResult, list[str]]:
        inv = self.registry.get("INV_STOCK_CACHE_CONSISTENCY")
        stability = stock_diagnosis.stability

        if stability is None or stability.status in (
            "INSUFFICIENT_SAMPLES",
            "INCONCLUSIVE",
        ):
            return (
                InvariantCheckResult(
                    invariant_id=inv.invariant_id,
                    name=inv.name,
                    status="INCONCLUSIVE",
                    severity=inv.severity,
                    root_causes=["SAMPLING_INCONCLUSIVE"],
                    summary="采样期间库存仍在波动或采样次数不足，暂无法做出确定性裁决。",
                    evidence={
                        "stability_status": stability.status if stability else None,
                        "sample_count": stock_diagnosis.sample_count,
                    },
                ),
                ["请在并发波峰过后再执行一次采样诊断以确认是否收敛。"],
            )

        latest = stock_diagnosis.comparisons[-1]
        latest_redis = latest.redis_remaining_quantity
        latest_mysql = latest.mysql_remaining_quantity
        actual_remaining = issuance_audit.actual_remaining_quantity
        issuance_diff = issuance_audit.issuance_diff
        evidence = {
            "stability_status": stability.status,
            "latest_mysql_remaining": latest_mysql,
            "latest_redis_remaining": latest_redis,
            "actual_remaining_from_ledger": actual_remaining,
            "issuance_diff": issuance_diff,
        }

        if stability.status == "PERSISTENT_REDIS_KEY_MISSING":
            return (
                InvariantCheckResult(
                    invariant_id=inv.invariant_id,
                    name=inv.name,
                    status="FAIL",
                    severity=inv.severity,
                    root_causes=["REDIS_KEY_MISSING"],
                    summary="Redis 库存 Key 持续缺失，所有领券请求将被预扣脚本拦截。",
                    evidence=evidence,
                ),
                [
                    "核查是否存在误删或过期策略导致库存 Key 丢失；人工确认 actual_remaining_from_ledger 后再重建 Redis 库存。"
                ],
            )

        if stability.status == "PERSISTENT_MISMATCH":
            cause, summary, actions = self._classify_persistent_mismatch(
                latest_redis=latest_redis,
                actual_remaining=actual_remaining,
                issuance_diff=issuance_diff,
            )
            return (
                InvariantCheckResult(
                    invariant_id=inv.invariant_id,
                    name=inv.name,
                    status="FAIL",
                    severity=inv.severity,
                    root_causes=[cause],
                    summary=summary,
                    evidence=evidence,
                ),
                actions,
            )

        if (
            actual_remaining is not None
            and latest_redis is not None
            and latest_redis != actual_remaining
        ):
            cause, summary, actions = self._classify_persistent_mismatch(
                latest_redis=latest_redis,
                actual_remaining=actual_remaining,
                issuance_diff=issuance_diff,
            )
            return (
                InvariantCheckResult(
                    invariant_id=inv.invariant_id,
                    name=inv.name,
                    status="FAIL",
                    severity=inv.severity,
                    root_causes=[cause],
                    summary=f"虽然 Redis 与模板表暂一致，但与明细账目推算余量不一致：{summary}",
                    evidence=evidence,
                ),
                actions,
            )

        return (
            InvariantCheckResult(
                invariant_id=inv.invariant_id,
                name=inv.name,
                status="PASS",
                severity=inv.severity,
                summary="Redis 剩余库存与 MySQL 账目及明细核对一致。",
                evidence=evidence,
            ),
            [],
        )

    @staticmethod
    def _classify_persistent_mismatch(
        latest_redis: int | None,
        actual_remaining: int | None,
        issuance_diff: int | None,
    ) -> tuple[str, str, list[str]]:
        if latest_redis is None or actual_remaining is None:
            return (
                "CACHE_DB_MULTI_FACTOR_DRIFT",
                "缺少有效缓存或明细余量字段，无法进一步细分漂移方向。",
                ["人工核对 Redis 库存键与 MySQL 明细表记录。"],
            )

        if issuance_diff == 0 and latest_redis < actual_remaining:
            return (
                "REDIS_PRE_DEDUCT_LEAK",
                f"模板计数与明细表完全一致（真实剩余 {actual_remaining}），"
                f"但 Redis 仅剩 {latest_redis}，判定为 Redis 预扣后未正确回滚补偿导致的库存泄漏。",
                [
                    "排查 Java 领券逻辑在非 DuplicateKeyException 异常下是否遗漏 Redis INCR 回滚；",
                    f"经人工核验后，可将 Redis 库存安全对齐至真实剩余 {actual_remaining}。",
                ],
            )

        if issuance_diff != 0 and latest_redis == actual_remaining:
            return (
                "DB_ISSUED_COUNTER_DRIFT",
                f"Redis 剩余 ({latest_redis}) 与 user_coupon 明细推算剩余 ({actual_remaining}) 一致，"
                "实际问题为 coupon_template.issued_quantity 未同步更新。",
                [
                    "严禁将 Redis 调回模板表显示的剩余量，否则会直接导致超发！",
                    "请人工核对后修正 coupon_template.issued_quantity 使其等于 user_coupon 实际行数。",
                ],
            )

        if latest_redis > actual_remaining:
            return (
                "REDIS_OVER_ALLOCATED_RISK",
                f"Redis 剩余 ({latest_redis}) 大于明细推算真实剩余 ({actual_remaining})，存在直接超发高危风险！",
                [
                    "高危超发风险：立即人工核查并发扣减链路并下调 Redis 剩余库存以止血。"
                ],
            )

        return (
            "CACHE_DB_MULTI_FACTOR_DRIFT",
            f"Redis ({latest_redis})、明细余量 ({actual_remaining}) 与模板计数差值 ({issuance_diff}) 同时存在复合偏差。",
            ["存在多处账目漂移，请人工联合对账 Redis、coupon_template 与 user_coupon。"],
        )

    def _check_issuance_ledger_invariant(
        self,
        issuance_audit: CouponIssuanceAuditResult,
    ) -> tuple[InvariantCheckResult, list[str]]:
        inv = self.registry.get("INV_ISSUANCE_LEDGER_MATCH")
        evidence = {
            "template_total_quantity": issuance_audit.template_total_quantity,
            "template_issued_quantity": issuance_audit.template_issued_quantity,
            "actual_issued_count": issuance_audit.actual_issued_count,
            "issuance_diff": issuance_audit.issuance_diff,
            "actual_remaining_quantity": issuance_audit.actual_remaining_quantity,
        }

        actual_remaining = issuance_audit.actual_remaining_quantity
        issuance_diff = issuance_audit.issuance_diff

        causes: list[str] = []
        actions: list[str] = []

        if actual_remaining is not None and actual_remaining < 0:
            causes.append("COUPON_OVERSOLD")
            actions.append(
                f"明细表实际发券已超出总发行量 {abs(actual_remaining)} 张，请立即冻结模板并排查并发控制。"
            )

        if issuance_diff is not None and issuance_diff != 0:
            causes.append("DB_ISSUED_COUNTER_DRIFT")
            actions.append(
                "人工核对后修复 coupon_template.issued_quantity 与 user_coupon 行数一致。"
            )

        if causes:
            return (
                InvariantCheckResult(
                    invariant_id=inv.invariant_id,
                    name=inv.name,
                    status="FAIL",
                    severity=inv.severity,
                    root_causes=self._dedupe_preserve_order(causes),
                    summary=(
                        f"发券账目异常：template_issued={issuance_audit.template_issued_quantity}, "
                        f"actual_issued={issuance_audit.actual_issued_count}, "
                        f"actual_remaining={actual_remaining}。"
                    ),
                    evidence=evidence,
                ),
                actions,
            )

        return (
            InvariantCheckResult(
                invariant_id=inv.invariant_id,
                name=inv.name,
                status="PASS",
                severity=inv.severity,
                summary="模板已发数量与 user_coupon 实际发券行数完全一致且未超发。",
                evidence=evidence,
            ),
            [],
        )

    def _check_order_coupon_invariant(
        self,
        order_audit: OrderCouponAuditResult,
    ) -> tuple[InvariantCheckResult, list[str]]:
        inv = self.registry.get("INV_ORDER_COUPON_BINDING")
        zombie = order_audit.zombie_locked_coupons
        unlocked = order_audit.unlocked_active_order_coupons
        expired = order_audit.expired_created_orders

        evidence = {
            "zombie_locked_sample_count": len(zombie.items),
            "zombie_locked_has_more": zombie.has_more,
            "unlocked_active_sample_count": len(unlocked.items),
            "unlocked_active_has_more": unlocked.has_more,
            "expired_created_sample_count": len(expired.items),
            "expired_created_has_more": expired.has_more,
        }

        causes: list[str] = []
        actions: list[str] = []

        if zombie.items:
            causes.append("ZOMBIE_COUPON_LOCK")
            actions.append(
                "存在订单已取消或缺失但仍被锁定的僵尸优惠券，排查 OrderService.cancelOrder 事务回滚并人工释放。"
            )
        if unlocked.items:
            causes.append("UNLOCKED_ACTIVE_ORDER_COUPON")
            actions.append(
                "存在有效订单关联但券状态未锁定的异常记录，排查下单状态更新并发安全性。"
            )
        if expired.items:
            causes.append("EXPIRED_CREATED_ORDER_STUCK")
            actions.append(
                "存在已过期的 CREATED 订单未及时关单，检查 Java OrderTimeoutTask 定时任务运行状况。"
            )

        if causes:
            return (
                InvariantCheckResult(
                    invariant_id=inv.invariant_id,
                    name=inv.name,
                    status="FAIL",
                    severity=inv.severity,
                    root_causes=causes,
                    summary="检测到券与订单跨表状态异常。",
                    evidence=evidence,
                ),
                actions,
            )

        return (
            InvariantCheckResult(
                invariant_id=inv.invariant_id,
                name=inv.name,
                status="PASS",
                severity=inv.severity,
                summary="未发现僵尸占用券、有效单未锁券或超时未关订单。",
                evidence=evidence,
            ),
            [],
        )

    @staticmethod
    def _rollup_status(
        checks: list[InvariantCheckResult],
    ) -> VerificationOverallStatus:
        statuses = {check.status for check in checks}
        if "FAIL" in statuses:
            return "FAIL"
        if "INCONCLUSIVE" in statuses:
            return "INCONCLUSIVE"
        return "PASS"

    @staticmethod
    def _dedupe_preserve_order(items) -> list[str]:
        seen: set[str] = set()
        result: list[str] = []
        for item in items:
            if item not in seen:
                seen.add(item)
                result.append(item)
        return result
