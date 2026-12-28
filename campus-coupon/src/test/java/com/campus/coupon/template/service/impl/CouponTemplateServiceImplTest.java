package com.campus.coupon.template.service.impl;

import com.alibaba.fastjson2.JSON;
import com.baomidou.mybatisplus.core.MybatisConfiguration;
import com.baomidou.mybatisplus.core.metadata.TableInfoHelper;
import com.campus.coupon.common.BusinessException;
import com.campus.coupon.common.ErrorCode;
import com.campus.coupon.coupon.constant.CouponRedisKeys;
import com.campus.coupon.template.constant.TemplateRedisKeys;
import com.campus.coupon.template.dto.TemplateClaimMeta;
import com.campus.coupon.template.dto.TemplateCreateRequest;
import com.campus.coupon.template.dto.TemplateResponse;
import com.campus.coupon.template.entity.CouponTemplate;
import com.campus.coupon.template.mapper.CouponTemplateMapper;
import org.apache.ibatis.builder.MapperBuilderAssistant;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.BeforeAll;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.extension.ExtendWith;
import org.mockito.InjectMocks;
import org.mockito.Mock;
import org.mockito.junit.jupiter.MockitoExtension;
import org.springframework.dao.DataAccessResourceFailureException;
import org.springframework.data.redis.RedisConnectionFailureException;
import org.springframework.data.redis.core.StringRedisTemplate;
import org.springframework.data.redis.core.ValueOperations;
import org.springframework.test.util.ReflectionTestUtils;
import org.springframework.transaction.support.TransactionSynchronization;
import org.springframework.transaction.support.TransactionSynchronizationManager;

import java.time.Duration;
import java.time.LocalDateTime;
import java.util.ArrayList;
import java.util.List;
import java.util.concurrent.Callable;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import java.util.concurrent.Future;
import java.util.concurrent.atomic.AtomicInteger;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertThrows;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.ArgumentMatchers.eq;
import static org.mockito.Mockito.lenient;
import static org.mockito.Mockito.never;
import static org.mockito.Mockito.times;
import static org.mockito.Mockito.verify;
import static org.mockito.Mockito.when;

@ExtendWith(MockitoExtension.class)
class CouponTemplateServiceImplTest {

    @Mock
    private CouponTemplateMapper couponTemplateMapper;

    @Mock
    private StringRedisTemplate stringRedisTemplate;

    @Mock
    private ValueOperations<String, String> valueOperations;

    @InjectMocks
    private CouponTemplateServiceImpl couponTemplateService;

    private CouponTemplate sampleTemplate;

    @BeforeAll
    static void initMybatisPlusTableInfo() {
        MapperBuilderAssistant assistant = new MapperBuilderAssistant(new MybatisConfiguration(), "");
        TableInfoHelper.initTableInfo(assistant, CouponTemplate.class);
    }

    @BeforeEach
    void setUp() {
        ReflectionTestUtils.setField(couponTemplateService, "templateDetailCacheEnabled", true);
        lenient().when(stringRedisTemplate.opsForValue()).thenReturn(valueOperations);

        sampleTemplate = new CouponTemplate();
        sampleTemplate.setId(10L);
        sampleTemplate.setTemplateNo("T202601");
        sampleTemplate.setName("校园满减券");
        sampleTemplate.setTotalQuantity(100);
        sampleTemplate.setIssuedQuantity(20);
        sampleTemplate.setStatus(1);
        sampleTemplate.setValidStart(LocalDateTime.now().minusDays(1));
        sampleTemplate.setValidEnd(LocalDateTime.now().plusDays(1));
    }

    @AfterEach
    void tearDownSync() {
        if (TransactionSynchronizationManager.isSynchronizationActive()) {
            TransactionSynchronizationManager.clearSynchronization();
        }
    }

    @Test
    void getByTemplateNo_cacheHit_skipsDatabase() {
        TemplateResponse cached = new TemplateResponse();
        cached.setTemplateNo("T202601");
        cached.setName("校园满减券");
        when(valueOperations.get(TemplateRedisKeys.detailKey("T202601")))
                .thenReturn(JSON.toJSONString(cached));

        TemplateResponse result = couponTemplateService.getByTemplateNo("T202601");

        assertEquals("T202601", result.getTemplateNo());
        verify(couponTemplateMapper, never()).selectOne(any());
    }

    @Test
    void getByTemplateNo_nullCacheHit_blocksPenetration() {
        when(valueOperations.get(TemplateRedisKeys.detailKey("T_MISSING")))
                .thenReturn("__NULL__");

        BusinessException ex = assertThrows(
                BusinessException.class,
                () -> couponTemplateService.getByTemplateNo("T_MISSING")
        );

        assertEquals(ErrorCode.TEMPLATE_NOT_FOUND.getCode(), ex.getCode());
        verify(couponTemplateMapper, never()).selectOne(any());
    }

