package com.campus.coupon.coupon.service.impl;

import com.campus.coupon.coupon.constant.CouponRedisKeys;
import com.campus.coupon.coupon.entity.UserCoupon;
import com.campus.coupon.coupon.mapper.UserCouponMapper;
import com.baomidou.mybatisplus.core.conditions.query.LambdaQueryWrapper;
import jakarta.annotation.Resource;
import lombok.extern.slf4j.Slf4j;
import org.springframework.core.io.ClassPathResource;
import org.springframework.dao.DataAccessException;
import org.springframework.dao.QueryTimeoutException;
import org.springframework.data.redis.core.StringRedisTemplate;
import org.springframework.data.redis.core.script.RedisScript;
import org.springframework.stereotype.Component;

import java.util.List;
import java.util.UUID;

@Slf4j
@Component
public class CouponClaimStateHelper {
    private static final RedisScript<String> TRANSITION = RedisScript.of(
            new ClassPathResource("lua/claim_transition.lua"), String.class);

    @Resource private StringRedisTemplate stringRedisTemplate;
    @Resource private ClaimReviews reviews;
    @Resource private UserCouponMapper userCouponMapper;

    public void pause() { reviews.pause(); }

    public void checkIntake() { reviews.checkIntake(); }

    public String getClaimStatus(String no) {
        try {
            String status = stringRedisTemplate.opsForValue().get(CouponRedisKeys.claimStatusKey(no));
            if (status != null) return status;
            Object state = stringRedisTemplate.opsForHash().get(CouponRedisKeys.ticket(no), "state");
            if (state == null) return null;
            return "COMPENSATED".equals(state) ? "FAILED" : "PROCESSING";
        } catch (DataAccessException e) {
            log.warn("Claim cache unavailable for {}", no);
            return null;
        }
    }

    public record Attempt(String no, Long template, Long user, String owner) {
        public Attempt(String no, Long template, Long user) {
            this(no, template, user, UUID.randomUUID().toString());
        }
    }

    private String transition(Attempt a, String op) {
        return stringRedisTemplate.execute(TRANSITION, List.of(
                CouponRedisKeys.stockKey(a.template()), CouponRedisKeys.epoch(a.template()),
                CouponRedisKeys.ticket(a.no()), CouponRedisKeys.claimStatusKey(a.no())),
                op, a.no(), a.template().toString(), a.user().toString(), a.owner());
    }

    private String checked(Attempt a, String op) {
        try {
            return transition(a, op);
        } catch (DataAccessException e) {
            log.warn("Unconfirmed claim transition {} {}", op, a.no());
            return "UNCONFIRMED";
        }
    }

    public String begin(Attempt a) {
        return checked(a, "BEGIN");
    }

    public void confirm(Attempt a) {
        String state = checked(a, "CONFIRM");
        if (!"COMPLETED".equals(state)) review(a, "CONFIRM_" + state);
    }

    public void uncertain(Attempt a, String reason) {
        String state = checked(a, "FAIL");
        if (!"COMPLETED".equals(state) && !"COMPENSATED".equals(state)) review(a, reason);
    }

    public void review(Attempt a, String reason) {
        reviews.record(a.no(), a.template(), reason);
    }

    /** Called only outside the failed transaction, after rollback. */
    public boolean duplicate(Attempt a) {
        try {
            return classifyDuplicate(a);
        } catch (DataAccessException lookupFailure) {
            uncertain(a, "DUPLICATE_LOOKUP_FAILURE");
            throw lookupFailure;
        }
    }

    private boolean classifyDuplicate(Attempt a) {
        UserCoupon other = userCouponMapper.selectOne(new LambdaQueryWrapper<UserCoupon>()
                .eq(UserCoupon::getTemplateId, a.template()).eq(UserCoupon::getUserId, a.user()));
        if (other != null && a.no().equals(other.getCouponNo())) {
            confirm(a);
            return true;
        }
        if (other == null || userCouponMapper.selectOne(new LambdaQueryWrapper<UserCoupon>()
                .eq(UserCoupon::getCouponNo, a.no())) != null) {
            uncertain(a, "CONFLICT");
        } else if ("AUTHORIZED".equals(checked(a, "AUTHORIZE"))) {
            compensate(a);
        } else {
            review(a, "AUTHORIZATION_UNKNOWN");
        }
        return false;
    }

    public void compensate(Attempt a) {
        for (int i = 0; i < 3; i++) {
            try {
                String result = transition(a, "APPLY");
                if ("COMPENSATED".equals(result) || "APPLIED".equals(result)) return;
                review(a, "COMPENSATION_" + result);
                return;
            } catch (QueryTimeoutException timeout) {
                try {
                    Thread.sleep(50L << i);
                } catch (InterruptedException interrupted) {
                    Thread.currentThread().interrupt();
                    break;
                }
                String state = checked(a, "CHECK");
                if ("COMPENSATED".equals(state)) return;
                if (!"COMPENSATION_REQUIRED".equals(state)) break;
            } catch (DataAccessException unavailable) {
                break;
            }
        }
        review(a, "UNCONFIRMED");
    }
}
