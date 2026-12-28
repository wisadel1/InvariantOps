package com.campus.coupon.agent.dto.response;

import lombok.AllArgsConstructor;
import lombok.Data;
import lombok.NoArgsConstructor;

import java.util.List;

@Data
@NoArgsConstructor
@AllArgsConstructor
public class AgentIssuanceAuditResponse {
    private String templateNo;
    private String status;
    private Integer templateTotalQuantity;
    private Integer templateIssuedQuantity;
    private Integer actualIssuedCount;
    private Integer unusedCount;
    private Integer lockedCount;
    private Integer redeemedCount;
    private Integer otherStatusCount;
    private Integer issuanceDiff;
    private Integer actualRemaining;
    private Boolean isOversold;
    private Integer duplicateUserTemplateGroups;
    private Integer page;
    private Integer pageSize;
    private Integer totalAnomalies;
    private Boolean hasMore;
    private List<AnomalyItem> anomalyItems;
    private String auditedAt;

    @Data
    @NoArgsConstructor
    @AllArgsConstructor
    public static class AnomalyItem {
        private String couponNo;
        private Long userId;
        private Integer status;
        private String orderNo;
        private String receivedTime;
        private String anomalyReason;
    }
}
