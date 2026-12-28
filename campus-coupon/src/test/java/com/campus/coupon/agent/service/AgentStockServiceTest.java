package com.campus.coupon.agent.service;

import com.baomidou.mybatisplus.core.MybatisConfiguration;
import com.baomidou.mybatisplus.core.metadata.TableInfoHelper;
import com.campus.coupon.agent.dto.response.AgentStockSnapshotResponse;
import com.campus.coupon.agent.security.AgentApiException;
import com.campus.coupon.coupon.constant.CouponRedisKeys;
import com.campus.coupon.coupon.entity.UserCoupon;
import com.campus.coupon.coupon.mapper.UserCouponMapper;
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
import org.springframework.data.redis.core.StringRedisTemplate;
import org.springframework.data.redis.core.ValueOperations;
import org.springframework.http.HttpStatus;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertNotNull;
import static org.junit.jupiter.api.Assertions.assertNull;
import static org.junit.jupiter.api.Assertions.assertThrows;
import static org.junit.jupiter.api.Assertions.assertTrue;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.Mockito.lenient;
import static org.mockito.Mockito.when;

@ExtendWith(MockitoExtension.class)
class AgentStockServiceTest {

    @Mock
    private CouponTemplateMapper couponTemplateMapper;

    @Mock
    private UserCouponMapper userCouponMapper;

    @Mock
    private StringRedisTemplate stringRedisTemplate;

    @Mock
    private ValueOperations<String, String> valueOperations;

    @InjectMocks
    private AgentStockService agentStockService;

    private CouponTemplate template;

    @BeforeAll
    static void initTableInfo() {
        MapperBuilderAssistant assistant = new MapperBuilderAssistant(new MybatisConfiguration(), "");
        TableInfoHelper.initTableInfo(assistant, CouponTemplate.class);
        TableInfoHelper.initTableInfo(assistant, UserCoupon.class);
    }

    @BeforeEach
    void setUp() {
        template = new CouponTemplate();
        template.setId(1L);
        template.setTemplateNo("T202601");
        template.setTotalQuantity(100);
        template.setIssuedQuantity(20);
        template.setStatus(1);
        lenient().when(stringRedisTemplate.opsForValue()).thenReturn(valueOperations);
    }

    @Test
    void getStockSnapshot_present_returnsDualCountsAndRedisStock() {
        when(couponTemplateMapper.selectOne(any())).thenReturn(template);
        when(userCouponMapper.selectCount(any())).thenReturn(25L);
        when(valueOperations.get(CouponRedisKeys.stockKey(1L))).thenReturn("75");
        when(stringRedisTemplate.getExpire(CouponRedisKeys.stockKey(1L))).thenReturn(-1L);

        AgentStockSnapshotResponse resp = agentStockService.getStockSnapshot("T202601");

        assertEquals("T202601", resp.getTemplateNo());
        assertEquals(80, resp.getMysql().getDbCounterRemaining());
        assertEquals(25, resp.getMysql().getActualIssuedCount());
        assertEquals(75, resp.getMysql().getActualRemaining());
        assertEquals("PRESENT", resp.getRedis().getStatus());
        assertEquals(75, resp.getRedis().getRemainingQuantity());
        assertEquals("75", resp.getRedis().getRawValue());
        assertEquals(-1L, resp.getRedis().getTtl());
        assertNull(resp.getRedis().getErrorMessage());
        assertNotNull(resp.getCollectedAt());
    }

    @Test
    void getStockSnapshot_missingKey_returnsMissingWithMinusTwoTtlAndNullQty() {
        when(couponTemplateMapper.selectOne(any())).thenReturn(template);
        when(userCouponMapper.selectCount(any())).thenReturn(20L);
        when(valueOperations.get(CouponRedisKeys.stockKey(1L))).thenReturn(null);

        AgentStockSnapshotResponse resp = agentStockService.getStockSnapshot("T202601");

        assertEquals("MISSING", resp.getRedis().getStatus());
        assertNull(resp.getRedis().getRemainingQuantity());
        assertNull(resp.getRedis().getRawValue());
        assertEquals(-2L, resp.getRedis().getTtl());
    }

    @Test
    void getStockSnapshot_invalidValue_returnsInvalidWithNullQty() {
        when(couponTemplateMapper.selectOne(any())).thenReturn(template);
        when(userCouponMapper.selectCount(any())).thenReturn(20L);
        when(valueOperations.get(CouponRedisKeys.stockKey(1L))).thenReturn("corrupted");
        when(stringRedisTemplate.getExpire(CouponRedisKeys.stockKey(1L))).thenReturn(300L);

        AgentStockSnapshotResponse resp = agentStockService.getStockSnapshot("T202601");

        assertEquals("INVALID", resp.getRedis().getStatus());
        assertNull(resp.getRedis().getRemainingQuantity());
        assertEquals("corrupted", resp.getRedis().getRawValue());
        assertEquals(300L, resp.getRedis().getTtl());
    }

    @Test
    void getStockSnapshot_negativeValue_returnsNegativeWithNullQty() {
        when(couponTemplateMapper.selectOne(any())).thenReturn(template);
        when(userCouponMapper.selectCount(any())).thenReturn(20L);
        when(valueOperations.get(CouponRedisKeys.stockKey(1L))).thenReturn("-1");
        when(stringRedisTemplate.getExpire(CouponRedisKeys.stockKey(1L))).thenReturn(-1L);

        AgentStockSnapshotResponse resp = agentStockService.getStockSnapshot("T202601");

        assertEquals("NEGATIVE", resp.getRedis().getStatus());
        assertNull(resp.getRedis().getRemainingQuantity());
        assertEquals("-1", resp.getRedis().getRawValue());
    }

    @Test
    void getStockSnapshot_redisError_returnsErrorFactWithSanitizedSummary() {
        when(couponTemplateMapper.selectOne(any())).thenReturn(template);
        when(userCouponMapper.selectCount(any())).thenReturn(20L);
        when(valueOperations.get(CouponRedisKeys.stockKey(1L)))
                .thenThrow(new RuntimeException("auth failed password=supersecret redis://admin:uriSecret@10.0.0.1:6379"));

        AgentStockSnapshotResponse resp = agentStockService.getStockSnapshot("T202601");

        assertEquals("ERROR", resp.getRedis().getStatus());
        assertNull(resp.getRedis().getRemainingQuantity());
        assertNull(resp.getRedis().getTtl());
        assertNotNull(resp.getRedis().getErrorMessage());
        assertFalse(resp.getRedis().getErrorMessage().contains("supersecret"));
        assertFalse(resp.getRedis().getErrorMessage().contains("uriSecret"));
        assertTrue(resp.getRedis().getErrorMessage().contains("redis://***@10.0.0.1:6379"));
        assertTrue(resp.getRedis().getErrorMessage().contains("password=***"));
    }

    @Test
    void getStockSnapshot_missingTemplate_throws404() {
        when(couponTemplateMapper.selectOne(any())).thenReturn(null);

        AgentApiException ex = assertThrows(
                AgentApiException.class,
                () -> agentStockService.getStockSnapshot("NO_SUCH")
        );

        assertEquals(HttpStatus.NOT_FOUND, ex.getHttpStatus());
        assertEquals("TEMPLATE_NOT_FOUND", ex.getCode());
    }
}
