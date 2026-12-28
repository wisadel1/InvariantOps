package com.campus.coupon.agent.service;

import com.campus.coupon.agent.dto.response.AgentIssuanceAuditResponse;
import com.campus.coupon.agent.dto.response.AgentOrderAuditResponse;
import com.campus.coupon.agent.security.AgentApiException;
import com.campus.coupon.coupon.mapper.UserCouponMapper;
import com.campus.coupon.order.mapper.OrderMapper;
import com.campus.coupon.template.entity.CouponTemplate;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.extension.ExtendWith;
import org.mockito.InjectMocks;
import org.mockito.Mock;
import org.mockito.junit.jupiter.MockitoExtension;
import org.springframework.http.HttpStatus;

import java.time.Duration;
import java.time.LocalDateTime;
import java.time.ZoneOffset;
import java.util.Collections;
import java.util.HashMap;
import java.util.List;
import java.util.Map;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertThrows;
import static org.junit.jupiter.api.Assertions.assertTrue;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.ArgumentMatchers.anyInt;
import static org.mockito.ArgumentMatchers.eq;
import static org.mockito.Mockito.lenient;
import static org.mockito.Mockito.never;
import static org.mockito.Mockito.verify;
import static org.mockito.Mockito.when;
import org.mockito.ArgumentCaptor;

@ExtendWith(MockitoExtension.class)
class AgentAuditServiceTest {

    @Mock
    private AgentStockService agentStockService;

    @Mock
    private UserCouponMapper userCouponMapper;

    @Mock
    private OrderMapper orderMapper;

    @InjectMocks
    private AgentAuditService agentAuditService;

    private CouponTemplate template;

    @BeforeEach
    void setUp() {
        template = new CouponTemplate();
        template.setId(1L);
        template.setTemplateNo("T202601");
        template.setTotalQuantity(100);
        template.setIssuedQuantity(20);
        lenient().when(agentStockService.findTemplateOrThrow("T202601")).thenReturn(template);
    }

    @Test
    void auditIssuance_consistentWithRedeemedStatus_returnsConsistent() {
        when(userCouponMapper.countByStatus(1L)).thenReturn(List.of(
                Map.of("status", 0, "cnt", 12L),
                Map.of("status", 1, "cnt", 3L),
                Map.of("status", 2, "cnt", 5L)
        ));
        when(userCouponMapper.countDuplicateUserTemplateGroups(1L)).thenReturn(0L);
        when(userCouponMapper.countIssuanceAnomalies(1L)).thenReturn(0L);

        AgentIssuanceAuditResponse resp = agentAuditService.auditIssuance("T202601", 1, 20);

        assertEquals("CONSISTENT", resp.getStatus());
        assertEquals(20, resp.getActualIssuedCount());
        assertEquals(12, resp.getUnusedCount());
        assertEquals(3, resp.getLockedCount());
        assertEquals(5, resp.getRedeemedCount());
        assertEquals(0, resp.getOtherStatusCount());
        assertEquals(0, resp.getIssuanceDiff());
        assertEquals(80, resp.getActualRemaining());
        assertFalse(resp.getIsOversold());
        assertFalse(resp.getHasMore());
        assertTrue(resp.getAnomalyItems().isEmpty());
    }

    @Test
    void auditIssuance_counterLow_reportsPositiveIssuanceDiff() {
        template.setIssuedQuantity(15);
        when(userCouponMapper.countByStatus(1L)).thenReturn(List.of(
                Map.of("status", 0, "cnt", 18L),
                Map.of("status", 2, "cnt", 2L)
        ));
        when(userCouponMapper.countDuplicateUserTemplateGroups(1L)).thenReturn(0L);
        when(userCouponMapper.countIssuanceAnomalies(1L)).thenReturn(0L);

        AgentIssuanceAuditResponse resp = agentAuditService.auditIssuance("T202601", 1, 20);

        assertEquals("ANOMALY_DETECTED", resp.getStatus());
        assertEquals(5, resp.getIssuanceDiff());
        assertEquals(80, resp.getActualRemaining());
    }

    @Test
    void auditIssuance_oversoldAndOtherStatusWithPagination_setsHasMoreTrue() {
        template.setTotalQuantity(10);
        template.setIssuedQuantity(10);
        when(userCouponMapper.countByStatus(1L)).thenReturn(List.of(
                Map.of("status", 0, "cnt", 10L),
                Map.of("status", 9, "cnt", 2L)
        ));
        when(userCouponMapper.countDuplicateUserTemplateGroups(1L)).thenReturn(0L);
        when(userCouponMapper.countIssuanceAnomalies(1L)).thenReturn(2L);
        Map<String, Object> anomaly = new HashMap<>();
        anomaly.put("coupon_no", "C999");
        anomaly.put("user_id", 1001L);
        anomaly.put("status", 9);
        anomaly.put("order_no", null);
        anomaly.put("received_time", LocalDateTime.of(2026, 12, 23, 5, 0));
        anomaly.put("anomaly_reason", "UNEXPECTED_COUPON_STATUS");
        when(userCouponMapper.listIssuanceAnomalies(1L, 1, 0)).thenReturn(List.of(anomaly));

        AgentIssuanceAuditResponse resp = agentAuditService.auditIssuance("T202601", 1, 1);

        assertEquals("ANOMALY_DETECTED", resp.getStatus());
        assertTrue(resp.getIsOversold());
        assertEquals(-2, resp.getActualRemaining());
        assertEquals(2, resp.getOtherStatusCount());
        assertTrue(resp.getHasMore());
        assertEquals(1, resp.getAnomalyItems().size());
        assertEquals("UNEXPECTED_COUPON_STATUS", resp.getAnomalyItems().get(0).getAnomalyReason());
    }

