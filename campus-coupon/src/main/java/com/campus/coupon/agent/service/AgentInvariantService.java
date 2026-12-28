package com.campus.coupon.agent.service;

import com.campus.coupon.agent.dto.response.AgentInvariantVerifyResponse;
import com.campus.coupon.agent.dto.response.AgentInvariantVerifyResponse.InvariantCheckItem;
import com.campus.coupon.agent.dto.response.AgentInvariantVerifyResponse.IssuanceSummary;
import com.campus.coupon.agent.dto.response.AgentInvariantVerifyResponse.OrderSummary;
import com.campus.coupon.agent.dto.response.AgentInvariantVerifyResponse.SampleDetail;
import com.campus.coupon.agent.dto.response.AgentInvariantVerifyResponse.StabilitySummary;
import com.campus.coupon.agent.dto.response.AgentIssuanceAuditResponse;
import com.campus.coupon.agent.dto.response.AgentOrderAuditResponse;
import com.campus.coupon.agent.dto.response.AgentStockSnapshotResponse;
import com.campus.coupon.agent.security.AgentApiException;
import com.campus.coupon.common.TraceIdFilter;
import com.campus.coupon.template.entity.CouponTemplate;
import lombok.RequiredArgsConstructor;
import org.slf4j.MDC;
import org.springframework.http.HttpStatus;
import org.springframework.stereotype.Service;

import java.time.Instant;
import java.time.temporal.ChronoUnit;
import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Map;
import java.util.Set;
import java.util.UUID;

/**
 * Deterministic invariant verification service (REQ-103 / ADR-003 / ADR-004).
 * Zero LLM calls and zero business writes.
 */
@Service
@RequiredArgsConstructor
public class AgentInvariantService {
    public static final String INV_STOCK = "STOCK_CONSISTENCY";
    public static final String INV_ISSUANCE = "ISSUANCE_CONSISTENCY";
    public static final String INV_ORDER = "ORDER_COUPON_BINDING";

    public static final String STATUS_PASS = "PASS";
    public static final String STATUS_FAIL = "FAIL";
    public static final String STATUS_INCONCLUSIVE = "INCONCLUSIVE";

    public static final String STAB_CONSISTENT = "CONSISTENT";
    public static final String STAB_CONVERGED = "CONVERGED";
    public static final String STAB_PERSISTENT_MISMATCH = "PERSISTENT_MISMATCH";
    public static final String STAB_PERSISTENT_MISSING = "PERSISTENT_REDIS_KEY_MISSING";
    public static final String STAB_PERSISTENT_INVALID = "PERSISTENT_REDIS_INVALID";
    public static final String STAB_PERSISTENT_NEGATIVE = "PERSISTENT_REDIS_NEGATIVE";
    public static final String STAB_PERSISTENT_ERROR = "PERSISTENT_REDIS_ERROR";
    public static final String STAB_INSUFFICIENT = "INSUFFICIENT_SAMPLES";
    public static final String STAB_INCONCLUSIVE = "INCONCLUSIVE";

    private static final int DEFAULT_AUDIT_SAMPLE_LIMIT = 20;

    private final AgentStockService agentStockService;
    private final AgentAuditService agentAuditService;

