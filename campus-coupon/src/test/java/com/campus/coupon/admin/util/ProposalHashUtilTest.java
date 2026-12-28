package com.campus.coupon.admin.util;

import com.campus.coupon.admin.enums.ProposalStatus;
import org.junit.jupiter.api.Test;

import java.time.LocalDateTime;
import java.util.Arrays;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertNotEquals;
import static org.junit.jupiter.api.Assertions.assertTrue;

class ProposalHashUtilTest {

    @Test
    void computeHash_isDeterministicAcrossCollectionOrder() {
        LocalDateTime expires = LocalDateTime.of(2026, 12, 23, 7, 30, 0, 999_000_000);

        String h1 = ProposalHashUtil.computeHash(
                "diag_1", "trace_1", "T1", "STOCK_CONSISTENCY", "ALIGN_REDIS_STOCK",
                75, 80, 80, 80,
                List.of("B", "A", "A"),
                List.of("E2", "E1"),
                "HIGH", "summary",
                List.of("P2", "P1"),
                List.of("C2", "C1"),
                expires
        );
        String h2 = ProposalHashUtil.computeHash(
                "diag_1", "trace_1", "T1", "STOCK_CONSISTENCY", "ALIGN_REDIS_STOCK",
                75, 80, 80, 80,
                List.of("A", "B"),
                List.of("E1", "E2"),
                "HIGH", "summary",
                List.of("P1", "P2"),
                List.of("C1", "C2"),
                LocalDateTime.of(2026, 12, 23, 7, 30, 0)
        );

        assertTrue(h1.startsWith("sha256:"));
        assertEquals(h1, h2);
    }

    @Test
    void computeHash_changesWhenAnySafetyFieldChanges() {
        LocalDateTime expires = LocalDateTime.of(2026, 12, 23, 7, 30, 0);
        String base = ProposalHashUtil.computeHash(
                "diag_1", "trace_1", "T1", "STOCK_CONSISTENCY", "ALIGN_REDIS_STOCK",
                75, 80, 80, 80,
                List.of("REDIS_PRE_DEDUCT_LEAK"), List.of("E1"),
                "HIGH", "summary",
                List.of("DO_NOT_TOUCH_DB"), List.of("CHECK_MQ"),
                expires
        );

        assertNotEquals(base, ProposalHashUtil.computeHash(
                "diag_1", "trace_2", "T1", "STOCK_CONSISTENCY", "ALIGN_REDIS_STOCK",
                75, 80, 80, 80,
                List.of("REDIS_PRE_DEDUCT_LEAK"), List.of("E1"),
                "HIGH", "summary",
                List.of("DO_NOT_TOUCH_DB"), List.of("CHECK_MQ"),
                expires
        ));
        assertNotEquals(base, ProposalHashUtil.computeHash(
                "diag_1", "trace_1", "T1", "STOCK_CONSISTENCY", "ALIGN_REDIS_STOCK",
                75, 80, 80, 80,
                List.of("REDIS_PRE_DEDUCT_LEAK"), List.of("E1"),
                "HIGH", "summary-tweaked",
                List.of("DO_NOT_TOUCH_DB"), List.of("CHECK_MQ"),
                expires
        ));
        assertNotEquals(base, ProposalHashUtil.computeHash(
                "diag_1", "trace_1", "T1", "STOCK_CONSISTENCY", "ALIGN_REDIS_STOCK",
                75, 80, 80, 80,
                List.of("REDIS_PRE_DEDUCT_LEAK"), List.of("E1"),
                "HIGH", "summary",
                List.of("DO_NOT_TOUCH_DB_2"), List.of("CHECK_MQ"),
                expires
        ));
        assertNotEquals(base, ProposalHashUtil.computeHash(
                "diag_1", "trace_1", "T1", "STOCK_CONSISTENCY", "ALIGN_REDIS_STOCK",
                75, 80, 80, 80,
                List.of("REDIS_PRE_DEDUCT_LEAK"), List.of("E1"),
                "HIGH", "summary",
                List.of("DO_NOT_TOUCH_DB"), List.of("CHECK_MQ_2"),
                expires
        ));
        assertNotEquals(base, ProposalHashUtil.computeHash(
                "diag_1", "trace_1", "T1", "STOCK_CONSISTENCY", "ALIGN_REDIS_STOCK",
                75, 80, 80, 80,
                List.of("REDIS_PRE_DEDUCT_LEAK"), List.of("E1"),
                "HIGH", "summary",
                List.of("DO_NOT_TOUCH_DB"), List.of("CHECK_MQ"),
                expires.plusSeconds(1)
        ));
    }

    @Test
    void requestDigest_ignoresIdempotencyKeyAndMapOrder() {
        Map<String, Object> m1 = new LinkedHashMap<>();
        m1.put("idempotencyKey", "k1");
        m1.put("a", 1);
        m1.put("b", "x");

        Map<String, Object> m2 = new LinkedHashMap<>();
        m2.put("b", "x");
        m2.put("a", 1);
        m2.put("idempotencyKey", "k2");

        assertEquals(RequestDigestUtil.computeDigest(m1), RequestDigestUtil.computeDigest(m2));
    }

    @Test
    void proposalStatus_doesNotContainReverifying() {
        assertFalse(Arrays.stream(ProposalStatus.values())
                .anyMatch(s -> s.name().equals("REVERIFYING")));
    }

    @Test
    void utcTimeUtil_normalizesOffsetToUtcSeconds() {
        LocalDateTime utc = UtcTimeUtil.parseUtcIsoToLocalDateTime("2026-12-23T15:30:05+08:00", "expiresAt");
        assertEquals(LocalDateTime.of(2026, 12, 23, 7, 30, 5), utc);
        assertEquals("2026-12-23T07:30:05Z", UtcTimeUtil.formatUtcIso(utc));
    }
}
