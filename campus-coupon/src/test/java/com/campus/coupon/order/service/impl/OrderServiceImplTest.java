package com.campus.coupon.order.service.impl;

import com.baomidou.mybatisplus.core.MybatisConfiguration;
import com.baomidou.mybatisplus.core.conditions.update.LambdaUpdateWrapper;
import com.baomidou.mybatisplus.core.metadata.TableInfoHelper;
import com.campus.coupon.agent.client.InvariantOpsAlertClient;
import com.campus.coupon.common.BusinessException;
import com.campus.coupon.common.ErrorCode;
import com.campus.coupon.coupon.entity.UserCoupon;
import com.campus.coupon.coupon.mapper.UserCouponMapper;
import com.campus.coupon.order.constant.OrderStatus;
import com.campus.coupon.order.dto.OrderCreateRequest;
import com.campus.coupon.order.dto.OrderResponse;
import com.campus.coupon.order.entity.Order;
import com.campus.coupon.order.mapper.OrderMapper;
import com.campus.coupon.template.entity.CouponTemplate;
import com.campus.coupon.template.mapper.CouponTemplateMapper;
import org.apache.ibatis.builder.MapperBuilderAssistant;
import org.junit.jupiter.api.BeforeAll;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.extension.ExtendWith;
import org.mockito.ArgumentCaptor;
import org.mockito.InjectMocks;
import org.mockito.Mock;
import org.mockito.junit.jupiter.MockitoExtension;
import org.springframework.transaction.TransactionStatus;
import org.springframework.transaction.support.TransactionCallback;
import org.springframework.transaction.support.TransactionTemplate;

import java.time.LocalDateTime;
import java.time.ZoneOffset;
import java.util.function.Consumer;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertNotNull;
import static org.junit.jupiter.api.Assertions.assertThrows;
import static org.junit.jupiter.api.Assertions.assertTrue;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.ArgumentMatchers.eq;
import static org.mockito.Mockito.doAnswer;
import static org.mockito.Mockito.lenient;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.never;
import static org.mockito.Mockito.verify;
import static org.mockito.Mockito.when;

@ExtendWith(MockitoExtension.class)
class OrderServiceImplTest {

    @Mock
    private OrderMapper orderMapper;

    @Mock
    private UserCouponMapper userCouponMapper;

    @Mock
    private OrderTokenConsumer orderTokenConsumer;

    @Mock
    private TransactionTemplate transactionTemplate;

    @Mock
    private CouponTemplateMapper couponTemplateMapper;

    @Mock
    private InvariantOpsAlertClient alertClient;

    @InjectMocks
    private OrderServiceImpl orderService;

    private OrderCreateRequest request;
    private UserCoupon availableCoupon;

    @BeforeAll
    static void initMybatisPlusTableInfo() {
        MapperBuilderAssistant assistant = new MapperBuilderAssistant(new MybatisConfiguration(), "");
        TableInfoHelper.initTableInfo(assistant, Order.class);
        TableInfoHelper.initTableInfo(assistant, UserCoupon.class);
    }

    @BeforeEach
    void setUp() {
        request = new OrderCreateRequest();
        request.setUserId(1001L);
        request.setCouponNo("C1001");
        request.setToken("tok_1");

        availableCoupon = new UserCoupon();
        availableCoupon.setId(1L);
        availableCoupon.setCouponNo("C1001");
        availableCoupon.setTemplateId(10L);
        availableCoupon.setUserId(1001L);
        availableCoupon.setStatus(0);
        availableCoupon.setExpireTime(LocalDateTime.now(ZoneOffset.UTC).plusDays(1));

        lenient().doAnswer(invocation -> {
            Consumer<TransactionStatus> action = invocation.getArgument(0);
            action.accept(mock(TransactionStatus.class));
            return null;
        }).when(transactionTemplate).executeWithoutResult(any());

        lenient().doAnswer(invocation -> {
            TransactionCallback<Boolean> action = invocation.getArgument(0);
            return action.doInTransaction(mock(TransactionStatus.class));
        }).when(transactionTemplate).execute(any());
    }

