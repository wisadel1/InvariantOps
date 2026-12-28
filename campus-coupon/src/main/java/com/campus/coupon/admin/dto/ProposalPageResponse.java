package com.campus.coupon.admin.dto;

import lombok.AllArgsConstructor;
import lombok.Data;
import lombok.NoArgsConstructor;

import java.util.List;

@Data
@NoArgsConstructor
@AllArgsConstructor
public class ProposalPageResponse {
    private Integer page;
    private Integer pageSize;
    private Integer total;
    private Boolean hasMore;
    private List<ProposalSummaryItem> items;

    @Data
    @NoArgsConstructor
    @AllArgsConstructor
    public static class ProposalSummaryItem {
        private String proposalId;
        private String diagnosisId;
        private String templateNo;
        private String invariantId;
        private String actionType;
        private String status;
        private String riskLevel;
        private String proposalHash;
        private String expiresAt;
        private String createdAt;
    }
}
