package com.campus.coupon.agent.service;

import com.campus.coupon.agent.dto.response.AgentIssuanceAuditResponse;
import com.campus.coupon.agent.dto.response.AgentIssuanceAuditResponse.AnomalyItem;
import com.campus.coupon.agent.dto.response.AgentOrderAuditResponse;
import com.campus.coupon.agent.dto.response.AgentOrderAuditResponse.AnomalyBucket;
import com.campus.coupon.agent.dto.response.AgentOrderAuditResponse.DuplicateBoundCouponItem;
import com.campus.coupon.agent.dto.response.AgentOrderAuditResponse.ExpiredCreatedOrderItem;
import com.campus.coupon.agent.dto.response.AgentOrderAuditResponse.PaidNotRedeemedCouponItem;
import com.campus.coupon.agent.dto.response.AgentOrderAuditResponse.RedeemedWithoutPaidOrderItem;
import com.campus.coupon.agent.dto.response.AgentOrderAuditResponse.UnlockedActiveOrderCouponItem;
import com.campus.coupon.agent.dto.response.AgentOrderAuditResponse.UserMismatchItem;
import com.campus.coupon.agent.dto.response.AgentOrderAuditResponse.ZombieLockedCouponItem;
import com.campus.coupon.agent.security.AgentApiException;
import com.campus.coupon.coupon.mapper.UserCouponMapper;
import com.campus.coupon.order.mapper.OrderMapper;
import com.campus.coupon.template.entity.CouponTemplate;
import lombok.RequiredArgsConstructor;
import org.springframework.http.HttpStatus;
import org.springframework.stereotype.Service;

import java.sql.Timestamp;
import java.time.Instant;
import java.time.LocalDateTime;
import java.time.ZoneOffset;
import java.time.temporal.ChronoUnit;
import java.util.Arrays;
import java.util.Collections;
import java.util.List;
import java.util.Map;
import java.util.function.Function;

/**
 * Read-only issuance and 3-state order-coupon binding audit service (REQ-104, REQ-105).
 */
@Service
@RequiredArgsConstructor
public class AgentAuditService {
    public static final String STATUS_CONSISTENT = "CONSISTENT";
    public static final String STATUS_ANOMALY_DETECTED = "ANOMALY_DETECTED";

    private final AgentStockService agentStockService;
    private final UserCouponMapper userCouponMapper;
    private final OrderMapper orderMapper;

    public AgentIssuanceAuditResponse auditIssuance(String templateNo, int page, int pageSize) {
        if (page < 1) {
            throw new AgentApiException(HttpStatus.BAD_REQUEST, "INVALID_PARAMETER", "page 必须 >= 1");
        }
        if (pageSize < 1 || pageSize > 100) {
            throw new AgentApiException(HttpStatus.BAD_REQUEST, "INVALID_PARAMETER", "pageSize 必须在 [1, 100] 范围内");
        }
        CouponTemplate template = agentStockService.findTemplateOrThrow(templateNo);
        return auditIssuance(template, page, pageSize);
    }

    public AgentIssuanceAuditResponse auditIssuance(CouponTemplate template, int page, int pageSize) {
        Long templateId = template.getId();
        List<Map<String, Object>> statusRows = safeList(userCouponMapper.countByStatus(templateId));

        int unusedCount = 0;
        int lockedCount = 0;
        int redeemedCount = 0;
        int otherStatusCount = 0;
        for (Map<String, Object> row : statusRows) {
            Integer status = toInteger(getIgnoreCase(row, "status"));
            int count = toInt(getIgnoreCase(row, "cnt"));
            if (Integer.valueOf(0).equals(status)) {
                unusedCount += count;
            } else if (Integer.valueOf(1).equals(status)) {
                lockedCount += count;
            } else if (Integer.valueOf(2).equals(status)) {
                redeemedCount += count;
            } else {
                otherStatusCount += count;
            }
        }

        int actualIssuedCount = unusedCount + lockedCount + redeemedCount + otherStatusCount;
        int totalQuantity = template.getTotalQuantity();
        int issuedQuantity = template.getIssuedQuantity();
        int issuanceDiff = actualIssuedCount - issuedQuantity;
        int actualRemaining = totalQuantity - actualIssuedCount;
        boolean isOversold = actualIssuedCount > totalQuantity;

        int duplicateGroups = toInt(userCouponMapper.countDuplicateUserTemplateGroups(templateId));
        int totalAnomalies = toInt(userCouponMapper.countIssuanceAnomalies(templateId));
        long offset = (long) (page - 1) * pageSize;

        List<AnomalyItem> anomalyItems = totalAnomalies == 0 || offset >= totalAnomalies
                ? Collections.emptyList()
                : safeList(userCouponMapper.listIssuanceAnomalies(templateId, pageSize, Math.toIntExact(offset)))
                        .stream()
                        .map(this::toIssuanceAnomalyItem)
                        .toList();
        boolean hasMore = offset + anomalyItems.size() < totalAnomalies;

        boolean consistent = issuanceDiff == 0
                && !isOversold
                && otherStatusCount == 0
                && duplicateGroups == 0
                && totalAnomalies == 0;

        return new AgentIssuanceAuditResponse(
                template.getTemplateNo(),
                consistent ? STATUS_CONSISTENT : STATUS_ANOMALY_DETECTED,
                totalQuantity,
                issuedQuantity,
                actualIssuedCount,
                unusedCount,
                lockedCount,
                redeemedCount,
                otherStatusCount,
                issuanceDiff,
                actualRemaining,
                isOversold,
                duplicateGroups,
                page,
                pageSize,
                totalAnomalies,
                hasMore,
                anomalyItems,
                nowUtcString()
        );
    }

