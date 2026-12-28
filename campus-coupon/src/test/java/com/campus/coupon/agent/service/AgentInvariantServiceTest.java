package com.campus.coupon.agent.service;

import com.campus.coupon.agent.dto.response.AgentInvariantVerifyResponse;
import com.campus.coupon.agent.dto.response.AgentIssuanceAuditResponse;
import com.campus.coupon.agent.dto.response.AgentOrderAuditResponse;
import com.campus.coupon.agent.dto.response.AgentOrderAuditResponse.AnomalyBucket;
import com.campus.coupon.agent.dto.response.AgentStockSnapshotResponse;
import com.campus.coupon.agent.dto.response.AgentStockSnapshotResponse.MySqlStock;
import com.campus.coupon.agent.dto.response.AgentStockSnapshotResponse.RedisStock;
import com.campus.coupon.agent.security.AgentApiException;
import com.campus.coupon.common.TraceIdFilter;
import com.campus.coupon.template.entity.CouponTemplate;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.extension.ExtendWith;
import org.mockito.InjectMocks;
import org.mockito.Mock;
import org.mockito.junit.jupiter.MockitoExtension;
import org.slf4j.MDC;
import org.springframework.http.HttpStatus;

import java.util.List;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertThrows;
import static org.junit.jupiter.api.Assertions.assertTrue;
import static org.mockito.Mockito.lenient;
import static org.mockito.Mockito.when;

@ExtendWith(MockitoExtension.class)
class AgentInvariantServiceTest {

    @Mock
    private AgentStockService agentStockService;

    @Mock
    private AgentAuditService agentAuditService;

    @InjectMocks
    private AgentInvariantService agentInvariantService;

    private CouponTemplate template;

    @BeforeEach
    void setUp() {
        MDC.put(TraceIdFilter.MDC_TRACE_ID_KEY, "diag-verify-01");
        template = new CouponTemplate();
        template.setId(1L);
        template.setTemplateNo("T202601");
        template.setTotalQuantity(100);
        template.setIssuedQuantity(20);
        lenient().when(agentStockService.findTemplateOrThrow("T202601")).thenReturn(template);
        lenient().when(agentAuditService.auditIssuance(template, 1, 20)).thenReturn(cleanIssuance(20, 20, false));
        lenient().when(agentAuditService.auditOrders(template, 20)).thenReturn(cleanOrders());
    }

    @AfterEach
    void tearDown() {
        MDC.clear();
    }

    @Test
    void verify_healthyConsistent_returnsPassAndEchoesTraceId() {
        when(agentStockService.getStockSnapshot(template)).thenReturn(snap(80, 80, "PRESENT", 80, "80"));

        AgentInvariantVerifyResponse resp = agentInvariantService.verify("T202601", 3, 0);

        assertEquals("PASS", resp.getOverallStatus());
        assertEquals("CONSISTENT", resp.getStability().getStatus());
        assertEquals("diag-verify-01", resp.getTraceId());
        assertTrue(resp.getVerificationId().startsWith("ver_"));
        assertTrue(resp.getViolatedInvariants().isEmpty());
        assertEquals(3, resp.getSamplesDetail().size());
        assertEquals(List.of("STOCK_CONSISTENCY", "ISSUANCE_CONSISTENCY", "ORDER_COUPON_BINDING"),
                resp.getChecks().stream().map(AgentInvariantVerifyResponse.InvariantCheckItem::getInvariantId).toList());
    }

    @Test
    void verify_transientConverged_returnsPass() {
        when(agentStockService.getStockSnapshot(template)).thenReturn(
                snap(80, 80, "PRESENT", 79, "79"),
                snap(80, 80, "PRESENT", 80, "80"),
                snap(80, 80, "PRESENT", 80, "80")
        );

        AgentInvariantVerifyResponse resp = agentInvariantService.verify("T202601", 3, 0);

        assertEquals("PASS", resp.getOverallStatus());
        assertEquals("CONVERGED", resp.getStability().getStatus());
    }

