package com.campus.coupon.agent.service;

import com.baomidou.mybatisplus.core.conditions.query.LambdaQueryWrapper;
import com.campus.coupon.agent.dto.response.AgentStockSnapshotResponse;
import com.campus.coupon.agent.dto.response.AgentStockSnapshotResponse.MySqlStock;
import com.campus.coupon.agent.dto.response.AgentStockSnapshotResponse.RedisStock;
import com.campus.coupon.agent.security.AgentApiException;
import com.campus.coupon.coupon.constant.CouponRedisKeys;
import com.campus.coupon.coupon.entity.UserCoupon;
import com.campus.coupon.coupon.mapper.UserCouponMapper;
import com.campus.coupon.template.entity.CouponTemplate;
import com.campus.coupon.template.mapper.CouponTemplateMapper;
import lombok.RequiredArgsConstructor;
import lombok.extern.slf4j.Slf4j;
import org.springframework.data.redis.core.StringRedisTemplate;
import org.springframework.http.HttpStatus;
import org.springframework.stereotype.Service;

import java.time.Instant;
import java.util.List;
import org.springframework.core.io.ClassPathResource;
import org.springframework.data.redis.core.script.RedisScript;
import java.time.temporal.ChronoUnit;

/**
 * Read-only stock snapshot service for Agent diagnostics (REQ-102).
 * Never mutates MySQL or Redis and never converts abnormal Redis values/errors to 0.
 */
@Slf4j
@Service
@RequiredArgsConstructor
public class AgentStockService {
    public static final String REDIS_PRESENT = "PRESENT";
    public static final String REDIS_MISSING = "MISSING";
    public static final String REDIS_INVALID = "INVALID";
    public static final String REDIS_NEGATIVE = "NEGATIVE";
    public static final String REDIS_ERROR = "ERROR";

    private final CouponTemplateMapper couponTemplateMapper;
    private final UserCouponMapper userCouponMapper;
    private final StringRedisTemplate stringRedisTemplate;

    public CouponTemplate findTemplateOrThrow(String templateNo) {
        if (templateNo == null || templateNo.isBlank()) {
            throw new AgentApiException(HttpStatus.BAD_REQUEST, "INVALID_PARAMETER", "templateNo 不能为空");
        }
        CouponTemplate template = couponTemplateMapper.selectOne(
                new LambdaQueryWrapper<CouponTemplate>()
                        .eq(CouponTemplate::getTemplateNo, templateNo)
        );
        if (template == null) {
            throw new AgentApiException(
                    HttpStatus.NOT_FOUND,
                    "TEMPLATE_NOT_FOUND",
                    "优惠券模板不存在: " + templateNo
            );
        }
        return template;
    }

    public AgentStockSnapshotResponse getStockSnapshot(String templateNo) {
        CouponTemplate template = findTemplateOrThrow(templateNo);
        return getStockSnapshot(template);
    }

    public AgentStockSnapshotResponse getStockSnapshot(CouponTemplate template) {
        long actualIssuedLong = countIssuedCoupons(template.getId());
        int actualIssuedCount = Math.toIntExact(actualIssuedLong);
        int totalQuantity = template.getTotalQuantity();
        int issuedQuantity = template.getIssuedQuantity();

        MySqlStock mysql = new MySqlStock(
                totalQuantity,
                issuedQuantity,
                totalQuantity - issuedQuantity,
                actualIssuedCount,
                totalQuantity - actualIssuedCount
        );
        RedisStock redis = readRedisStock(template.getId());

        return new AgentStockSnapshotResponse(
                template.getTemplateNo(),
                template.getId(),
                template.getStatus(),
                mysql,
                redis,
                Instant.now().truncatedTo(ChronoUnit.SECONDS).toString()
        );
    }

    public static final String GUARD = "STOCK_GUARD:";
    private static final RedisScript<String> READ_GUARD =
            RedisScript.of(new ClassPathResource("lua/claim_guard.lua"), String.class);