    public AgentInvariantVerifyResponse verify(String templateNo, int samples, int intervalMs) {
        if (samples < 1 || samples > 5) {
            throw new AgentApiException(HttpStatus.BAD_REQUEST, "INVALID_PARAMETER", "samples 必须在 [1, 5] 范围内");
        }
        if (intervalMs < 0 || intervalMs > 3000) {
            throw new AgentApiException(HttpStatus.BAD_REQUEST, "INVALID_PARAMETER", "intervalMs 必须在 [0, 3000] 范围内");
        }

        CouponTemplate template = agentStockService.findTemplateOrThrow(templateNo);
        List<SampleDetail> sampleDetails = new ArrayList<>(samples);
        AgentStockSnapshotResponse latestSnapshot = null;

        for (int i = 0; i < samples; i++) {
            if (i > 0 && intervalMs > 0) {
                sleepInterval(intervalMs);
            }
            AgentStockSnapshotResponse snapshot = agentStockService.getStockSnapshot(template);
            latestSnapshot = snapshot;
            sampleDetails.add(toSampleDetail(i + 1, snapshot));
        }

        StabilitySummary stability = evaluateStability(samples, sampleDetails);
        AgentIssuanceAuditResponse issuanceAudit = agentAuditService.auditIssuance(template, 1, DEFAULT_AUDIT_SAMPLE_LIMIT);
        AgentOrderAuditResponse orderAudit = agentAuditService.auditOrders(template, DEFAULT_AUDIT_SAMPLE_LIMIT);

        IssuanceSummary issuanceSummary = new IssuanceSummary(
                issuanceAudit.getTemplateTotalQuantity(),
                issuanceAudit.getTemplateIssuedQuantity(),
                issuanceAudit.getActualIssuedCount(),
                issuanceAudit.getActualRemaining(),
                issuanceAudit.getIssuanceDiff(),
                issuanceAudit.getIsOversold()
        );
        OrderSummary orderSummary = new OrderSummary(
                orderAudit.getStatus(),
                orderAudit.getZombieLockedCoupons().getCount(),
                orderAudit.getUnlockedActiveOrderCoupons().getCount(),
                orderAudit.getPaidNotRedeemedCoupons().getCount(),
                orderAudit.getRedeemedWithoutPaidOrder().getCount(),
                orderAudit.getDuplicateBoundCoupons().getCount(),
                orderAudit.getUserMismatchItems().getCount(),
                orderAudit.getExpiredCreatedOrders().getCount()
        );

        InvariantCheckItem stockCheck = evaluateStockCheck(stability, latestSnapshot);
        InvariantCheckItem issuanceCheck = evaluateIssuanceCheck(issuanceAudit);
        InvariantCheckItem orderCheck = evaluateOrderCheck(orderSummary);

        List<InvariantCheckItem> checks = List.of(stockCheck, issuanceCheck, orderCheck);
        List<String> violatedInvariants = new ArrayList<>();
        Set<String> allRootCauses = new LinkedHashSet<>();

        boolean anyFail = false;
        boolean anyInconclusive = false;
        for (InvariantCheckItem check : checks) {
            if (STATUS_FAIL.equals(check.getStatus())) {
                anyFail = true;
                violatedInvariants.add(check.getInvariantId());
            } else if (STATUS_INCONCLUSIVE.equals(check.getStatus())) {
                anyInconclusive = true;
            }
            allRootCauses.addAll(check.getRootCauseCodes());
        }

        String overallStatus = anyFail ? STATUS_FAIL : (anyInconclusive ? STATUS_INCONCLUSIVE : STATUS_PASS);
        List<String> rootCauseCodes = new ArrayList<>(allRootCauses);
        List<String> suggestedActions = buildSuggestedActions(rootCauseCodes, latestSnapshot);

        String traceId = MDC.get(TraceIdFilter.MDC_TRACE_ID_KEY);
        if (traceId == null || traceId.isBlank()) {
            traceId = UUID.randomUUID().toString().replace("-", "").substring(0, 16);
        }

        return new AgentInvariantVerifyResponse(
                "ver_" + UUID.randomUUID().toString().replace("-", "").substring(0, 8),
                template.getTemplateNo(),
                traceId,
                overallStatus,
                violatedInvariants,
                rootCauseCodes,
                stability,
                sampleDetails,
                issuanceSummary,
                orderSummary,
                checks,
                suggestedActions,
                Instant.now().truncatedTo(ChronoUnit.SECONDS).toString()
        );
    }

    private SampleDetail toSampleDetail(int sampleIndex, AgentStockSnapshotResponse snapshot) {
        String redisStatus = snapshot.getRedis().getStatus();
        Integer redisRemaining = snapshot.getRedis().getRemainingQuantity();
        Integer dbCounterRemaining = snapshot.getMysql().getDbCounterRemaining();
        Integer actualRemaining = snapshot.getMysql().getActualRemaining();

        String comparisonStatus;
        Integer difference = null;
        if (AgentStockService.REDIS_PRESENT.equals(redisStatus) && redisRemaining != null) {
            difference = redisRemaining - actualRemaining;
            comparisonStatus = difference == 0 ? "MATCH" : "MISMATCH";
        } else {
            comparisonStatus = redisStatus;
        }

        return new SampleDetail(
                sampleIndex,
                snapshot.getCollectedAt(),
                redisStatus,
                redisRemaining,
                dbCounterRemaining,
                actualRemaining,
                comparisonStatus,
                difference
        );
    }