    @Test
    void verify_samplesLessThan3_stockInconclusiveButIssuanceStillChecked() {
        when(agentStockService.getStockSnapshot(template)).thenReturn(snap(80, 80, "PRESENT", 80, "80"));

        AgentInvariantVerifyResponse resp = agentInvariantService.verify("T202601", 2, 0);

        assertEquals("INCONCLUSIVE", resp.getOverallStatus());
        assertEquals("INSUFFICIENT_SAMPLES", resp.getStability().getStatus());
        assertTrue(resp.getRootCauseCodes().contains("SAMPLING_INCONCLUSIVE"));
        assertEquals("PASS", resp.getChecks().get(1).getStatus());
        assertEquals("PASS", resp.getChecks().get(2).getStatus());
    }

    @Test
    void pendingReservationsPreventLeakDiagnosis() {
        when(agentStockService.getStockSnapshot(template)).thenReturn(snap(80, 80, "PRESENT", 75, "75"));
        when(agentStockService.inspectGap("T202601", 75, 80))
                .thenReturn(new AgentStockService.Gap(null, 5), new AgentStockService.Gap(null, -1));
        for (int i = 0; i < 2; i++) {
            var result = agentInvariantService.verify("T202601", 3, 0);
            assertEquals("INCONCLUSIVE", result.getOverallStatus());
            assertEquals(false, result.getRootCauseCodes().contains("REDIS_PRE_DEDUCT_LEAK"));
        }
    }

    @Test
    void verify_preDeductLeak_returnsFailWithRootCause() {
        when(agentStockService.inspectGap("T202601", 75, 80))
                .thenReturn(new AgentStockService.Gap("STOCK_GUARD:1:test:0", 0));
        when(agentStockService.getStockSnapshot(template)).thenReturn(snap(80, 80, "PRESENT", 75, "75"));

        AgentInvariantVerifyResponse resp = agentInvariantService.verify("T202601", 3, 0);

        assertEquals("FAIL", resp.getOverallStatus());
        assertEquals("PERSISTENT_MISMATCH", resp.getStability().getStatus());
        assertTrue(resp.getViolatedInvariants().contains("STOCK_CONSISTENCY"));
        assertTrue(resp.getRootCauseCodes().contains("REDIS_PRE_DEDUCT_LEAK"));
    }

    @Test
    void verify_dbCounterDriftWhenRedisMatchesActual_warnsNeverRaiseRedis() {
        when(agentStockService.getStockSnapshot(template)).thenReturn(snap(85, 80, "PRESENT", 80, "80"));
        when(agentAuditService.auditIssuance(template, 1, 20)).thenReturn(cleanIssuance(15, 20, false));

        AgentInvariantVerifyResponse resp = agentInvariantService.verify("T202601", 3, 0);

        assertEquals("FAIL", resp.getOverallStatus());
        assertTrue(resp.getRootCauseCodes().contains("DB_ISSUED_COUNTER_DRIFT"));
        assertTrue(resp.getSuggestedActions().stream().anyMatch(a -> a.contains("严禁调高 Redis")));
    }

    @Test
    void verify_redisHigherThanActualEvenWhenCounterMatchesRedis_reportsCriticalOverAllocation() {
        // total=100, dbCounterRemaining=85 (issued=15), actualRemaining=80 (actualIssued=20), redis=85
        when(agentStockService.getStockSnapshot(template)).thenReturn(snap(85, 80, "PRESENT", 85, "85"));
        when(agentAuditService.auditIssuance(template, 1, 20)).thenReturn(cleanIssuance(15, 20, false));

        AgentInvariantVerifyResponse resp = agentInvariantService.verify("T202601", 3, 0);

        assertEquals("FAIL", resp.getOverallStatus());
        assertEquals("CRITICAL", resp.getChecks().get(0).getSeverity());
        assertTrue(resp.getRootCauseCodes().contains("REDIS_OVER_ALLOCATED_RISK"));
        assertTrue(resp.getRootCauseCodes().contains("DB_ISSUED_COUNTER_DRIFT"));
        assertTrue(resp.getSuggestedActions().stream().anyMatch(a -> a.contains("高危") && a.contains("严禁调高 Redis")));
    }

