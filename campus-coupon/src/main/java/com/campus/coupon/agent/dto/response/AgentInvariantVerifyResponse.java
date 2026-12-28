package com.campus.coupon.agent.dto.response;

import lombok.AllArgsConstructor;
import lombok.Data;
import lombok.NoArgsConstructor;

import java.util.List;
import java.util.Map;

@Data
@NoArgsConstructor
@AllArgsConstructor
public class AgentInvariantVerifyResponse {
    private String verificationId;
    private String templateNo;
    private String traceId;
    private String overallStatus;
    private List<String> violatedInvariants;
    private List<String> rootCauseCodes;
    private StabilitySummary stability;
    private List<SampleDetail> samplesDetail;
    private IssuanceSummary issuanceSummary;
    private OrderSummary orderSummary;
    private List<InvariantCheckItem> checks;
    private List<String> suggestedActions;
    private String verifiedAt;

    @Data
    @NoArgsConstructor
    @AllArgsConstructor
    public static class StabilitySummary {
        private String status;
        private Integer requestedSamples;
        private Integer sampleCount;
        private Integer mismatchCount;
        private Integer missingKeyCount;
        private Integer invalidCount;
        private Integer negativeCount;
        private Integer errorCount;
    }

    @Data
    @NoArgsConstructor
    @AllArgsConstructor
    public static class SampleDetail {
        private Integer sampleIndex;
        private String collectedAt;
        private String redisStatus;
        private Integer redisRemaining;
        private Integer dbCounterRemaining;
        private Integer actualRemaining;
        private String comparisonStatus;
        private Integer difference;
    }

    @Data
    @NoArgsConstructor
    @AllArgsConstructor
    public static class IssuanceSummary {
        private Integer templateTotalQuantity;
        private Integer templateIssuedQuantity;
        private Integer actualIssuedCount;
        private Integer actualRemaining;
        private Integer issuanceDiff;
        private Boolean isOversold;
    }

    @Data
    @NoArgsConstructor
    @AllArgsConstructor
    public static class OrderSummary {
        private String status;
        private Integer zombieLockedCount;
        private Integer unlockedActiveCount;
        private Integer paidNotRedeemedCount;
        private Integer redeemedWithoutPaidOrderCount;
        private Integer duplicateBoundCount;
        private Integer userMismatchCount;
        private Integer expiredCreatedCount;
    }

    @Data
    @NoArgsConstructor
    @AllArgsConstructor
    public static class InvariantCheckItem {
        private String invariantId;
        private String name;
        private String status;
        private String severity;
        private List<String> rootCauseCodes;
        private String summary;
        private Object expected;
        private Object actual;
        private Integer difference;
        private Map<String, Object> evidence;
    }
}