    private StabilitySummary evaluateStability(int requestedSamples, List<SampleDetail> samples) {
        int matchCount = 0;
        int mismatchCount = 0;
        int missingCount = 0;
        int invalidCount = 0;
        int negativeCount = 0;
        int errorCount = 0;

        for (SampleDetail sample : samples) {
            String status = sample.getComparisonStatus();
            if ("MATCH".equals(status)) {
                matchCount++;
            } else if ("MISMATCH".equals(status)) {
                mismatchCount++;
            } else if (AgentStockService.REDIS_MISSING.equals(status)) {
                missingCount++;
            } else if (AgentStockService.REDIS_INVALID.equals(status)) {
                invalidCount++;
            } else if (AgentStockService.REDIS_NEGATIVE.equals(status)) {
                negativeCount++;
            } else if (AgentStockService.REDIS_ERROR.equals(status)) {
                errorCount++;
            }
        }

        int n = samples.size();
        String stabilityStatus;
        if (n < 3) {
            stabilityStatus = STAB_INSUFFICIENT;
        } else if (matchCount == n) {
            stabilityStatus = STAB_CONSISTENT;
        } else if (mismatchCount == n) {
            stabilityStatus = STAB_PERSISTENT_MISMATCH;
        } else if (missingCount == n) {
            stabilityStatus = STAB_PERSISTENT_MISSING;
        } else if (invalidCount == n) {
            stabilityStatus = STAB_PERSISTENT_INVALID;
        } else if (negativeCount == n) {
            stabilityStatus = STAB_PERSISTENT_NEGATIVE;
        } else if (errorCount == n) {
            stabilityStatus = STAB_PERSISTENT_ERROR;
        } else if ("MATCH".equals(samples.get(n - 1).getComparisonStatus())
                && "MATCH".equals(samples.get(n - 2).getComparisonStatus())) {
            stabilityStatus = STAB_CONVERGED;
        } else {
            stabilityStatus = STAB_INCONCLUSIVE;
        }

        return new StabilitySummary(
                stabilityStatus,
                requestedSamples,
                n,
                mismatchCount,
                missingCount,
                invalidCount,
                negativeCount,
                errorCount
        );
    }