    public AgentOrderAuditResponse auditOrders(String templateNo, int sampleLimit) {
        if (sampleLimit < 1 || sampleLimit > 50) {
            throw new AgentApiException(HttpStatus.BAD_REQUEST, "INVALID_PARAMETER", "sampleLimit 必须在 [1, 50] 范围内");
        }
        CouponTemplate template = agentStockService.findTemplateOrThrow(templateNo);
        return auditOrders(template, sampleLimit);
    }

    public AgentOrderAuditResponse auditOrders(CouponTemplate template, int sampleLimit) {
        Long templateId = template.getId();
        LocalDateTime nowUtc = LocalDateTime.now(ZoneOffset.UTC);
        int fetchLimit = sampleLimit + 1;

        AnomalyBucket<ZombieLockedCouponItem> zombieLocked = buildBucket(
                toInt(userCouponMapper.countZombieLockedCoupons(templateId)),
                safeList(userCouponMapper.listZombieLockedCoupons(templateId, fetchLimit)),
                sampleLimit,
                row -> new ZombieLockedCouponItem(
                        toStr(getIgnoreCase(row, "couponNo")),
                        toStr(getIgnoreCase(row, "orderNo")),
                        toStr(getIgnoreCase(row, "orderStatus"))
                )
        );

        AnomalyBucket<UnlockedActiveOrderCouponItem> unlockedActive = buildBucket(
                toInt(orderMapper.countUnlockedActiveOrderCoupons(templateId)),
                safeList(orderMapper.listUnlockedActiveOrderCoupons(templateId, fetchLimit)),
                sampleLimit,
                row -> new UnlockedActiveOrderCouponItem(
                        toStr(getIgnoreCase(row, "orderNo")),
                        toStr(getIgnoreCase(row, "couponNo")),
                        toStr(getIgnoreCase(row, "orderStatus")),
                        toInteger(getIgnoreCase(row, "couponStatus")),
                        toStr(getIgnoreCase(row, "couponOrderNo"))
                )
        );

        AnomalyBucket<PaidNotRedeemedCouponItem> paidNotRedeemed = buildBucket(
                toInt(orderMapper.countPaidNotRedeemedCoupons(templateId)),
                safeList(orderMapper.listPaidNotRedeemedCoupons(templateId, fetchLimit)),
                sampleLimit,
                row -> new PaidNotRedeemedCouponItem(
                        toStr(getIgnoreCase(row, "orderNo")),
                        toStr(getIgnoreCase(row, "couponNo")),
                        toInteger(getIgnoreCase(row, "couponStatus")),
                        toUtcIso(getIgnoreCase(row, "paidAt"))
                )
        );

        AnomalyBucket<RedeemedWithoutPaidOrderItem> redeemedWithoutPaid = buildBucket(
                toInt(userCouponMapper.countRedeemedWithoutPaidOrder(templateId)),
                safeList(userCouponMapper.listRedeemedWithoutPaidOrder(templateId, fetchLimit)),
                sampleLimit,
                row -> new RedeemedWithoutPaidOrderItem(
                        toStr(getIgnoreCase(row, "couponNo")),
                        toStr(getIgnoreCase(row, "orderNo")),
                        toStr(getIgnoreCase(row, "orderStatus"))
                )
        );

        AnomalyBucket<DuplicateBoundCouponItem> duplicateBound = buildBucket(
                toInt(orderMapper.countDuplicateBoundCoupons(templateId)),
                safeList(orderMapper.listDuplicateBoundCoupons(templateId, fetchLimit)),
                sampleLimit,
                row -> new DuplicateBoundCouponItem(
                        toStr(getIgnoreCase(row, "couponNo")),
                        toInt(getIgnoreCase(row, "orderCount")),
                        parseCsvList(toStr(getIgnoreCase(row, "sampleOrderNos")))
                )
        );

        AnomalyBucket<UserMismatchItem> userMismatch = buildBucket(
                toInt(orderMapper.countUserMismatchItems(templateId)),
                safeList(orderMapper.listUserMismatchItems(templateId, fetchLimit)),
                sampleLimit,
                row -> new UserMismatchItem(
                        toStr(getIgnoreCase(row, "orderNo")),
                        toStr(getIgnoreCase(row, "couponNo")),
                        toLong(getIgnoreCase(row, "orderUserId")),
                        toLong(getIgnoreCase(row, "couponUserId"))
                )
        );

        AnomalyBucket<ExpiredCreatedOrderItem> expiredCreated = buildBucket(
                toInt(orderMapper.countExpiredCreatedOrders(templateId, nowUtc)),
                safeList(orderMapper.listExpiredCreatedOrders(templateId, nowUtc, fetchLimit)),
                sampleLimit,
                row -> new ExpiredCreatedOrderItem(
                        toStr(getIgnoreCase(row, "orderNo")),
                        toStr(getIgnoreCase(row, "couponNo")),
                        toUtcIso(getIgnoreCase(row, "expireTime"))
                )
        );

        boolean hasAnomaly = zombieLocked.getCount() > 0
                || unlockedActive.getCount() > 0
                || paidNotRedeemed.getCount() > 0
                || redeemedWithoutPaid.getCount() > 0
                || duplicateBound.getCount() > 0
                || userMismatch.getCount() > 0
                || expiredCreated.getCount() > 0;

        return new AgentOrderAuditResponse(
                template.getTemplateNo(),
                hasAnomaly ? STATUS_ANOMALY_DETECTED : STATUS_CONSISTENT,
                zombieLocked,
                unlockedActive,
                paidNotRedeemed,
                redeemedWithoutPaid,
                duplicateBound,
                userMismatch,
                expiredCreated,
                nowUtcString()
        );
    }

