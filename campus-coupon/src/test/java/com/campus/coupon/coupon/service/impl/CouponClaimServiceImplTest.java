package com.campus.coupon.coupon.service.impl;

import com.baomidou.mybatisplus.core.MybatisConfiguration;
import com.baomidou.mybatisplus.core.metadata.TableInfoHelper;
import com.campus.coupon.common.BusinessException;
import com.campus.coupon.common.ErrorCode;
import com.campus.coupon.coupon.constant.ClaimStatus;
import com.campus.coupon.coupon.constant.CouponRedisKeys;
import com.campus.coupon.coupon.dto.ClaimRequest;
import com.campus.coupon.coupon.dto.ClaimStatusResponse;
import com.campus.coupon.coupon.entity.UserCoupon;
import com.campus.coupon.coupon.mapper.UserCouponMapper;
import com.campus.coupon.coupon.mq.CouponClaimMessage;
import com.campus.coupon.coupon.mq.CouponClaimProducer;
import com.campus.coupon.template.dto.TemplateClaimMeta;
import com.campus.coupon.template.entity.CouponTemplate;
import com.campus.coupon.template.mapper.CouponTemplateMapper;
import com.campus.coupon.template.service.CouponTemplateService;
import org.apache.ibatis.builder.MapperBuilderAssistant;
import org.junit.jupiter.api.BeforeAll;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import static org.mockito.ArgumentMatchers.*;
import com.campus.coupon.coupon.service.impl.CouponClaimStateHelper.Attempt;
import org.junit.jupiter.api.extension.ExtendWith;
import org.mockito.ArgumentCaptor;
import org.mockito.InjectMocks;
import org.mockito.Mock;
import org.mockito.junit.jupiter.MockitoExtension;
import org.springframework.dao.DataAccessResourceFailureException;
import org.springframework.dao.DuplicateKeyException;
import org.springframework.data.redis.RedisConnectionFailureException;
import org.springframework.data.redis.core.StringRedisTemplate;
import org.springframework.data.redis.core.script.RedisScript;
import org.springframework.test.util.ReflectionTestUtils;
import org.springframework.transaction.TransactionStatus;
import org.springframework.transaction.support.TransactionTemplate;

import java.time.LocalDateTime;
import java.util.Arrays;
import java.util.function.Consumer;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertNotNull;
import static org.junit.jupiter.api.Assertions.assertThrows;
import static org.junit.jupiter.api.Assertions.assertTrue;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.ArgumentMatchers.anyList;
import static org.mockito.ArgumentMatchers.eq;
import static org.mockito.Mockito.lenient;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.never;
import static org.mockito.Mockito.verify;
import static org.mockito.Mockito.when;

@ExtendWith(MockitoExtension.class)
class CouponClaimServiceImplTest {

    @Mock
    private CouponTemplateService couponTemplateService;

    @Mock
    private CouponTemplateMapper couponTemplateMapper;

    @Mock
    private UserCouponMapper userCouponMapper;

    @Mock
    private StringRedisTemplate stringRedisTemplate;

    @Mock
    private RedisScript<Long> couponDeductScript;

    @Mock
    private TransactionTemplate transactionTemplate;

    @Mock
    private CouponClaimProducer couponClaimProducer;

    @Mock
    private CouponClaimStateHelper claimStateHelper;

    @InjectMocks
    private CouponClaimServiceImpl couponClaimService;

    private ClaimRequest request;
    private TemplateClaimMeta activeTemplate;

    @BeforeAll
    static void initMybatisPlusTableInfo() {
        MapperBuilderAssistant assistant = new MapperBuilderAssistant(new MybatisConfiguration(), "");
        TableInfoHelper.initTableInfo(assistant, CouponTemplate.class);
        TableInfoHelper.initTableInfo(assistant, UserCoupon.class);
    }

    @BeforeEach
    void setUp() {
        ReflectionTestUtils.setField(couponClaimService, "asyncEnabled", false);

        lenient().when(claimStateHelper.begin(any())).thenReturn("ACQUIRED");
        request = new ClaimRequest();
        request.setTemplateNo("T202601");
        request.setUserId(1001L);

        activeTemplate = new TemplateClaimMeta();
        activeTemplate.setId(10L);
        activeTemplate.setTemplateNo("T202601");
        activeTemplate.setStatus(1);
        activeTemplate.setValidStart(LocalDateTime.now().minusDays(1));
        activeTemplate.setValidEnd(LocalDateTime.now().plusDays(1));

        lenient().doAnswer(invocation -> {
            Consumer<TransactionStatus> action = invocation.getArgument(0);
            action.accept(mock(TransactionStatus.class));
            return null;
        }).when(transactionTemplate).executeWithoutResult(any());
    }