    private InvariantCheckItem evaluateStockCheck(
            StabilitySummary stability,
            AgentStockSnapshotResponse latest
    ) {
        Integer actualRemaining = latest.getMysql().getActualRemaining();
        Integer dbCounterRemaining = latest.getMysql().getDbCounterRemaining();
        Integer redisRemaining = latest.getRedis().getRemainingQuantity();
        String redisStatus = latest.getRedis().getStatus();
        Integer diff = (redisRemaining != null) ? redisRemaining - actualRemaining : null;

        Map<String, Object> evidence = new LinkedHashMap<>();
        evidence.put("latestMysqlCounterRemaining", dbCounterRemaining);
        evidence.put("latestActualRemaining", actualRemaining);
        evidence.put("latestRedisRemaining", redisRemaining);
        evidence.put("redisStatus", redisStatus);

        String st = stability.getStatus();
        if (STAB_INSUFFICIENT.equals(st) || STAB_INCONCLUSIVE.equals(st)) {
            return new InvariantCheckItem(
                    INV_STOCK,
                    "缓存与数据库库存一致性",
                    STATUS_INCONCLUSIVE,
                    "MEDIUM",
                    List.of("SAMPLING_INCONCLUSIVE"),
                    STAB_INSUFFICIENT.equals(st)
                            ? "采样次数不足 3 次，无法作出稳定结论"
                            : "多次采样结果存在波动或混合异常，需进一步复核",
                    actualRemaining,
                    redisRemaining,
                    diff,
                    evidence
            );
        }
        if (STAB_PERSISTENT_ERROR.equals(st)) {
            return new InvariantCheckItem(
                    INV_STOCK,
                    "缓存与数据库库存一致性",
                    STATUS_INCONCLUSIVE,
                    "HIGH",
                    List.of("REDIS_READ_ERROR"),
                    "连续采样读取 Redis 失败，无法判定缓存库存一致性",
                    actualRemaining,
                    null,
                    null,
                    evidence
            );
        }
        if (STAB_PERSISTENT_MISSING.equals(st)) {
            return new InvariantCheckItem(
                    INV_STOCK,
                    "缓存与数据库库存一致性",
                    STATUS_FAIL,
                    "HIGH",
                    List.of("REDIS_KEY_MISSING"),
                    "Redis 库存键持续缺失",
                    actualRemaining,
                    null,
                    null,
                    evidence
            );
        }
        if (STAB_PERSISTENT_INVALID.equals(st)) {
            return new InvariantCheckItem(
                    INV_STOCK,
                    "缓存与数据库库存一致性",
                    STATUS_FAIL,
                    "CRITICAL",
                    List.of("REDIS_VALUE_INVALID"),
                    "Redis 库存值持续为非法非整数格式",
                    actualRemaining,
                    latest.getRedis().getRawValue(),
                    null,
                    evidence
            );
        }
        if (STAB_PERSISTENT_NEGATIVE.equals(st)) {
            return new InvariantCheckItem(
                    INV_STOCK,
                    "缓存与数据库库存一致性",
                    STATUS_FAIL,
                    "CRITICAL",
                    List.of("REDIS_STOCK_NEGATIVE"),
                    "Redis 库存持续为负值，存在超扣或异常扣减风险",
                    actualRemaining,
                    latest.getRedis().getRawValue(),
                    null,
                    evidence
            );
        }
        if ((STAB_CONSISTENT.equals(st) || STAB_CONVERGED.equals(st))
                && redisRemaining != null && redisRemaining.equals(actualRemaining)) {
            return new InvariantCheckItem(
                    INV_STOCK,
                    "缓存与数据库库存一致性",
                    STATUS_PASS,
                    "LOW",
                    List.of(),
                    STAB_CONVERGED.equals(st)
                            ? "库存瞬态波动后已收敛，Redis 与真实剩余库存一致"
                            : "Redis 与真实剩余库存持续一致",
                    actualRemaining,
                    redisRemaining,
                    0,
                    evidence
            );
        }

        // PERSISTENT_MISMATCH or CONSISTENT/CONVERGED with latestRedis != actualRemaining
        List<String> causes = classifyMismatchRootCauses(dbCounterRemaining, actualRemaining, redisRemaining);
        String severity = causes.contains("REDIS_OVER_ALLOCATED_RISK") ? "CRITICAL" : "HIGH";
        String summary;
        if (causes.contains("REDIS_PRE_DEDUCT_LEAK")) {
            var gap = agentStockService.inspectGap(latest.getTemplateNo(), redisRemaining, actualRemaining);
            evidence.put("pendingReservations", gap.pending());
            if (gap.binding() == null) {
                return new InvariantCheckItem(INV_STOCK, "缓存与数据库库存一致性", STATUS_INCONCLUSIVE,
                        "HIGH", List.of("SAMPLING_INCONCLUSIVE"),
                        gap.pending() > 0 ? "存在未结预扣，待消费及核账后复查，禁止回补"
                                : "在途索引不可核验或库存已变化，禁止回补",
                        actualRemaining, redisRemaining, diff, evidence);
            }
            summary = String.format("模板计数与明细一致（真实剩余 %d），Redis 持续偏低为 %d", actualRemaining, redisRemaining);
        } else if (causes.contains("REDIS_OVER_ALLOCATED_RISK")) {
            summary = String.format("Redis 剩余 %d 高于真实剩余 %d，存在超发/超卖风险", redisRemaining, actualRemaining);
        } else if (causes.contains("DB_ISSUED_COUNTER_DRIFT")) {
            summary = String.format("模板计数剩余 %d 与真实剩余 %d 不一致（Redis=%s）", dbCounterRemaining, actualRemaining, redisRemaining);
        } else {
            summary = String.format("Redis(%s)、模板计数剩余(%d)与真实剩余(%d)存在多因子漂移", redisRemaining, dbCounterRemaining, actualRemaining);
        }
        return new InvariantCheckItem(
                INV_STOCK,
                "缓存与数据库库存一致性",
                STATUS_FAIL,
                severity,
                causes,
                summary,
                actualRemaining,
                redisRemaining,
                diff,
                evidence
        );
    }

    private List<String> classifyMismatchRootCauses(
            Integer dbCounterRemaining,
            Integer actualRemaining,
            Integer redisRemaining
    ) {
        if (redisRemaining == null) {
            return List.of("CACHE_DB_MULTI_FACTOR_DRIFT");
        }
        boolean counterMatchesActual = dbCounterRemaining.equals(actualRemaining);
        // Priority 1 (ADR-003 / M1-REV-001): Redis above authoritative actualRemaining is always CRITICAL over-allocation risk.
        if (redisRemaining > actualRemaining) {
            if (!counterMatchesActual) {
                return List.of("REDIS_OVER_ALLOCATED_RISK", "DB_ISSUED_COUNTER_DRIFT");
            }
            return List.of("REDIS_OVER_ALLOCATED_RISK");
        }
        // Priority 2: counter consistent with detail rows, Redis strictly lower -> pre-deduct leak.
        if (counterMatchesActual && redisRemaining < actualRemaining) {
            return List.of("REDIS_PRE_DEDUCT_LEAK");
        }
        // Priority 3: only counter drifted while Redis matches authoritative actualRemaining.
        if (!counterMatchesActual && redisRemaining.equals(actualRemaining)) {
            return List.of("DB_ISSUED_COUNTER_DRIFT");
        }
        return List.of("CACHE_DB_MULTI_FACTOR_DRIFT");
    }