    private <T> AnomalyBucket<T> buildBucket(
            int totalCount,
            List<Map<String, Object>> fetchedRows,
            int sampleLimit,
            Function<Map<String, Object>, T> mapper
    ) {
        boolean hasMore = fetchedRows.size() > sampleLimit || totalCount > sampleLimit;
        List<T> items = fetchedRows.stream()
                .limit(sampleLimit)
                .map(mapper)
                .toList();
        int effectiveCount = Math.max(totalCount, fetchedRows.size());
        return new AnomalyBucket<>(effectiveCount, hasMore, items);
    }

    private AnomalyItem toIssuanceAnomalyItem(Map<String, Object> row) {
        return new AnomalyItem(
                toStr(getIgnoreCase(row, "coupon_no")),
                toLong(getIgnoreCase(row, "user_id")),
                toInteger(getIgnoreCase(row, "status")),
                toStr(getIgnoreCase(row, "order_no")),
                toUtcIso(getIgnoreCase(row, "received_time")),
                toStr(getIgnoreCase(row, "anomaly_reason"))
        );
    }

    private List<Map<String, Object>> safeList(List<Map<String, Object>> rows) {
        return rows == null ? Collections.emptyList() : rows;
    }

    private Object getIgnoreCase(Map<String, Object> row, String key) {
        if (row == null) {
            return null;
        }
        if (row.containsKey(key)) {
            return row.get(key);
        }
        for (Map.Entry<String, Object> entry : row.entrySet()) {
            if (entry.getKey() != null && entry.getKey().equalsIgnoreCase(key)) {
                return entry.getValue();
            }
        }
        return null;
    }

    private int toInt(Object val) {
        return val instanceof Number num ? num.intValue() : 0;
    }

    private Integer toInteger(Object val) {
        return val instanceof Number num ? num.intValue() : null;
    }

    private Long toLong(Object val) {
        return val instanceof Number num ? num.longValue() : null;
    }

    private String toStr(Object val) {
        return val == null ? null : String.valueOf(val);
    }

    private List<String> parseCsvList(String raw) {
        if (raw == null || raw.isBlank()) {
            return Collections.emptyList();
        }
        return Arrays.stream(raw.split(","))
                .map(String::trim)
                .filter(s -> !s.isEmpty())
                .toList();
    }

    private String toUtcIso(Object val) {
        if (val == null) {
            return null;
        }
        if (val instanceof Timestamp ts) {
            return ts.toInstant().truncatedTo(ChronoUnit.SECONDS).toString();
        }
        if (val instanceof LocalDateTime ldt) {
            return ldt.toInstant(ZoneOffset.UTC).truncatedTo(ChronoUnit.SECONDS).toString();
        }
        if (val instanceof Instant instant) {
            return instant.truncatedTo(ChronoUnit.SECONDS).toString();
        }
        return String.valueOf(val);
    }

    private String nowUtcString() {
        return Instant.now().truncatedTo(ChronoUnit.SECONDS).toString();
    }
}