    @Test
    void createOrder_success_locksCouponAndInsertsOrder() {
        when(userCouponMapper.selectOne(any())).thenReturn(availableCoupon);
        when(userCouponMapper.update(eq(null), any())).thenReturn(1);
        when(orderMapper.insert(any(Order.class))).thenReturn(1);

        OrderResponse response = orderService.createOrder(request);

        assertNotNull(response.getOrderNo());
        assertEquals(OrderStatus.CREATED, response.getStatus());
        verify(orderTokenConsumer).consumerOrThrow(1001L, "tok_1");
        verify(orderMapper).insert(any(Order.class));
    }

    @Test
    void createOrder_expiredCoupon_throwsUserCouponExpired() {
        availableCoupon.setExpireTime(LocalDateTime.now(ZoneOffset.UTC).minusMinutes(5));
        when(userCouponMapper.selectOne(any())).thenReturn(availableCoupon);

        BusinessException ex = assertThrows(
                BusinessException.class,
                () -> orderService.createOrder(request)
        );

        assertEquals(ErrorCode.USER_COUPON_EXPIRED.getCode(), ex.getCode());
        verify(orderMapper, never()).insert(any(Order.class));
    }

    @Test
    void cancelOrder_success_releasesCoupon() {
        Order order = new Order();
        order.setOrderNo("0123");
        order.setStatus(OrderStatus.CREATED);
        when(orderMapper.selectOne(any())).thenReturn(order);
        when(orderMapper.update(eq(null), any())).thenReturn(1);
        when(userCouponMapper.update(eq(null), any())).thenReturn(1);

        boolean cancelled = orderService.cancelOrder("0123", "TIMEOUT");

        assertTrue(cancelled);
    }

    @Test
    void cancelOrder_notCreated_returnsFalseWithoutTouchingCoupon() {
        Order order = new Order();
        order.setOrderNo("0123");
        order.setStatus(OrderStatus.PAID);
        when(orderMapper.selectOne(any())).thenReturn(order);
        when(orderMapper.update(eq(null), any())).thenReturn(0);

        boolean cancelled = orderService.cancelOrder("0123", "USER");

        assertFalse(cancelled);
        verify(userCouponMapper, never()).update(eq(null), any());
    }

    @Test
    void cancelOrder_couponRollbackFails_throwsToRollbackTransaction() {
        Order order = new Order();
        order.setOrderNo("0123");
        order.setStatus(OrderStatus.CREATED);
        when(orderMapper.selectOne(any())).thenReturn(order);
        when(orderMapper.update(eq(null), any())).thenReturn(1);
        when(userCouponMapper.update(eq(null), any())).thenReturn(0);

        BusinessException ex = assertThrows(
                BusinessException.class,
                () -> orderService.cancelOrder("0123", "TIMEOUT")
        );

        assertEquals(ErrorCode.ORDER_COUPON_ROLLBACK_FAILED.getCode(), ex.getCode());
    }

    @Test
    void handlePayCallback_createdOrder_returnsPaidAndRedeemsCouponPreservingOrderNo() {
        when(orderMapper.update(eq(null), any())).thenReturn(1);
        when(userCouponMapper.update(eq(null), any())).thenReturn(1);

        String result = orderService.handlePayCallback("0123");

        assertEquals("PAID", result);
        verify(transactionTemplate).execute(any());
        verify(orderMapper, never()).selectOne(any());

        @SuppressWarnings("unchecked")
        ArgumentCaptor<LambdaUpdateWrapper<UserCoupon>> couponCaptor =
                ArgumentCaptor.forClass(LambdaUpdateWrapper.class);
        verify(userCouponMapper).update(eq(null), couponCaptor.capture());
        LambdaUpdateWrapper<UserCoupon> wrapper = couponCaptor.getValue();
        String sqlSet = wrapper.getSqlSet();
        String sqlSegment = wrapper.getSqlSegment();
        assertNotNull(sqlSet);
        assertTrue(sqlSet.contains("status="), "sqlSet should update status: " + sqlSet);
        assertFalse(sqlSet.contains("order_no"), "sqlSet must NOT clear order_no: " + sqlSet);
        assertTrue(sqlSegment.contains("order_no"), "sqlSegment should filter by order_no: " + sqlSegment);
        assertTrue(sqlSegment.contains("status"), "sqlSegment should filter by status: " + sqlSegment);
        assertTrue(wrapper.getParamNameValuePairs().containsValue(2),
                "Expected status=2 in params: " + wrapper.getParamNameValuePairs());
        assertTrue(wrapper.getParamNameValuePairs().containsValue(1),
                "Expected CAS condition status=1 in params: " + wrapper.getParamNameValuePairs());
        assertTrue(wrapper.getParamNameValuePairs().containsValue("0123"),
                "Expected order_no='0123' in params: " + wrapper.getParamNameValuePairs());
    }