    @Test
    void getByTemplateNo_dbMissing_cachesNullPlaceholder() {
        String cacheKey = TemplateRedisKeys.detailKey("T_MISSING");
        when(valueOperations.get(cacheKey)).thenReturn(null);
        when(couponTemplateMapper.selectOne(any())).thenReturn(null);

        BusinessException ex = assertThrows(
                BusinessException.class,
                () -> couponTemplateService.getByTemplateNo("T_MISSING")
        );

        assertEquals(ErrorCode.TEMPLATE_NOT_FOUND.getCode(), ex.getCode());
        verify(valueOperations).set(eq(cacheKey), eq("__NULL__"), any(Duration.class));
    }

    @Test
    void getByTemplateNo_redisDown_degradesToDatabaseGracefully() {
        when(valueOperations.get(TemplateRedisKeys.detailKey("T202601")))
                .thenThrow(new RedisConnectionFailureException("redis down"));
        when(couponTemplateMapper.selectOne(any())).thenReturn(sampleTemplate);

        TemplateResponse result = couponTemplateService.getByTemplateNo("T202601");

        assertEquals("T202601", result.getTemplateNo());
        verify(couponTemplateMapper, times(1)).selectOne(any());
    }

    @Test
    void getByTemplateNo_concurrentMisses_coalescedBySingleflight() throws Exception {
        String cacheKey = TemplateRedisKeys.detailKey("T202601");
        when(valueOperations.get(cacheKey)).thenReturn(null);

        AtomicInteger dbCalls = new AtomicInteger(0);
        when(couponTemplateMapper.selectOne(any())).thenAnswer(invocation -> {
            dbCalls.incrementAndGet();
            Thread.sleep(60);
            return sampleTemplate;
        });

        int threads = 20;
        ExecutorService pool = Executors.newFixedThreadPool(threads);
        CountDownLatch ready = new CountDownLatch(threads);
        CountDownLatch start = new CountDownLatch(1);
        try {
            List<Callable<TemplateResponse>> tasks = new ArrayList<>();
            for (int i = 0; i < threads; i++) {
                tasks.add(() -> {
                    ready.countDown();
                    start.await();
                    return couponTemplateService.getByTemplateNo("T202601");
                });
            }
            List<Future<TemplateResponse>> futures = new ArrayList<>();
            for (Callable<TemplateResponse> task : tasks) {
                futures.add(pool.submit(task));
            }
            ready.await();
            start.countDown();

            for (Future<TemplateResponse> future : futures) {
                assertEquals("T202601", future.get().getTemplateNo());
            }
            assertEquals(1, dbCalls.get());
        } finally {
            pool.shutdownNow();
        }
    }

    @Test
    void getByTemplateNo_concurrentDbFailure_propagatesWithoutStampedingDb() throws Exception {
        String cacheKey = TemplateRedisKeys.detailKey("T202601");
        when(valueOperations.get(cacheKey)).thenReturn(null);

        AtomicInteger dbCalls = new AtomicInteger(0);
        when(couponTemplateMapper.selectOne(any())).thenAnswer(invocation -> {
            dbCalls.incrementAndGet();
            Thread.sleep(50);
            throw new DataAccessResourceFailureException("mysql down");
        });

        int threads = 10;
        ExecutorService pool = Executors.newFixedThreadPool(threads);
        CountDownLatch ready = new CountDownLatch(threads);
        CountDownLatch start = new CountDownLatch(1);
        try {
            List<Future<Throwable>> futures = new ArrayList<>();
            for (int i = 0; i < threads; i++) {
                futures.add(pool.submit(() -> {
                    ready.countDown();
                    start.await();
                    try {
                        couponTemplateService.getByTemplateNo("T202601");
                        return null;
                    } catch (Throwable t) {
                        return t;
                    }
                }));
            }
            ready.await();
            start.countDown();

            for (Future<Throwable> future : futures) {
                Throwable thrown = future.get();
                assertEquals(DataAccessResourceFailureException.class, thrown.getClass());
            }
            assertEquals(1, dbCalls.get());
        } finally {
            pool.shutdownNow();
        }
    }

    @Test
    void updateTemplate_totalLessThanIssued_throwsInvalidParameter() {
        when(couponTemplateMapper.selectOne(any())).thenReturn(sampleTemplate);
        TemplateCreateRequest req = new TemplateCreateRequest();
        req.setName("校园满减券");
        req.setTotalQuantity(10); // issuedQuantity is 20
        req.setValidStart(LocalDateTime.now().minusDays(1));
        req.setValidEnd(LocalDateTime.now().plusDays(1));

        BusinessException ex = assertThrows(
                BusinessException.class,
                () -> couponTemplateService.updateTemplate("T202601", req)
        );

        assertEquals(ErrorCode.INVALID_PARAMETER.getCode(), ex.getCode());
        verify(couponTemplateMapper, never()).updateById(any(CouponTemplate.class));
    }

