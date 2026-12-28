package com.campus.coupon.coupon.mq;

import com.baomidou.mybatisplus.core.MybatisConfiguration;
import com.baomidou.mybatisplus.core.metadata.TableInfoHelper;
import com.campus.coupon.agent.client.InvariantOpsAlertClient;
import com.campus.coupon.coupon.constant.ClaimStatus;
import com.campus.coupon.coupon.entity.UserCoupon;
import com.campus.coupon.coupon.mapper.UserCouponMapper;
import com.campus.coupon.coupon.service.impl.CouponClaimStateHelper;
import com.campus.coupon.template.entity.CouponTemplate;
import com.campus.coupon.template.mapper.CouponTemplateMapper;
import org.apache.ibatis.builder.MapperBuilderAssistant;
import org.junit.jupiter.api.BeforeAll;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import static org.mockito.ArgumentMatchers.*;
import com.campus.coupon.coupon.service.impl.CouponClaimStateHelper.Attempt;
import org.junit.jupiter.api.extension.ExtendWith;
import org.mockito.InjectMocks;
import org.mockito.Mock;
import org.mockito.junit.jupiter.MockitoExtension;
import org.springframework.dao.DataAccessResourceFailureException;
import org.springframework.dao.DuplicateKeyException;
import org.springframework.transaction.TransactionStatus;
import org.springframework.transaction.support.TransactionTemplate;

import java.time.LocalDateTime;
import java.util.function.Consumer;

import static org.junit.jupiter.api.Assertions.assertThrows;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.ArgumentMatchers.eq;
import static org.mockito.Mockito.lenient;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.never;
import static org.mockito.Mockito.verify;
import static org.mockito.Mockito.when;

@ExtendWith(MockitoExtension.class)
class CouponClaimConsumerTest {

    @Mock
    private UserCouponMapper userCouponMapper;

    @Mock
    private CouponTemplateMapper couponTemplateMapper;

    @Mock
    private TransactionTemplate transactionTemplate;

    @Mock
    private CouponClaimStateHelper claimStateHelper;

    @Mock
    private InvariantOpsAlertClient alertClient;

    @InjectMocks
    private CouponClaimConsumer consumer;

    private CouponClaimMessage message;

    @BeforeAll
    static void initMybatisPlusTableInfo() {
        MapperBuilderAssistant assistant = new MapperBuilderAssistant(new MybatisConfiguration(), "");
        TableInfoHelper.initTableInfo(assistant, CouponTemplate.class);
        TableInfoHelper.initTableInfo(assistant, UserCoupon.class);
    }

    @BeforeEach
    void setUp() {
        lenient().when(claimStateHelper.begin(any())).thenReturn("ACQUIRED");
        message = new CouponClaimMessage(
                "C202612170001",
                10L,
                "T202601",
                1001L,
                LocalDateTime.now().plusDays(1),
                LocalDateTime.now()
        );

        lenient().doAnswer(invocation -> {
            Consumer<TransactionStatus> action = invocation.getArgument(0);
            action.accept(mock(TransactionStatus.class));
            return null;
        }).when(transactionTemplate).executeWithoutResult(any());
    }

    @Test
    void consumeClaim_success_insertsCouponUpdatesTemplateAndMarksSuccess() {
        when(couponTemplateMapper.update(eq(null), any())).thenReturn(1);

        consumer.consumeClaim(message);

        verify(userCouponMapper).insert(any(UserCoupon.class));
        verify(couponTemplateMapper).update(eq(null), any());
        verify(claimStateHelper).confirm(argThat(a -> a.no().equals("C202612170001")));
        verify(claimStateHelper, never()).compensate(any());
    }

    @Test
    void consumeClaim_redeliveredSameCouponNo_acksIdempotentlyWithoutRollingBackRedis() {
        when(claimStateHelper.begin(any())).thenReturn("COMPLETED");
        UserCoupon landed = new UserCoupon();
        landed.setCouponNo("C202612170001");
        landed.setTemplateId(10L);
        landed.setUserId(1001L);
        when(userCouponMapper.selectOne(any())).thenReturn(landed);

        consumer.consumeClaim(message);

        verify(claimStateHelper).confirm(argThat(a -> a.no().equals("C202612170001")));
        verify(claimStateHelper, never()).compensate(any());
        verify(userCouponMapper, never()).insert(any(UserCoupon.class));
    }

    @Test
    void consumeClaim_duplicateUserDifferentCouponNo_rollsBackStockOnlyAndMarksFailed() {
        when(userCouponMapper.insert(any(UserCoupon.class)))
                .thenThrow(new DuplicateKeyException("uk_user_template"));
        consumer.consumeClaim(message);
        verify(claimStateHelper).duplicate(argThat(a -> a.no().equals("C202612170001") && a.user() == 1001L && a.template() == 10L));
        verify(claimStateHelper, never()).compensate(any());
    }

    @Test
    void consumeClaim_dbStockExhausted_holdsUserMarkWithoutIncrementingRedisStock() {
        when(couponTemplateMapper.update(eq(null), any())).thenReturn(0);

        consumer.consumeClaim(message);

        verify(claimStateHelper).uncertain(any(), eq("STOCK_EXHAUSTED"));
        verify(claimStateHelper, never()).confirm(any());
        verify(claimStateHelper, never()).compensate(any());
    }

    @Test
    void consumeClaim_transientDbError_rethrowsForLocalRetryAndDlq() {
        when(userCouponMapper.insert(any(UserCoupon.class)))
                .thenThrow(new DataAccessResourceFailureException("mysql lock wait timeout"));

        assertThrows(
                DataAccessResourceFailureException.class,
                () -> consumer.consumeClaim(message)
        );

        verify(claimStateHelper, never()).compensate(any());
    }

    @Test
    void consumeDeadLetter_notLandedInDb_holdsForReviewAndReportsAlert() {
        when(userCouponMapper.selectOne(any())).thenReturn(null);

        consumer.consumeDeadLetter(message);

        verify(claimStateHelper).uncertain(any(), eq("CLAIM_DLQ"));
        verify(claimStateHelper, never()).confirm(any());
        verify(alertClient).reportAnomalyAsync(
                eq("CLAIM_DLQ"),
                eq("CLAIM_DLQ"),
                eq("T202601"),
                eq("HIGH"),
                any(),
                any()
        );
    }

    @Test
    void consumeDeadLetter_alreadyLandedInDb_marksSuccessAndSkipsRollback() {
        UserCoupon landed = new UserCoupon();
        landed.setCouponNo("C202612170001");
        landed.setTemplateId(10L);
        landed.setUserId(1001L);
        when(userCouponMapper.selectOne(any())).thenReturn(landed);

        consumer.consumeDeadLetter(message);

        verify(claimStateHelper).confirm(argThat(a -> a.no().equals("C202612170001")));
        verify(claimStateHelper, never()).compensate(any());
    }
}