    private InvariantCheckItem evaluateIssuanceCheck(AgentIssuanceAuditResponse audit) {
        List<String> causes = new ArrayList<>();
        if (Boolean.TRUE.equals(audit.getIsOversold())) {
            causes.add("COUPON_OVERSOLD");
        }
        if (audit.getIssuanceDiff() != 0) {
            causes.add("DB_ISSUED_COUNTER_DRIFT");
        }
        if (audit.getOtherStatusCount() > 0) {
            causes.add("UNEXPECTED_COUPON_STATUS");
        }
        if (audit.getDuplicateUserTemplateGroups() > 0) {
            causes.add("DUPLICATE_USER_TEMPLATE");
        }

        Map<String, Object> evidence = new LinkedHashMap<>();
        evidence.put("templateTotalQuantity", audit.getTemplateTotalQuantity());
        evidence.put("templateIssuedQuantity", audit.getTemplateIssuedQuantity());
        evidence.put("actualIssuedCount", audit.getActualIssuedCount());
        evidence.put("actualRemaining", audit.getActualRemaining());
        evidence.put("otherStatusCount", audit.getOtherStatusCount());
        evidence.put("duplicateUserTemplateGroups", audit.getDuplicateUserTemplateGroups());

        if (causes.isEmpty()) {
            return new InvariantCheckItem(
                    INV_ISSUANCE,
                    "发券计数与明细一致性",
                    STATUS_PASS,
                    "LOW",
                    List.of(),
                    "发券计数器与 user_coupon 明细完全一致",
                    audit.getActualIssuedCount(),
                    audit.getTemplateIssuedQuantity(),
                    0,
                    evidence
            );
        }
        String severity = causes.contains("COUPON_OVERSOLD") ? "CRITICAL" : "HIGH";
        return new InvariantCheckItem(
                INV_ISSUANCE,
                "发券计数与明细一致性",
                STATUS_FAIL,
                severity,
                causes,
                String.format("发券账目异常：actualIssued=%d, templateIssued=%d, total=%d",
                        audit.getActualIssuedCount(), audit.getTemplateIssuedQuantity(), audit.getTemplateTotalQuantity()),
                audit.getActualIssuedCount(),
                audit.getTemplateIssuedQuantity(),
                audit.getIssuanceDiff(),
                evidence
        );
    }

    private InvariantCheckItem evaluateOrderCheck(OrderSummary summary) {
        List<String> causes = new ArrayList<>();
        if (summary.getZombieLockedCount() > 0) {
            causes.add("ZOMBIE_COUPON_LOCK");
        }
        if (summary.getUnlockedActiveCount() > 0) {
            causes.add("UNLOCKED_ACTIVE_ORDER_COUPON");
        }
        if (summary.getPaidNotRedeemedCount() > 0) {
            causes.add("PAID_ORDER_COUPON_NOT_REDEEMED");
        }
        if (summary.getRedeemedWithoutPaidOrderCount() > 0) {
            causes.add("REDEEMED_COUPON_INVALID_ORDER");
        }
        if (summary.getDuplicateBoundCount() > 0) {
            causes.add("DUPLICATE_COUPON_ORDER_BINDING");
        }
        if (summary.getUserMismatchCount() > 0) {
            causes.add("ORDER_COUPON_USER_MISMATCH");
        }
        if (summary.getExpiredCreatedCount() > 0) {
            causes.add("EXPIRED_CREATED_ORDER_STUCK");
        }

        int totalIssues = summary.getZombieLockedCount()
                + summary.getUnlockedActiveCount()
                + summary.getPaidNotRedeemedCount()
                + summary.getRedeemedWithoutPaidOrderCount()
                + summary.getDuplicateBoundCount()
                + summary.getUserMismatchCount()
                + summary.getExpiredCreatedCount();

        Map<String, Object> evidence = new LinkedHashMap<>();
        evidence.put("zombieLockedCount", summary.getZombieLockedCount());
        evidence.put("unlockedActiveCount", summary.getUnlockedActiveCount());
        evidence.put("paidNotRedeemedCount", summary.getPaidNotRedeemedCount());
        evidence.put("redeemedWithoutPaidOrderCount", summary.getRedeemedWithoutPaidOrderCount());
        evidence.put("duplicateBoundCount", summary.getDuplicateBoundCount());
        evidence.put("userMismatchCount", summary.getUserMismatchCount());
        evidence.put("expiredCreatedCount", summary.getExpiredCreatedCount());

        if (causes.isEmpty()) {
            return new InvariantCheckItem(
                    INV_ORDER,
                    "订单与优惠券三态绑定一致性",
                    STATUS_PASS,
                    "LOW",
                    List.of(),
                    "订单与优惠券三态绑定关系一致",
                    0,
                    0,
                    0,
                    evidence
            );
        }
        return new InvariantCheckItem(
                INV_ORDER,
                "订单与优惠券三态绑定一致性",
                STATUS_FAIL,
                "HIGH",
                causes,
                String.format("检出 %d 项订单与优惠券绑定异常", totalIssues),
                0,
                totalIssues,
                totalIssues,
                evidence
        );
    }