    @Test
    void updateTemplate_afterCommit_incrementsRedisStockByDeltaAndEvictsDetailCache() {
        TransactionSynchronizationManager.initSynchronization();
        when(couponTemplateMapper.selectOne(any())).thenReturn(sampleTemplate);

        TemplateCreateRequest req = new TemplateCreateRequest();
        req.setName("校园满减券-升级");
        req.setTotalQuantity(150); // +50 delta
        req.setValidStart(LocalDateTime.now().minusDays(1));
        req.setValidEnd(LocalDateTime.now().plusDays(2));

        when(valueOperations.get(CouponRedisKeys.epoch(10L))).thenReturn("epoch");
        when(valueOperations.get(CouponRedisKeys.stockKey(10L))).thenReturn("70");
        when(stringRedisTemplate.execute(any(org.springframework.data.redis.core.script.RedisScript.class),
                eq(java.util.List.of(CouponRedisKeys.stockKey(10L), CouponRedisKeys.epoch(10L))),
                eq("ADJUST"), eq("50"), eq("epoch"))).thenReturn(1L);
        couponTemplateService.updateTemplate("T202601", req);

        verify(couponTemplateMapper).updateById(any(CouponTemplate.class));
        for (TransactionSynchronization sync : TransactionSynchronizationManager.getSynchronizations()) {
            sync.afterCommit();
        }

        verify(stringRedisTemplate).execute(any(org.springframework.data.redis.core.script.RedisScript.class), eq(java.util.List.of(CouponRedisKeys.stockKey(10L), CouponRedisKeys.epoch(10L))), eq("ADJUST"), eq("50"), eq("epoch"));
        verify(stringRedisTemplate).delete(TemplateRedisKeys.detailKey("T202601"));
        verify(stringRedisTemplate).delete(TemplateRedisKeys.claimMetaKey("T202601"));
    }

    @Test
    void getClaimMetaByTemplateNo_cacheHit_skipsDatabase() {
        TemplateClaimMeta cached = new TemplateClaimMeta();
        cached.setId(10L);
        cached.setTemplateNo("T202601");
        cached.setStatus(1);
        cached.setValidStart(sampleTemplate.getValidStart());
        cached.setValidEnd(sampleTemplate.getValidEnd());
        when(valueOperations.get(TemplateRedisKeys.claimMetaKey("T202601")))
                .thenReturn(JSON.toJSONString(cached));

        TemplateClaimMeta result = couponTemplateService.getClaimMetaByTemplateNo("T202601");

        assertEquals(10L, result.getId());
        assertEquals("T202601", result.getTemplateNo());
        verify(couponTemplateMapper, never()).selectOne(any());
    }

    @Test
    void getClaimMetaByTemplateNo_nullCacheHit_blocksPenetration() {
        when(valueOperations.get(TemplateRedisKeys.claimMetaKey("T_MISSING")))
                .thenReturn("__NULL__");

        BusinessException ex = assertThrows(
                BusinessException.class,
                () -> couponTemplateService.getClaimMetaByTemplateNo("T_MISSING")
        );

        assertEquals(ErrorCode.TEMPLATE_NOT_FOUND.getCode(), ex.getCode());
        verify(couponTemplateMapper, never()).selectOne(any());
    }

    @Test
    void getClaimMetaByTemplateNo_concurrentMisses_coalescedBySingleflight() throws Exception {
        String cacheKey = TemplateRedisKeys.claimMetaKey("T202601");
        when(valueOperations.get(cacheKey)).thenReturn(null);

        AtomicInteger dbCalls = new AtomicInteger(0);
        when(couponTemplateMapper.selectOne(any())).thenAnswer(invocation -> {
            dbCalls.incrementAndGet();
            Thread.sleep(60);
            return sampleTemplate;
        });

        int threads = 20;
        ExecutorService pool = Executors.newFixedThreadPool(threads);
        CountDownLatch ready = new CountDownLatch(threads);
        CountDownLatch start = new CountDownLatch(1);
        try {
            List<Callable<TemplateClaimMeta>> tasks = new ArrayList<>();
            for (int i = 0; i < threads; i++) {
                tasks.add(() -> {
                    ready.countDown();
                    start.await();
                    return couponTemplateService.getClaimMetaByTemplateNo("T202601");
                });
            }
            List<Future<TemplateClaimMeta>> futures = new ArrayList<>();
            for (Callable<TemplateClaimMeta> task : tasks) {
                futures.add(pool.submit(task));
            }
            ready.await();
            start.countDown();

            for (Future<TemplateClaimMeta> future : futures) {
                assertEquals(10L, future.get().getId());
            }
            assertEquals(1, dbCalls.get());
        } finally {
            pool.shutdownNow();
        }
    }
}