    @Test
    void claim_syncSuccess_insertsCouponAndMarksSuccess() {
        when(couponTemplateService.getClaimMetaByTemplateNo("T202601")).thenReturn(activeTemplate);
        when(stringRedisTemplate.execute(
                eq(couponDeductScript),
                argThat(keys -> keys.size() == 5 && keys.get(0).equals(CouponRedisKeys.stockKey(10L)) && keys.get(1).equals(CouponRedisKeys.claimedUsersKey(10L))),
                eq("1001"),
                any()
        )).thenReturn(1L);
        when(couponTemplateMapper.update(eq(null), any())).thenReturn(1);

        String couponNo = couponClaimService.claim(request);

        assertNotNull(couponNo);
        assertTrue(couponNo.startsWith("C"));
        verify(userCouponMapper).insert(any(UserCoupon.class));
        verify(couponTemplateMapper).update(eq(null), any());
        verify(claimStateHelper).confirm(argThat(a -> a.no().equals(couponNo)));
        verify(couponClaimProducer, never()).sendClaimMessage(any());
    }

    @Test
    void claim_asyncSuccess_marksProcessingAndSendsMqWithoutTouchingDb() {
        ReflectionTestUtils.setField(couponClaimService, "asyncEnabled", true);
        when(couponTemplateService.getClaimMetaByTemplateNo("T202601")).thenReturn(activeTemplate);
        when(stringRedisTemplate.execute(
                eq(couponDeductScript),
                argThat(keys -> keys.size() == 5 && keys.get(0).equals(CouponRedisKeys.stockKey(10L)) && keys.get(1).equals(CouponRedisKeys.claimedUsersKey(10L))),
                eq("1001"),
                any()
        )).thenReturn(1L);

        String couponNo = couponClaimService.claim(request);

        assertNotNull(couponNo);
        assertTrue(couponNo.startsWith("C"));
        verify(stringRedisTemplate).execute(eq(couponDeductScript), argThat(keys -> keys.contains(CouponRedisKeys.claimStatusKey(couponNo))), eq("1001"), any());
        ArgumentCaptor<CouponClaimMessage> msgCaptor = ArgumentCaptor.forClass(CouponClaimMessage.class);
        verify(couponClaimProducer).sendClaimMessage(msgCaptor.capture());
        assertEquals(couponNo, msgCaptor.getValue().getCouponNo());
        assertEquals(10L, msgCaptor.getValue().getTemplateId());
        assertEquals(1001L, msgCaptor.getValue().getUserId());
        verify(userCouponMapper, never()).insert(any(UserCoupon.class));
        verify(couponTemplateMapper, never()).selectOne(any());
    }

    @Test
    void claim_templateNotFound_throwsTemplateNotFound() {
        when(couponTemplateService.getClaimMetaByTemplateNo("T202601"))
                .thenThrow(new BusinessException(ErrorCode.TEMPLATE_NOT_FOUND));

        BusinessException ex = assertThrows(
                BusinessException.class,
                () -> couponClaimService.claim(request)
        );

        assertEquals(ErrorCode.TEMPLATE_NOT_FOUND.getCode(), ex.getCode());
        verify(stringRedisTemplate, never()).execute(any(RedisScript.class), anyList(), any(), any());
    }

    @Test
    void claim_templateDisabled_throwsWithoutTouchingRedis() {
        activeTemplate.setStatus(0);
        when(couponTemplateService.getClaimMetaByTemplateNo("T202601")).thenReturn(activeTemplate);

        BusinessException ex = assertThrows(
                BusinessException.class,
                () -> couponClaimService.claim(request)
        );

        assertEquals(ErrorCode.TEMPLATE_DISABLED.getCode(), ex.getCode());
        verify(stringRedisTemplate, never()).execute(any(RedisScript.class), anyList(), any(), any());
    }

    @Test
    void claim_templateExpired_throwsWithoutTouchingRedis() {
        activeTemplate.setValidEnd(LocalDateTime.now().minusMinutes(1));
        when(couponTemplateService.getClaimMetaByTemplateNo("T202601")).thenReturn(activeTemplate);

        BusinessException ex = assertThrows(
                BusinessException.class,
                () -> couponClaimService.claim(request)
        );

        assertEquals(ErrorCode.TEMPLATE_NOT_ACTIVE.getCode(), ex.getCode());
        verify(stringRedisTemplate, never()).execute(any(RedisScript.class), anyList(), any(), any());
    }

    @Test
    void claim_redisUnavailable_throwsRedisUnavailable() {
        when(couponTemplateService.getClaimMetaByTemplateNo("T202601")).thenReturn(activeTemplate);
        when(stringRedisTemplate.execute(eq(couponDeductScript), anyList(), any(), any()))
                .thenThrow(new RedisConnectionFailureException("redis down"));

        BusinessException ex = assertThrows(
                BusinessException.class,
                () -> couponClaimService.claim(request)
        );

        assertEquals(ErrorCode.REDIS_UNAVAILABLE.getCode(), ex.getCode());
        verify(userCouponMapper, never()).insert(any(UserCoupon.class));
        verify(couponClaimProducer, never()).sendClaimMessage(any());
    }

