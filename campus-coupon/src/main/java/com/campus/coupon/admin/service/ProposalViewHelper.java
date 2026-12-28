package com.campus.coupon.admin.service;

import com.baomidou.mybatisplus.core.conditions.query.LambdaQueryWrapper;
import com.baomidou.mybatisplus.core.conditions.update.LambdaUpdateWrapper;
import com.campus.coupon.admin.dto.ProposalDetailResponse;
import com.campus.coupon.admin.dto.ProposalDetailResponse.ApprovalRecordView;
import com.campus.coupon.admin.dto.ProposalDetailResponse.ExecutionRecordView;
import com.campus.coupon.admin.dto.ProposalDetailResponse.ReverificationRecordView;
import com.campus.coupon.admin.dto.ProposalPageResponse.ProposalSummaryItem;
import com.campus.coupon.admin.entity.RepairApprovalLog;
import com.campus.coupon.admin.entity.RepairExecutionRecord;
import com.campus.coupon.admin.entity.RepairProposal;
import com.campus.coupon.admin.entity.ReverificationRecord;
import com.campus.coupon.admin.enums.ProposalStatus;
import com.campus.coupon.admin.mapper.RepairApprovalLogMapper;
import com.campus.coupon.admin.mapper.RepairExecutionRecordMapper;
import com.campus.coupon.admin.mapper.RepairProposalMapper;
import com.campus.coupon.admin.mapper.ReverificationRecordMapper;
import com.campus.coupon.admin.util.UtcTimeUtil;
import com.fasterxml.jackson.core.type.TypeReference;
import com.fasterxml.jackson.databind.ObjectMapper;
import lombok.RequiredArgsConstructor;
import org.springframework.stereotype.Component;

import java.time.LocalDateTime;
import java.util.Collections;
import java.util.List;
import java.util.Map;

/**
 * Shared read/mapping and lazy-expiry CAS helper for control-plane proposal services.
 */
@Component
@RequiredArgsConstructor
public class ProposalViewHelper {
    private static final TypeReference<List<String>> LIST_STRING_TYPE = new TypeReference<>() {};
    private static final TypeReference<Map<String, Object>> MAP_OBJECT_TYPE = new TypeReference<>() {};

    private final ObjectMapper objectMapper;
    private final RepairProposalMapper proposalMapper;
    private final RepairApprovalLogMapper approvalLogMapper;
    private final RepairExecutionRecordMapper executionRecordMapper;
    private final ReverificationRecordMapper reverificationRecordMapper;

    public boolean tryExpireIfOverdue(RepairProposal proposal, LocalDateTime nowUtc) {
        if (proposal == null || proposal.getExpiresAt() == null) {
            return false;
        }
        String status = proposal.getStatus();
        boolean expirable = ProposalStatus.PENDING_REVIEW.name().equals(status)
                || ProposalStatus.APPROVED_AWAITING_EXECUTION.name().equals(status);
        if (!expirable || proposal.getExpiresAt().isAfter(nowUtc)) {
            return false;
        }
        int updated = proposalMapper.update(null,
                new LambdaUpdateWrapper<RepairProposal>()
                        .eq(RepairProposal::getProposalId, proposal.getProposalId())
                        .eq(RepairProposal::getStatus, status)
                        .eq(RepairProposal::getProposalVersion, proposal.getProposalVersion())
                        .set(RepairProposal::getStatus, ProposalStatus.EXPIRED.name())
                        .set(RepairProposal::getProposalVersion, proposal.getProposalVersion() + 1)
                        .set(RepairProposal::getUpdatedAt, nowUtc));
        if (updated == 1) {
            proposal.setStatus(ProposalStatus.EXPIRED.name());
            proposal.setProposalVersion(proposal.getProposalVersion() + 1);
            proposal.setUpdatedAt(nowUtc);
        }
        return true;
    }