    public record Gap(String binding, long pending) {}

    private String guard(Long id) {
        return stringRedisTemplate.execute(READ_GUARD, List.of(CouponRedisKeys.stockKey(id),
                CouponRedisKeys.epoch(id), "coupon:pending:" + id));
    }

    // Only the low-stock branch needs this extra pair of Redis reads around fresh primary data.
    public Gap inspectGap(String templateNo, Integer observed, Integer target) {
        Gap unknown = new Gap(null, -1);
        if (observed == null || target == null || observed < 0 || observed >= target) return unknown;
        try {
            Long id = findTemplateOrThrow(templateNo).getId();
            String before = guard(id);
            if (before == null) return unknown;
            String[] parts = before.split(":");
            long pending = Long.parseLong(parts[3]);
            if (pending != 0) return new Gap(null, pending);
            CouponTemplate current = findTemplateOrThrow(templateNo);
            Long rows = userCouponMapper.selectCount(new LambdaQueryWrapper<UserCoupon>()
                    .eq(UserCoupon::getTemplateId, id));
            if (!id.equals(current.getId()) || rows == null || rows != current.getIssuedQuantity().longValue()
                    || current.getTotalQuantity() - rows != target.longValue()
                    || !parts[2].equals(observed.toString()) || !before.equals(guard(id))) return unknown;
            return new Gap(GUARD + id + ":" + parts[0] + ":" + parts[1], 0);
        } catch (RuntimeException e) {
            log.warn("Stock guard unavailable: {}", e.getClass().getSimpleName());
            return unknown;
        }
    }

    public String requireGap(String templateNo, Integer observed, Integer target) {
        String binding = inspectGap(templateNo, observed, target).binding();
        if (binding == null) {
            throw new AgentApiException(HttpStatus.CONFLICT, "PROPOSAL_STATE_CONFLICT",
                    "在途预扣未清、库存已变化或无法核验，请重新诊断");
        }
        return binding;
    }

    private long countIssuedCoupons(Long templateId) {
        Long count = userCouponMapper.selectCount(
                new LambdaQueryWrapper<UserCoupon>()
                        .eq(UserCoupon::getTemplateId, templateId)
        );
        return count == null ? 0L : count;
    }

    private RedisStock readRedisStock(Long templateId) {
        String key = CouponRedisKeys.stockKey(templateId);
        try {
            String rawValue = stringRedisTemplate.opsForValue().get(key);
            if (rawValue == null) {
                return new RedisStock(key, REDIS_MISSING, null, null, -2L, null);
            }
            Long ttl = stringRedisTemplate.getExpire(key);
            long parsed;
            try {
                parsed = Long.parseLong(rawValue.trim());
            } catch (NumberFormatException e) {
                return new RedisStock(key, REDIS_INVALID, null, rawValue, ttl, null);
            }
            if (parsed < 0) {
                return new RedisStock(key, REDIS_NEGATIVE, null, rawValue, ttl, null);
            }
            if (parsed > Integer.MAX_VALUE) {
                return new RedisStock(key, REDIS_INVALID, null, rawValue, ttl, null);
            }
            return new RedisStock(key, REDIS_PRESENT, (int) parsed, rawValue, ttl, null);
        } catch (Exception e) {
            log.warn("读取Redis库存失败（已作为诊断事实返回）: key={}, err={}", key, e.getMessage());
            String summary = sanitizeError(e);
            return new RedisStock(key, REDIS_ERROR, null, null, null, summary);
        }
    }

    private String sanitizeError(Exception e) {
        String msg = e.getMessage();
        if (msg == null || msg.isBlank()) {
            return e.getClass().getSimpleName();
        }
        String sanitized = msg
                .replaceAll("://[^@/\\s]+@", "://***@")
                .replaceAll("(?i)(password|token|secret|api[-_]?key)\\s*[:=]\\s*\\S+", "$1=***");
        return sanitized.length() > 160 ? sanitized.substring(0, 160) : sanitized;
    }
}