    @Test
    void verify_orderBindingRootCauseCodes_matchCanonicalEnum() {
        when(agentStockService.getStockSnapshot(template)).thenReturn(snap(80, 80, "PRESENT", 80, "80"));
        AgentOrderAuditResponse orders = cleanOrders();
        orders.setStatus("ANOMALY_DETECTED");
        orders.setZombieLockedCoupons(new AnomalyBucket<>(1, false, List.of()));
        orders.setRedeemedWithoutPaidOrder(new AnomalyBucket<>(1, false, List.of()));
        orders.setDuplicateBoundCoupons(new AnomalyBucket<>(1, false, List.of()));
        orders.setExpiredCreatedOrders(new AnomalyBucket<>(1, false, List.of()));
        when(agentAuditService.auditOrders(template, 20)).thenReturn(orders);

        AgentInvariantVerifyResponse resp = agentInvariantService.verify("T202601", 3, 0);

        assertEquals("FAIL", resp.getOverallStatus());
        assertTrue(resp.getRootCauseCodes().containsAll(List.of(
                "ZOMBIE_COUPON_LOCK",
                "REDEEMED_COUPON_INVALID_ORDER",
                "DUPLICATE_COUPON_ORDER_BINDING",
                "EXPIRED_CREATED_ORDER_STUCK"
        )));
    }

    @Test
    void verify_overAllocatedRiskAndOversold_reportsCriticalCauses() {
        when(agentStockService.getStockSnapshot(template)).thenReturn(snap(80, 80, "PRESENT", 85, "85"));
        when(agentAuditService.auditIssuance(template, 1, 20)).thenReturn(cleanIssuance(20, 105, true));

        AgentInvariantVerifyResponse resp = agentInvariantService.verify("T202601", 3, 0);

        assertEquals("FAIL", resp.getOverallStatus());
        assertTrue(resp.getRootCauseCodes().contains("REDIS_OVER_ALLOCATED_RISK"));
        assertTrue(resp.getRootCauseCodes().contains("COUPON_OVERSOLD"));
    }

    @Test
    void verify_redisMissingInvalidNegativeError_mapPerContract() {
        when(agentStockService.getStockSnapshot(template)).thenReturn(snap(80, 80, "MISSING", null, null));
        AgentInvariantVerifyResponse missing = agentInvariantService.verify("T202601", 3, 0);
        assertEquals("FAIL", missing.getOverallStatus());
        assertEquals("PERSISTENT_REDIS_KEY_MISSING", missing.getStability().getStatus());
        assertTrue(missing.getRootCauseCodes().contains("REDIS_KEY_MISSING"));

        when(agentStockService.getStockSnapshot(template)).thenReturn(snap(80, 80, "INVALID", null, "abc"));
        AgentInvariantVerifyResponse invalid = agentInvariantService.verify("T202601", 3, 0);
        assertEquals("FAIL", invalid.getOverallStatus());
        assertEquals("PERSISTENT_REDIS_INVALID", invalid.getStability().getStatus());
        assertTrue(invalid.getRootCauseCodes().contains("REDIS_VALUE_INVALID"));

        when(agentStockService.getStockSnapshot(template)).thenReturn(snap(80, 80, "NEGATIVE", null, "-3"));
        AgentInvariantVerifyResponse negative = agentInvariantService.verify("T202601", 3, 0);
        assertEquals("FAIL", negative.getOverallStatus());
        assertEquals("PERSISTENT_REDIS_NEGATIVE", negative.getStability().getStatus());
        assertTrue(negative.getRootCauseCodes().contains("REDIS_STOCK_NEGATIVE"));

        when(agentStockService.getStockSnapshot(template)).thenReturn(snap(80, 80, "ERROR", null, null));
        AgentInvariantVerifyResponse error = agentInvariantService.verify("T202601", 3, 0);
        assertEquals("INCONCLUSIVE", error.getOverallStatus());
        assertEquals("PERSISTENT_REDIS_ERROR", error.getStability().getStatus());
        assertTrue(error.getRootCauseCodes().contains("REDIS_READ_ERROR"));
    }