    @Test
    void claim_redisRepeatedClaim_throwsRepeatedClaimWithoutTouchingDbOrMq() {
        when(couponTemplateService.getClaimMetaByTemplateNo("T202601")).thenReturn(activeTemplate);
        when(stringRedisTemplate.execute(eq(couponDeductScript), anyList(), any(), any())).thenReturn(-1L);

        BusinessException ex = assertThrows(
                BusinessException.class,
                () -> couponClaimService.claim(request)
        );

        assertEquals(ErrorCode.TEMPLATE_REPEATED_CLAIM.getCode(), ex.getCode());
        verify(userCouponMapper, never()).insert(any(UserCoupon.class));
        verify(couponClaimProducer, never()).sendClaimMessage(any());
    }

    @Test
    void claim_redisInsufficient_throwsWithoutTouchingDbOrMq() {
        when(couponTemplateService.getClaimMetaByTemplateNo("T202601")).thenReturn(activeTemplate);
        when(stringRedisTemplate.execute(eq(couponDeductScript), anyList(), any(), any())).thenReturn(0L);

        BusinessException ex = assertThrows(
                BusinessException.class,
                () -> couponClaimService.claim(request)
        );

        assertEquals(ErrorCode.TEMPLATE_STOCK_INSUFFICIENT.getCode(), ex.getCode());
        verify(userCouponMapper, never()).insert(any(UserCoupon.class));
        verify(couponClaimProducer, never()).sendClaimMessage(any());
    }

    @Test
    void claim_syncDuplicateKey_rollsBackStockOnlyAndThrowsRepeatedClaim() {
        when(couponTemplateService.getClaimMetaByTemplateNo("T202601")).thenReturn(activeTemplate);
        when(stringRedisTemplate.execute(eq(couponDeductScript), anyList(), any(), any())).thenReturn(1L);
        when(userCouponMapper.insert(any(UserCoupon.class)))
                .thenThrow(new DuplicateKeyException("uk_user_template"));

        BusinessException ex = assertThrows(
                BusinessException.class,
                () -> couponClaimService.claim(request)
        );

        assertEquals(ErrorCode.TEMPLATE_REPEATED_CLAIM.getCode(), ex.getCode());
        verify(claimStateHelper).duplicate(argThat(a -> a.template() == 10L && a.user() == 1001L));
    }

    @Test
    void claim_syncTemplateUpdateZeroRows_holdsForReviewAndThrowsInsufficient() {
        when(couponTemplateService.getClaimMetaByTemplateNo("T202601")).thenReturn(activeTemplate);
        when(stringRedisTemplate.execute(eq(couponDeductScript), anyList(), any(), any())).thenReturn(1L);
        when(couponTemplateMapper.update(eq(null), any())).thenReturn(0);

        BusinessException ex = assertThrows(
                BusinessException.class,
                () -> couponClaimService.claim(request)
        );

        assertEquals(ErrorCode.TEMPLATE_STOCK_INSUFFICIENT.getCode(), ex.getCode());
        verify(claimStateHelper).uncertain(any(), eq("SYNC_DB_FAILURE"));
    }

    @Test
    void claim_syncUnexpectedDbError_holdsForReviewAndRethrows() {
        when(couponTemplateService.getClaimMetaByTemplateNo("T202601")).thenReturn(activeTemplate);
        when(stringRedisTemplate.execute(eq(couponDeductScript), anyList(), any(), any())).thenReturn(1L);
        when(userCouponMapper.insert(any(UserCoupon.class)))
                .thenThrow(new DataAccessResourceFailureException("mysql timeout"));

        assertThrows(
                DataAccessResourceFailureException.class,
                () -> couponClaimService.claim(request)
        );

        verify(claimStateHelper).uncertain(any(), eq("SYNC_DB_FAILURE"));
    }

    @Test
    void getClaimStatus_returnsRedisStatusWhenPresent() {
        when(claimStateHelper.getClaimStatus("C123")).thenReturn(ClaimStatus.PROCESSING);

        ClaimStatusResponse response = couponClaimService.getClaimStatus("C123");

        assertEquals("C123", response.getCouponNo());
        assertEquals(ClaimStatus.PROCESSING, response.getStatus());
        verify(userCouponMapper).selectOne(any());
    }

    @Test
    void getClaimStatus_fallsBackToDbWhenRedisMissing() {
        when(claimStateHelper.getClaimStatus("C123")).thenReturn(null);
        UserCoupon existing = new UserCoupon();
        existing.setCouponNo("C123");
        when(userCouponMapper.selectOne(any())).thenReturn(existing);

        ClaimStatusResponse response = couponClaimService.getClaimStatus("C123");

        assertEquals("C123", response.getCouponNo());
        assertEquals(ClaimStatus.SUCCESS, response.getStatus());
    }

    @Test
    void getClaimStatus_throwsNotFoundWhenBothMissing() {
        when(claimStateHelper.getClaimStatus("C404")).thenReturn(null);
        when(userCouponMapper.selectOne(any())).thenReturn(null);

        BusinessException ex = assertThrows(
                BusinessException.class,
                () -> couponClaimService.getClaimStatus("C404")
        );

        assertEquals(ErrorCode.USER_COUPON_NOT_FOUND.getCode(), ex.getCode());
    }
}
