package com.campus.coupon.coupon.task;

import com.baomidou.mybatisplus.core.MybatisConfiguration;
import com.baomidou.mybatisplus.core.metadata.TableInfoHelper;
import com.campus.coupon.agent.client.InvariantOpsAlertClient;
import com.campus.coupon.common.TraceIdFilter;
import com.campus.coupon.coupon.constant.CouponRedisKeys;
import com.campus.coupon.template.entity.CouponTemplate;
import com.campus.coupon.template.mapper.CouponTemplateMapper;
import org.apache.ibatis.builder.MapperBuilderAssistant;
import org.junit.jupiter.api.BeforeAll;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.extension.ExtendWith;
import org.mockito.InjectMocks;
import org.mockito.Mock;
import org.mockito.junit.jupiter.MockitoExtension;
import org.slf4j.MDC;
import org.springframework.data.redis.core.StringRedisTemplate;
import org.springframework.data.redis.core.ValueOperations;

import java.util.Collections;
import java.util.List;
import java.util.concurrent.atomic.AtomicReference;

import static org.junit.jupiter.api.Assertions.assertNotNull;
import static org.junit.jupiter.api.Assertions.assertNull;
import static org.junit.jupiter.api.Assertions.assertThrows;
import static org.junit.jupiter.api.Assertions.assertTrue;

import static org.mockito.ArgumentMatchers.any;
import static org.mockito.ArgumentMatchers.anyString;
import static org.mockito.Mockito.lenient;
import static org.mockito.Mockito.never;
import static org.mockito.Mockito.times;
import static org.mockito.Mockito.verify;
import static org.mockito.Mockito.when;

@ExtendWith(MockitoExtension.class)
class CouponReconcileTaskTest {

    @Mock
    private CouponTemplateMapper couponTemplateMapper;

    @Mock
    private StringRedisTemplate stringRedisTemplate;

    @Mock
    private ValueOperations<String, String> valueOperations;

    @Mock
    private InvariantOpsAlertClient alertClient;

    @InjectMocks
    private CouponReconcileTask couponReconcileTask;

    @BeforeAll
    static void initMybatisPlusTableInfo() {
        MapperBuilderAssistant assistant = new MapperBuilderAssistant(new MybatisConfiguration(), "");
        TableInfoHelper.initTableInfo(assistant, CouponTemplate.class);
    }

    @BeforeEach
    void setUp() {
        lenient().when(stringRedisTemplate.opsForValue()).thenReturn(valueOperations);
    }

    @Test
    void reconcile_missingKey_doesNotRecreateStock() {
        CouponTemplate t = new CouponTemplate();
        t.setId(1L);
        t.setTemplateNo("T1");
        t.setTotalQuantity(100);
        t.setIssuedQuantity(30);
        t.setStatus(1);

        when(couponTemplateMapper.selectList(any()))
                .thenReturn(List.of(t))
                .thenReturn(Collections.emptyList());
        when(valueOperations.get(CouponRedisKeys.stockKey(1L))).thenReturn(null);

        couponReconcileTask.reconcile();

        verify(valueOperations, never()).setIfAbsent(CouponRedisKeys.stockKey(1L), "70");
        verify(valueOperations, never()).set(anyString(), anyString());
    }

    @Test
    void reconcile_invalidRedisNumber_skipsGracefullyAndContinuesNextTemplate() {
        CouponTemplate bad = new CouponTemplate();
        bad.setId(1L);
        bad.setTemplateNo("T_BAD");
        bad.setTotalQuantity(100);
        bad.setIssuedQuantity(10);
        bad.setStatus(1);

        CouponTemplate good = new CouponTemplate();
        good.setId(2L);
        good.setTemplateNo("T_GOOD");
        good.setTotalQuantity(50);
        good.setIssuedQuantity(20);
        good.setStatus(1);

        when(couponTemplateMapper.selectList(any()))
                .thenReturn(List.of(bad, good))
                .thenReturn(Collections.emptyList());
        when(valueOperations.get(CouponRedisKeys.stockKey(1L))).thenReturn("not-a-number");
        when(valueOperations.get(CouponRedisKeys.stockKey(2L))).thenReturn("30");

        couponReconcileTask.reconcile();

        verify(couponTemplateMapper, times(2)).selectList(any());
        verify(valueOperations).get(CouponRedisKeys.stockKey(1L));
        verify(valueOperations).get(CouponRedisKeys.stockKey(2L));
        verify(alertClient).reportAnomalyAsync(
                org.mockito.ArgumentMatchers.eq("RECONCILE_TASK"),
                org.mockito.ArgumentMatchers.eq("REDIS_STOCK_INVALID"),
                org.mockito.ArgumentMatchers.eq("T_BAD"),
                org.mockito.ArgumentMatchers.eq("HIGH"),
                anyString(),
                any()
        );
    }

    @Test
    void reconcile_stockDrift_reportsAlert() {
        CouponTemplate t = new CouponTemplate();
        t.setId(3L);
        t.setTemplateNo("T_DRIFT");
        t.setTotalQuantity(100);
        t.setIssuedQuantity(30); // dbRemaining = 70
        t.setStatus(1);

        when(couponTemplateMapper.selectList(any()))
                .thenReturn(List.of(t))
                .thenReturn(Collections.emptyList());
        when(valueOperations.get(CouponRedisKeys.stockKey(3L))).thenReturn("65");

        couponReconcileTask.reconcile();

        verify(alertClient).reportAnomalyAsync(
                org.mockito.ArgumentMatchers.eq("RECONCILE_TASK"),
                org.mockito.ArgumentMatchers.eq("STOCK_DRIFT"),
                org.mockito.ArgumentMatchers.eq("T_DRIFT"),
                org.mockito.ArgumentMatchers.eq("HIGH"),
                anyString(),
                org.mockito.ArgumentMatchers.eq(java.util.Map.of(
                        "redisStock", 65L,
                        "dbRemaining", 70,
                        "diff", -5L
                ))
        );
    }

    @Test
    void reconcile_setsAndClearsMdcTraceId() {
        MDC.clear();
        AtomicReference<String> observedTraceId = new AtomicReference<>();
        when(couponTemplateMapper.selectList(any())).thenAnswer(invocation -> {
            observedTraceId.set(MDC.get(TraceIdFilter.MDC_TRACE_ID_KEY));
            return Collections.emptyList();
        });

        couponReconcileTask.reconcile();

        assertNotNull(observedTraceId.get());
        assertTrue(
                observedTraceId.get().matches("^rec-[0-9a-f]{12}$"),
                "Unexpected traceId: " + observedTraceId.get()
        );
        assertNull(MDC.get(TraceIdFilter.MDC_TRACE_ID_KEY));
    }

    @Test
    void reconcile_clearsMdcTraceIdOnException() {
        MDC.clear();
        when(couponTemplateMapper.selectList(any())).thenThrow(new RuntimeException("db down"));

        assertThrows(RuntimeException.class, () -> couponReconcileTask.reconcile());

        assertNull(MDC.get(TraceIdFilter.MDC_TRACE_ID_KEY));
    }
}