    @Test
    void auditIssuance_empty_returnsZeroCounts() {
        template.setIssuedQuantity(0);
        when(userCouponMapper.countByStatus(1L)).thenReturn(Collections.emptyList());
        when(userCouponMapper.countDuplicateUserTemplateGroups(1L)).thenReturn(0L);
        when(userCouponMapper.countIssuanceAnomalies(1L)).thenReturn(0L);

        AgentIssuanceAuditResponse resp = agentAuditService.auditIssuance("T202601", 1, 20);

        assertEquals("CONSISTENT", resp.getStatus());
        assertEquals(0, resp.getActualIssuedCount());
        assertEquals(100, resp.getActualRemaining());
    }

    @Test
    void auditIssuance_invalidPagination_throws400() {
        assertEquals(HttpStatus.BAD_REQUEST,
                assertThrows(AgentApiException.class, () -> agentAuditService.auditIssuance("T202601", 0, 20))
                        .getHttpStatus());
        assertEquals(HttpStatus.BAD_REQUEST,
                assertThrows(AgentApiException.class, () -> agentAuditService.auditIssuance("T202601", 1, 101))
                        .getHttpStatus());
    }

    @Test
    void auditIssuance_hugePageNumber_shortCircuitsWithoutOverflow() {
        when(userCouponMapper.countByStatus(1L)).thenReturn(List.of(Map.of("status", 9, "cnt", 1L)));
        when(userCouponMapper.countDuplicateUserTemplateGroups(1L)).thenReturn(0L);
        when(userCouponMapper.countIssuanceAnomalies(1L)).thenReturn(1L);

        AgentIssuanceAuditResponse resp = agentAuditService.auditIssuance("T202601", Integer.MAX_VALUE, 100);

        assertEquals(1, resp.getTotalAnomalies());
        assertFalse(resp.getHasMore());
        assertTrue(resp.getAnomalyItems().isEmpty());
        verify(userCouponMapper, never()).listIssuanceAnomalies(eq(1L), anyInt(), anyInt());
    }

    @Test
    void auditOrders_passesUtcClockToExpiredOrderQueries() {
        stubAllOrderAuditEmpty();
        LocalDateTime before = LocalDateTime.now(ZoneOffset.UTC);

        agentAuditService.auditOrders("T202601", 20);

        ArgumentCaptor<LocalDateTime> utcCaptor = ArgumentCaptor.forClass(LocalDateTime.class);
        verify(orderMapper).countExpiredCreatedOrders(eq(1L), utcCaptor.capture());
        LocalDateTime after = LocalDateTime.now(ZoneOffset.UTC);
        LocalDateTime passed = utcCaptor.getValue();
        assertTrue(Duration.between(before, passed).toMillis() >= -1000
                        && Duration.between(passed, after).toMillis() >= -1000,
                "Expected UTC clock between " + before + " and " + after + ", got " + passed);
    }

    @Test
    void auditOrders_cleanThreeState_returnsConsistent() {
        stubAllOrderAuditEmpty();

        AgentOrderAuditResponse resp = agentAuditService.auditOrders("T202601", 20);

        assertEquals("CONSISTENT", resp.getStatus());
        assertEquals(0, resp.getZombieLockedCoupons().getCount());
        assertEquals(0, resp.getUnlockedActiveOrderCoupons().getCount());
        assertEquals(0, resp.getPaidNotRedeemedCoupons().getCount());
        assertEquals(0, resp.getRedeemedWithoutPaidOrder().getCount());
        assertEquals(0, resp.getDuplicateBoundCoupons().getCount());
        assertEquals(0, resp.getUserMismatchItems().getCount());
        assertEquals(0, resp.getExpiredCreatedOrders().getCount());
    }