    private List<String> buildSuggestedActions(
            List<String> rootCauseCodes,
            AgentStockSnapshotResponse latest
    ) {
        List<String> actions = new ArrayList<>();
        Integer redisRemaining = latest.getRedis().getRemainingQuantity();
        Integer actualRemaining = latest.getMysql().getActualRemaining();
        Integer dbCounterRemaining = latest.getMysql().getDbCounterRemaining();

        if (rootCauseCodes.contains("DB_ISSUED_COUNTER_DRIFT")
                && redisRemaining != null && redisRemaining.equals(actualRemaining)) {
            actions.add("严禁调高 Redis：当前 Redis 已与真实剩余库存一致，问题在 coupon_template.issued_quantity 计数漂移，需人工核查并校准数据库计数");
        } else if (rootCauseCodes.contains("REDIS_PRE_DEDUCT_LEAK")
                && dbCounterRemaining.equals(actualRemaining)) {
            actions.add(String.format("经人工核查 RabbitMQ 消费平稳与低峰窗口后，按 Runbook 将 Redis 对齐至 %d", actualRemaining));
        }

        if (rootCauseCodes.contains("REDIS_OVER_ALLOCATED_RISK") || rootCauseCodes.contains("COUPON_OVERSOLD")) {
            actions.add("高危：严禁调高 Redis，立即人工排查超发/超卖原因并评估活动停用止血");
        }
        if (rootCauseCodes.contains("REDIS_KEY_MISSING")) {
            actions.add(String.format("先确认 MQ 无积压与计数一致后，按 Runbook 核实是否补回 Redis 键（真实剩余 %d）", actualRemaining));
        }
        if (rootCauseCodes.contains("REDIS_VALUE_INVALID") || rootCauseCodes.contains("REDIS_STOCK_NEGATIVE")) {
            actions.add("立即人工排查异常 Redis 写入来源，确认无并发写入后按 Runbook 处置");
        }
        if (rootCauseCodes.contains("REDIS_READ_ERROR")) {
            actions.add("排查 Redis 连接与健康状态后重新执行验证");
        }
        if (rootCauseCodes.contains("SAMPLING_INCONCLUSIVE")) {
            actions.add("使用 samples>=3 重新采样确认稳定性后再做人工决策");
        }
        if (rootCauseCodes.contains("PAID_ORDER_COUPON_NOT_REDEEMED")
                || rootCauseCodes.contains("ZOMBIE_COUPON_LOCK")
                || rootCauseCodes.contains("UNLOCKED_ACTIVE_ORDER_COUPON")
                || rootCauseCodes.contains("REDEEMED_COUPON_INVALID_ORDER")
                || rootCauseCodes.contains("DUPLICATE_COUPON_ORDER_BINDING")
                || rootCauseCodes.contains("ORDER_COUPON_USER_MISMATCH")
                || rootCauseCodes.contains("EXPIRED_CREATED_ORDER_STUCK")) {
            actions.add("调用订单审计明细接口定位异常订单与券号，按人工工单流程核实修复");
        }
        return actions;
    }

    protected void sleepInterval(long intervalMs) {
        try {
            Thread.sleep(intervalMs);
        } catch (InterruptedException e) {
            Thread.currentThread().interrupt();
            throw new AgentApiException(HttpStatus.INTERNAL_SERVER_ERROR, "SAMPLING_INTERRUPTED", "采样等待被中断");
        }
    }
}