    @Test
    void handlePayCallback_couponRedeemFails_alertsAndThrowsToRollback() {
        when(orderMapper.update(eq(null), any())).thenReturn(1);
        when(userCouponMapper.update(eq(null), any())).thenReturn(0);
        Order order = new Order();
        order.setOrderNo("0123");
        order.setTemplateId(10L);
        order.setCouponNo("C1001");
        order.setStatus(OrderStatus.PAID);
        when(orderMapper.selectOne(any())).thenReturn(order);
        CouponTemplate template = new CouponTemplate();
        template.setId(10L);
        template.setTemplateNo("T202601");
        when(couponTemplateMapper.selectById(10L)).thenReturn(template);

        BusinessException ex = assertThrows(
                BusinessException.class,
                () -> orderService.handlePayCallback("0123")
        );

        assertEquals(ErrorCode.ORDER_COUPON_REDEEM_FAILED.getCode(), ex.getCode());
        verify(transactionTemplate).execute(any());
        verify(alertClient).reportAnomalyAsync(
                eq("ORDER_SERVICE"),
                eq("ORDER_REDEEM_FAILED"),
                eq("T202601"),
                eq("CRITICAL"),
                any(),
                any()
        );
    }

    @Test
    void handlePayCallback_duplicatePaid_returnsIdempotentPaid() {
        when(orderMapper.update(eq(null), any())).thenReturn(0);
        Order paid = new Order();
        paid.setOrderNo("0123");
        paid.setStatus(OrderStatus.PAID);
        when(orderMapper.selectOne(any())).thenReturn(paid);

        String result = orderService.handlePayCallback("0123");

        assertEquals("PAID", result);
        verify(userCouponMapper, never()).update(eq(null), any());
        verify(alertClient, never()).reportAnomalyAsync(any(), any(), any(), any(), any(), any());
    }

    @Test
    void handlePayCallback_cancelledOrder_returnsRefundRequiredWithoutResurrecting() {
        when(orderMapper.update(eq(null), any())).thenReturn(0);
        Order cancelled = new Order();
        cancelled.setOrderNo("0123");
        cancelled.setTemplateId(10L);
        cancelled.setCouponNo("C1001");
        cancelled.setStatus(OrderStatus.CANCELLED);
        when(orderMapper.selectOne(any())).thenReturn(cancelled);
        CouponTemplate template = new CouponTemplate();
        template.setId(10L);
        template.setTemplateNo("T202601");
        when(couponTemplateMapper.selectById(10L)).thenReturn(template);

        String result = orderService.handlePayCallback("0123");

        assertEquals("REFUND_REQUIRED", result);
        verify(alertClient).reportAnomalyAsync(
                eq("ORDER_SERVICE"),
                eq("ORDER_REFUND_REQUIRED"),
                eq("T202601"),
                eq("CRITICAL"),
                any(),
                any()
        );
    }

    @Test
    void handlePayCallback_missingOrder_throwsOrderNotFound() {
        when(orderMapper.update(eq(null), any())).thenReturn(0);
        when(orderMapper.selectOne(any())).thenReturn(null);

        BusinessException ex = assertThrows(
                BusinessException.class,
                () -> orderService.handlePayCallback("0999")
        );

        assertEquals(ErrorCode.ORDER_NOT_FOUND.getCode(), ex.getCode());
    }
}
