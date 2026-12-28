package com.campus.coupon.admin.util;

import java.time.LocalDateTime;
import java.util.Collection;
import java.util.Map;
import java.util.TreeMap;

/**
 * Computes immutable proposal_hash (SHA-256, prefixed with "sha256:") per data-model.md §1.3.
 */
public final class ProposalHashUtil {
    private ProposalHashUtil() {
    }

    public static String computeHash(
            String diagnosisId,
            String traceId,
            String templateNo,
            String invariantId,
            String actionType,
            Integer observedRedisRemaining,
            Integer observedDbCounterRemaining,
            Integer observedActualRemaining,
            Integer recommendedTargetValue,
            Collection<String> rootCauseCodes,
            Collection<String> evidenceIds,
            String riskLevel,
            String riskSummary,
            Collection<String> prohibitedActions,
            Collection<String> precheckChecklist,
            LocalDateTime expiresAtUtc
    ) {
        Map<String, Object> canonical = new TreeMap<>();
        canonical.put("actionType", actionType);
        canonical.put("diagnosisId", diagnosisId);
        canonical.put("evidenceIds", CanonicalJsonUtil.sortedDistinct(evidenceIds));
        canonical.put("expiresAt", UtcTimeUtil.formatUtcIso(expiresAtUtc));
        canonical.put("invariantId", invariantId);
        canonical.put("observedActualRemaining", observedActualRemaining);
        canonical.put("observedDbCounterRemaining", observedDbCounterRemaining);
        canonical.put("observedRedisRemaining", observedRedisRemaining);
        canonical.put("precheckChecklist", CanonicalJsonUtil.sortedDistinct(precheckChecklist));
        canonical.put("prohibitedActions", CanonicalJsonUtil.sortedDistinct(prohibitedActions));
        canonical.put("recommendedTargetValue", recommendedTargetValue);
        canonical.put("riskLevel", riskLevel);
        canonical.put("riskSummary", riskSummary);
        canonical.put("rootCauseCodes", CanonicalJsonUtil.sortedDistinct(rootCauseCodes));
        canonical.put("templateNo", templateNo);
        canonical.put("traceId", traceId);
        return CanonicalJsonUtil.sha256Prefixed(canonical);
    }
}