    @Test
    void auditOrders_allSevenCategoriesAndTruncation_detectedCorrectly() {
        when(userCouponMapper.countZombieLockedCoupons(1L)).thenReturn(2L);
        when(userCouponMapper.listZombieLockedCoupons(1L, 2)).thenReturn(List.of(
                Map.of("couponNo", "C1", "orderNo", "O1", "orderStatus", "CANCELLED"),
                Map.of("couponNo", "C1b", "orderNo", "O1b", "orderStatus", "CANCELLED")
        ));
        when(orderMapper.countUnlockedActiveOrderCoupons(1L)).thenReturn(1L);
        Map<String, Object> unlocked = new HashMap<>();
        unlocked.put("orderNo", "O2");
        unlocked.put("couponNo", "C2");
        unlocked.put("orderStatus", "CREATED");
        unlocked.put("couponStatus", 0);
        unlocked.put("couponOrderNo", null);
        when(orderMapper.listUnlockedActiveOrderCoupons(1L, 2)).thenReturn(List.of(unlocked));

        when(orderMapper.countPaidNotRedeemedCoupons(1L)).thenReturn(1L);
        when(orderMapper.listPaidNotRedeemedCoupons(1L, 2)).thenReturn(List.of(
                Map.of("orderNo", "O3", "couponNo", "C3", "couponStatus", 1,
                        "paidAt", LocalDateTime.of(2026, 12, 23, 5, 10))
        ));
        when(userCouponMapper.countRedeemedWithoutPaidOrder(1L)).thenReturn(1L);
        when(userCouponMapper.listRedeemedWithoutPaidOrder(1L, 2)).thenReturn(List.of(
                Map.of("couponNo", "C4", "orderNo", "O4", "orderStatus", "CANCELLED")
        ));
        when(orderMapper.countDuplicateBoundCoupons(1L)).thenReturn(1L);
        when(orderMapper.listDuplicateBoundCoupons(1L, 2)).thenReturn(List.of(
                Map.of("couponNo", "C5", "orderCount", 2L, "sampleOrderNos", "O5,O6")
        ));
        when(orderMapper.countUserMismatchItems(1L)).thenReturn(1L);
        when(orderMapper.listUserMismatchItems(1L, 2)).thenReturn(List.of(
                Map.of("orderNo", "O7", "couponNo", "C7", "orderUserId", 101L, "couponUserId", 102L)
        ));
        when(orderMapper.countExpiredCreatedOrders(eq(1L), any())).thenReturn(1L);
        when(orderMapper.listExpiredCreatedOrders(eq(1L), any(), eq(2))).thenReturn(List.of(
                Map.of("orderNo", "O8", "couponNo", "C8",
                        "expireTime", LocalDateTime.of(2026, 12, 23, 4, 0))
        ));

        AgentOrderAuditResponse resp = agentAuditService.auditOrders("T202601", 1);

        assertEquals("ANOMALY_DETECTED", resp.getStatus());
        assertEquals(2, resp.getZombieLockedCoupons().getCount());
        assertTrue(resp.getZombieLockedCoupons().getHasMore());
        assertEquals(1, resp.getZombieLockedCoupons().getItems().size());
        assertEquals("C2", resp.getUnlockedActiveOrderCoupons().getItems().get(0).getCouponNo());
        assertEquals("O3", resp.getPaidNotRedeemedCoupons().getItems().get(0).getOrderNo());
        assertEquals("CANCELLED", resp.getRedeemedWithoutPaidOrder().getItems().get(0).getOrderStatus());
        assertEquals(List.of("O5", "O6"), resp.getDuplicateBoundCoupons().getItems().get(0).getSampleOrderNos());
        assertEquals(101L, resp.getUserMismatchItems().getItems().get(0).getOrderUserId());
        assertEquals("O8", resp.getExpiredCreatedOrders().getItems().get(0).getOrderNo());
    }

    @Test
    void auditOrders_invalidSampleLimit_throws400() {
        assertEquals(HttpStatus.BAD_REQUEST,
                assertThrows(AgentApiException.class, () -> agentAuditService.auditOrders("T202601", 0))
                        .getHttpStatus());
        assertEquals(HttpStatus.BAD_REQUEST,
                assertThrows(AgentApiException.class, () -> agentAuditService.auditOrders("T202601", 51))
                        .getHttpStatus());
    }

    private void stubAllOrderAuditEmpty() {
        when(userCouponMapper.countZombieLockedCoupons(1L)).thenReturn(0L);
        when(userCouponMapper.listZombieLockedCoupons(1L, 21)).thenReturn(Collections.emptyList());
        when(orderMapper.countUnlockedActiveOrderCoupons(1L)).thenReturn(0L);
        when(orderMapper.listUnlockedActiveOrderCoupons(1L, 21)).thenReturn(Collections.emptyList());
        when(orderMapper.countPaidNotRedeemedCoupons(1L)).thenReturn(0L);
        when(orderMapper.listPaidNotRedeemedCoupons(1L, 21)).thenReturn(Collections.emptyList());
        when(userCouponMapper.countRedeemedWithoutPaidOrder(1L)).thenReturn(0L);
        when(userCouponMapper.listRedeemedWithoutPaidOrder(1L, 21)).thenReturn(Collections.emptyList());
        when(orderMapper.countDuplicateBoundCoupons(1L)).thenReturn(0L);
        when(orderMapper.listDuplicateBoundCoupons(1L, 21)).thenReturn(Collections.emptyList());
        when(orderMapper.countUserMismatchItems(1L)).thenReturn(0L);
        when(orderMapper.listUserMismatchItems(1L, 21)).thenReturn(Collections.emptyList());
        when(orderMapper.countExpiredCreatedOrders(eq(1L), any())).thenReturn(0L);
        when(orderMapper.listExpiredCreatedOrders(eq(1L), any(), eq(21))).thenReturn(Collections.emptyList());
    }
}