    public ProposalDetailResponse buildDetail(RepairProposal proposal) {
        String proposalId = proposal.getProposalId();
        RepairApprovalLog approval = approvalLogMapper.selectOne(
                new LambdaQueryWrapper<RepairApprovalLog>()
                        .eq(RepairApprovalLog::getProposalId, proposalId)
                        .orderByDesc(RepairApprovalLog::getDecidedAt)
                        .orderByDesc(RepairApprovalLog::getId)
                        .last("LIMIT 1")
        );
        RepairExecutionRecord execution = executionRecordMapper.selectOne(
                new LambdaQueryWrapper<RepairExecutionRecord>()
                        .eq(RepairExecutionRecord::getProposalId, proposalId)
                        .orderByDesc(RepairExecutionRecord::getReportedAt)
                        .orderByDesc(RepairExecutionRecord::getId)
                        .last("LIMIT 1")
        );
        List<ReverificationRecord> historyRows = reverificationRecordMapper.selectList(
                new LambdaQueryWrapper<ReverificationRecord>()
                        .eq(ReverificationRecord::getProposalId, proposalId)
                        .orderByDesc(ReverificationRecord::getVerifiedAt)
                        .orderByDesc(ReverificationRecord::getId)
        );
        List<ReverificationRecordView> history = historyRows == null
                ? Collections.emptyList()
                : historyRows.stream().map(this::toReverificationView).toList();
        ReverificationRecordView latestReverif = history.isEmpty() ? null : history.get(0);

        return new ProposalDetailResponse(
                proposal.getProposalId(),
                proposal.getDiagnosisId(),
                proposal.getTraceId(),
                proposal.getTemplateNo(),
                proposal.getInvariantId(),
                proposal.getActionType(),
                proposal.getStatus(),
                proposal.getProposalVersion(),
                proposal.getProposalHash(),
                proposal.getObservedRedisRemaining(),
                proposal.getObservedDbCounterRemaining(),
                proposal.getObservedActualRemaining(),
                proposal.getRecommendedTargetValue(),
                readStringList(proposal.getRootCauseCodesJson()),
                readStringList(proposal.getEvidenceIdsJson()),
                proposal.getRiskLevel(),
                proposal.getRiskSummary(),
                readStringList(proposal.getProhibitedActionsJson()),
                readStringList(proposal.getPrecheckChecklistJson()),
                UtcTimeUtil.formatUtcIso(proposal.getExpiresAt()),
                UtcTimeUtil.formatUtcIso(proposal.getCreatedAt()),
                UtcTimeUtil.formatUtcIso(proposal.getUpdatedAt()),
                approval == null ? null : toApprovalView(approval),
                execution == null ? null : toExecutionView(execution),
                latestReverif,
                history
        );
    }

    public ProposalSummaryItem toSummary(RepairProposal proposal, LocalDateTime nowUtc) {
        String effectiveStatus = proposal.getStatus();
        boolean expirable = ProposalStatus.PENDING_REVIEW.name().equals(effectiveStatus)
                || ProposalStatus.APPROVED_AWAITING_EXECUTION.name().equals(effectiveStatus);
        if (expirable && proposal.getExpiresAt() != null && !proposal.getExpiresAt().isAfter(nowUtc)) {
            effectiveStatus = ProposalStatus.EXPIRED.name();
        }
        return new ProposalSummaryItem(
                proposal.getProposalId(),
                proposal.getDiagnosisId(),
                proposal.getTemplateNo(),
                proposal.getInvariantId(),
                proposal.getActionType(),
                effectiveStatus,
                proposal.getRiskLevel(),
                proposal.getProposalHash(),
                UtcTimeUtil.formatUtcIso(proposal.getExpiresAt()),
                UtcTimeUtil.formatUtcIso(proposal.getCreatedAt())
        );
    }

    public ApprovalRecordView toApprovalView(RepairApprovalLog row) {
        return new ApprovalRecordView(
                row.getApprovalId(),
                row.getProposalId(),
                row.getDecision(),
                row.getExpectedProposalHash(),
                row.getApprover(),
                row.getComment(),
                UtcTimeUtil.formatUtcIso(row.getDecidedAt())
        );
    }

    public ExecutionRecordView toExecutionView(RepairExecutionRecord row) {
        return new ExecutionRecordView(
                row.getExecutionId(),
                row.getProposalId(),
                row.getDiagnosisId(),
                row.getExpectedProposalHash(),
                row.getExecutor(),
                row.getExecutionChannel(),
                row.getExternalTicketId(),
                row.getReportedStatus(),
                row.getExecutedActionSummary(),
                row.getBeforeSnapshotNote(),
                row.getAfterSnapshotNote(),
                row.getNote(),
                UtcTimeUtil.formatUtcIso(row.getExecutedAt()),
                UtcTimeUtil.formatUtcIso(row.getReportedAt())
        );
    }

    public ReverificationRecordView toReverificationView(ReverificationRecord row) {
        return new ReverificationRecordView(
                row.getReverificationId(),
                row.getProposalId(),
                row.getVerificationId(),
                row.getOriginalDiagnosisId(),
                row.getOriginalTraceId(),
                row.getReverifyTraceId(),
                row.getVerdict(),
                readMap(row.getBeforeSnapshotJson()),
                readMap(row.getAfterSnapshotJson()),
                readStringList(row.getEvidenceIdsJson()),
                row.getSummary(),
                UtcTimeUtil.formatUtcIso(row.getVerifiedAt()),
                UtcTimeUtil.formatUtcIso(row.getCreatedAt())
        );
    }

    public String writeJson(Object value) {
        try {
            return objectMapper.writeValueAsString(value);
        } catch (Exception e) {
            throw new IllegalStateException("Failed to serialize JSON column", e);
        }
    }

    List<String> readStringList(String json) {
        if (json == null || json.isBlank()) {
            return Collections.emptyList();
        }
        try {
            return objectMapper.readValue(json, LIST_STRING_TYPE);
        } catch (Exception e) {
            return Collections.emptyList();
        }
    }

    private Map<String, Object> readMap(String json) {
        if (json == null || json.isBlank()) {
            return Collections.emptyMap();
        }
        try {
            return objectMapper.readValue(json, MAP_OBJECT_TYPE);
        } catch (Exception e) {
            return Collections.emptyMap();
        }
    }
}
