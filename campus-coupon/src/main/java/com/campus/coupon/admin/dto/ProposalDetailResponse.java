package com.campus.coupon.admin.dto;

import lombok.AllArgsConstructor;
import lombok.Data;
import lombok.NoArgsConstructor;

import java.util.List;
import java.util.Map;

@Data
@NoArgsConstructor
@AllArgsConstructor
public class ProposalDetailResponse {
    private String proposalId;
    private String diagnosisId;
    private String traceId;
    private String templateNo;
    private String invariantId;
    private String actionType;
    private String status;
    private Integer proposalVersion;
    private String proposalHash;
    private Integer observedRedisRemaining;
    private Integer observedDbCounterRemaining;
    private Integer observedActualRemaining;
    private Integer recommendedTargetValue;
    private List<String> rootCauseCodes;
    private List<String> evidenceIds;
    private String riskLevel;
    private String riskSummary;
    private List<String> prohibitedActions;
    private List<String> precheckChecklist;
    private String expiresAt;
    private String createdAt;
    private String updatedAt;
    private ApprovalRecordView approvalRecord;
    private ExecutionRecordView executionRecord;
    private ReverificationRecordView latestReverification;
    private List<ReverificationRecordView> reverificationHistory;

    @Data
    @NoArgsConstructor
    @AllArgsConstructor
    public static class ApprovalRecordView {
        private String approvalId;
        private String proposalId;
        private String decision;
        private String expectedProposalHash;
        private String approver;
        private String comment;
        private String decidedAt;
    }

    @Data
    @NoArgsConstructor
    @AllArgsConstructor
    public static class ExecutionRecordView {
        private String executionId;
        private String proposalId;
        private String diagnosisId;
        private String expectedProposalHash;
        private String executor;
        private String executionChannel;
        private String externalTicketId;
        private String reportedStatus;
        private String executedActionSummary;
        private String beforeSnapshotNote;
        private String afterSnapshotNote;
        private String note;
        private String executedAt;
        private String reportedAt;
    }

    @Data
    @NoArgsConstructor
    @AllArgsConstructor
    public static class ReverificationRecordView {
        private String reverificationId;
        private String proposalId;
        private String verificationId;
        private String originalDiagnosisId;
        private String originalTraceId;
        private String reverifyTraceId;
        private String verdict;
        private Map<String, Object> beforeSnapshot;
        private Map<String, Object> afterSnapshot;
        private List<String> evidenceIds;
        private String summary;
        private String verifiedAt;
        private String createdAt;
    }
}
