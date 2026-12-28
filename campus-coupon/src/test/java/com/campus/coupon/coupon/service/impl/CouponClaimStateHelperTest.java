package com.campus.coupon.coupon.service.impl;

import com.campus.coupon.coupon.constant.ClaimStatus;
import com.campus.coupon.coupon.constant.CouponRedisKeys;
import org.junit.jupiter.api.BeforeEach;
import static org.mockito.ArgumentMatchers.*;
import static org.junit.jupiter.api.Assertions.*;
import com.campus.coupon.coupon.entity.UserCoupon;
import com.campus.coupon.coupon.mapper.UserCouponMapper;
import org.springframework.data.redis.core.script.RedisScript;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.extension.ExtendWith;
import org.mockito.InjectMocks;
import org.mockito.Mock;
import org.mockito.junit.jupiter.MockitoExtension;
import org.springframework.data.redis.RedisConnectionFailureException;
import org.springframework.data.redis.core.SetOperations;
import org.springframework.data.redis.core.StringRedisTemplate;
import org.springframework.data.redis.core.ValueOperations;

import static org.mockito.ArgumentMatchers.any;
import static org.mockito.Mockito.lenient;
import static org.mockito.Mockito.never;
import static org.mockito.Mockito.verify;
import static org.mockito.Mockito.when;

@ExtendWith(MockitoExtension.class)
class CouponClaimStateHelperTest {

    @Mock
    private StringRedisTemplate stringRedisTemplate;

    @Mock
    private ValueOperations<String, String> valueOperations;

    @Mock
    private SetOperations<String, String> setOperations;

    @InjectMocks
    private CouponClaimStateHelper claimStateHelper;

    @BeforeEach
    void setUp() {
        lenient().when(stringRedisTemplate.opsForValue()).thenReturn(valueOperations);
        lenient().when(stringRedisTemplate.opsForSet()).thenReturn(setOperations);
    }

    @Mock private ClaimReviews reviews;
    @Mock private UserCouponMapper userCouponMapper;
    private final CouponClaimStateHelper.Attempt a = new CouponClaimStateHelper.Attempt("C002",10L,1001L);

    private String call(String op) {
        return (String) stringRedisTemplate.execute(any(RedisScript.class), anyList(),
                eq(op), eq("C002"), eq("10"), eq("1001"), eq(a.owner()));
    }

    @Test
    void duplicateAuthorizesOneStockOnlyCompensation() {
        UserCoupon other = new UserCoupon();
        other.setCouponNo("C001");
        when(userCouponMapper.selectOne(any())).thenReturn(other, null);
        when(call("AUTHORIZE")).thenReturn("AUTHORIZED");
        when(call("APPLY")).thenReturn("COMPENSATED");
        assertFalse(claimStateHelper.duplicate(a));
        verify(setOperations, never()).remove(any(), any());
        org.mockito.Mockito.verifyNoInteractions(reviews);
    }

    @Test
    void mqFailurePreservesReservationAndRegistersReview() {
        when(call("FAIL")).thenReturn("UNKNOWN");
        claimStateHelper.uncertain(a, "NACK");
        verify(reviews).record("C002",10L,"NACK");
        verify(valueOperations, never()).increment(any());
        verify(setOperations, never()).remove(any(), any());
    }

    @Test
    void stockIncrementFailurePreservesUserAndRequiresReview() {
        when(call("APPLY")).thenThrow(new RedisConnectionFailureException("redis blip"));
        claimStateHelper.compensate(a);
        verify(reviews).record("C002",10L,"UNCONFIRMED");
        verify(setOperations, never()).remove(any(), any());
    }

    @Test
    void lateNackCannotOverwriteSuccess() {
        when(call("FAIL")).thenReturn("COMPLETED");
        claimStateHelper.uncertain(a,"NACK");
        org.mockito.Mockito.verifyNoInteractions(reviews);
        verify(valueOperations, never()).set(any(),any(),any());
    }

    @org.junit.jupiter.params.ParameterizedTest
    @org.junit.jupiter.params.provider.ValueSource(booleans = {true, false})
    void lookupFailureLeavesReservationForReview(boolean first) {
        var error = new org.springframework.dao.DataAccessResourceFailureException("lookup failed");
        UserCoupon other = new UserCoupon();
        other.setCouponNo("C001");
        if (first) when(userCouponMapper.selectOne(any())).thenThrow(error);
        else when(userCouponMapper.selectOne(any())).thenReturn(other).thenThrow(error);
        when(call("FAIL")).thenReturn("UNKNOWN");
        assertThrows(org.springframework.dao.DataAccessResourceFailureException.class,
                () -> claimStateHelper.duplicate(a));
        verify(reviews).record("C002",10L,"DUPLICATE_LOOKUP_FAILURE");
        verify(valueOperations, never()).increment(any());
    }
}