    @Test
    void verify_mixedSamples_returnsInconclusive() {
        when(agentStockService.getStockSnapshot(template)).thenReturn(
                snap(80, 80, "PRESENT", 80, "80"),
                snap(80, 80, "PRESENT", 79, "79"),
                snap(80, 80, "PRESENT", 78, "78")
        );

        AgentInvariantVerifyResponse resp = agentInvariantService.verify("T202601", 3, 0);

        assertEquals("INCONCLUSIVE", resp.getOverallStatus());
        assertEquals("INCONCLUSIVE", resp.getStability().getStatus());
        assertTrue(resp.getRootCauseCodes().contains("SAMPLING_INCONCLUSIVE"));
    }

    @Test
    void verify_paidNotRedeemed_failsOrderBindingInvariant() {
        when(agentStockService.getStockSnapshot(template)).thenReturn(snap(80, 80, "PRESENT", 80, "80"));
        AgentOrderAuditResponse orders = cleanOrders();
        orders.setStatus("ANOMALY_DETECTED");
        orders.setPaidNotRedeemedCoupons(new AnomalyBucket<>(1, false, List.of()));
        when(agentAuditService.auditOrders(template, 20)).thenReturn(orders);

        AgentInvariantVerifyResponse resp = agentInvariantService.verify("T202601", 3, 0);

        assertEquals("FAIL", resp.getOverallStatus());
        assertTrue(resp.getViolatedInvariants().contains("ORDER_COUPON_BINDING"));
        assertTrue(resp.getRootCauseCodes().contains("PAID_ORDER_COUPON_NOT_REDEEMED"));
    }

    @Test
    void verify_invalidQueryParams_throws400() {
        assertEquals(HttpStatus.BAD_REQUEST,
                assertThrows(AgentApiException.class, () -> agentInvariantService.verify("T202601", 0, 0))
                        .getHttpStatus());
        assertEquals(HttpStatus.BAD_REQUEST,
                assertThrows(AgentApiException.class, () -> agentInvariantService.verify("T202601", 6, 0))
                        .getHttpStatus());
        assertEquals(HttpStatus.BAD_REQUEST,
                assertThrows(AgentApiException.class, () -> agentInvariantService.verify("T202601", 3, 3001))
                        .getHttpStatus());
    }

    private AgentStockSnapshotResponse snap(
            int dbCounterRemaining,
            int actualRemaining,
            String redisStatus,
            Integer redisRemaining,
            String rawValue
    ) {
        return new AgentStockSnapshotResponse(
                "T202601",
                1L,
                1,
                new MySqlStock(100, 100 - dbCounterRemaining, dbCounterRemaining, 100 - actualRemaining, actualRemaining),
                new RedisStock("coupon:stock:1", redisStatus, redisRemaining, rawValue, -1L, null),
                "2026-12-23T06:30:00Z"
        );
    }

    private AgentIssuanceAuditResponse cleanIssuance(int templateIssued, int actualIssued, boolean oversold) {
        return new AgentIssuanceAuditResponse(
                "T202601",
                templateIssued == actualIssued && !oversold ? "CONSISTENT" : "ANOMALY_DETECTED",
                100,
                templateIssued,
                actualIssued,
                actualIssued,
                0,
                0,
                0,
                actualIssued - templateIssued,
                100 - actualIssued,
                oversold,
                0,
                1,
                20,
                0,
                false,
                List.of(),
                "2026-12-23T06:30:00Z"
        );
    }

    private AgentOrderAuditResponse cleanOrders() {
        return new AgentOrderAuditResponse(
                "T202601",
                "CONSISTENT",
                new AnomalyBucket<>(0, false, List.of()),
                new AnomalyBucket<>(0, false, List.of()),
                new AnomalyBucket<>(0, false, List.of()),
                new AnomalyBucket<>(0, false, List.of()),
                new AnomalyBucket<>(0, false, List.of()),
                new AnomalyBucket<>(0, false, List.of()),
                new AnomalyBucket<>(0, false, List.of()),
                "2026-12-23T06:30:00Z"
        );
    }
}
