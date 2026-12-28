package com.campus.coupon.admin.service;

import com.baomidou.mybatisplus.core.conditions.query.LambdaQueryWrapper;
import com.baomidou.mybatisplus.core.conditions.update.LambdaUpdateWrapper;
import com.campus.coupon.admin.dto.ProposalDecisionRequest;
import com.campus.coupon.admin.dto.ProposalDetailResponse;
import com.campus.coupon.admin.dto.ProposalExecutionRequest;
import com.campus.coupon.admin.dto.ProposalPageResponse;
import com.campus.coupon.admin.dto.ProposalPageResponse.ProposalSummaryItem;
import com.campus.coupon.admin.entity.RepairApprovalLog;
import com.campus.coupon.admin.entity.RepairExecutionRecord;
import com.campus.coupon.admin.entity.RepairProposal;
import com.campus.coupon.admin.enums.ApprovalDecision;
import com.campus.coupon.admin.enums.ExecutionReportedStatus;
import com.campus.coupon.admin.enums.ProposalStatus;
import com.campus.coupon.admin.mapper.RepairApprovalLogMapper;
import com.campus.coupon.admin.mapper.RepairExecutionRecordMapper;
import com.campus.coupon.admin.mapper.RepairProposalMapper;
import com.campus.coupon.admin.util.RequestDigestUtil;
import com.campus.coupon.admin.util.UtcTimeUtil;
import com.campus.coupon.agent.security.AgentApiException;
import lombok.RequiredArgsConstructor;
import com.campus.coupon.agent.service.AgentStockService;
import org.springframework.http.HttpStatus;
import org.springframework.stereotype.Service;
import org.springframework.transaction.support.TransactionTemplate;

import java.time.LocalDateTime;
import java.util.Collections;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.UUID;

/**
 * Admin control-plane service for listing proposals, recording human approvals,
 * and logging manual execution outcomes (REQ-203). Never executes Redis/MySQL repairs.
 */
@Service
@RequiredArgsConstructor
public class AdminRepairService {
    private final RepairProposalMapper proposalMapper;
    private final RepairApprovalLogMapper approvalLogMapper;
    private final RepairExecutionRecordMapper executionRecordMapper;
    private final AgentStockService stockService;
    private final ProposalViewHelper viewHelper;
    private final TransactionTemplate transactionTemplate;

    public ProposalPageResponse listProposals(String status, String templateNo, int page, int pageSize) {
        if (page < 1) {
            throw new AgentApiException(HttpStatus.BAD_REQUEST, "INVALID_PARAMETER", "page 必须 >= 1");
        }
        if (pageSize < 1 || pageSize > 100) {
            throw new AgentApiException(HttpStatus.BAD_REQUEST, "INVALID_PARAMETER", "pageSize 必须在 [1, 100] 范围内");
        }
        String normalizedStatus = null;
        if (status != null && !status.isBlank()) {
            try {
                normalizedStatus = ProposalStatus.valueOf(status.trim()).name();
            } catch (IllegalArgumentException e) {
                throw new AgentApiException(HttpStatus.BAD_REQUEST, "INVALID_PARAMETER", "非法提案状态: " + status);
            }
        }
        String normalizedTemplateNo = (templateNo == null || templateNo.isBlank()) ? null : templateNo.trim();
        LocalDateTime nowUtc = nowUtc();

        Long totalLong = proposalMapper.countProposals(normalizedStatus, normalizedTemplateNo, nowUtc);
        int total = totalLong == null ? 0 : Math.toIntExact(totalLong);
        long offset = (long) (page - 1) * pageSize;

        List<ProposalSummaryItem> items = total == 0 || offset >= total
                ? Collections.emptyList()
                : proposalMapper.listProposals(normalizedStatus, normalizedTemplateNo, nowUtc, pageSize, Math.toIntExact(offset))
                        .stream()
                        .map(p -> viewHelper.toSummary(p, nowUtc))
                        .toList();
        boolean hasMore = offset + items.size() < total;
        return new ProposalPageResponse(page, pageSize, total, hasMore, items);
    }

    public ProposalDetailResponse decideProposal(String proposalId, ProposalDecisionRequest req) {
        Map<String, Object> digestPayload = new LinkedHashMap<>();
        digestPayload.put("proposalId", proposalId);
        digestPayload.put("decision", req.getDecision().name());
        digestPayload.put("expectedProposalHash", req.getExpectedProposalHash());
        digestPayload.put("approver", req.getApprover());
        digestPayload.put("comment", req.getComment());
        String requestDigest = RequestDigestUtil.computeDigest(digestPayload);

        // Step 1: check idempotency key FIRST.
        RepairApprovalLog existing = approvalLogMapper.selectOne(
                new LambdaQueryWrapper<RepairApprovalLog>()
                        .eq(RepairApprovalLog::getIdempotencyKey, req.getIdempotencyKey())
        );
        if (existing != null) {
            if (!requestDigest.equals(existing.getRequestDigest())
                    || !proposalId.equals(existing.getProposalId())) {
                throw new AgentApiException(
                        HttpStatus.CONFLICT,
                        "IDEMPOTENCY_KEY_CONFLICT",
                        "相同 idempotencyKey 的审批请求载荷不一致"
                );
            }
            return viewHelper.buildDetail(findProposalOrThrow(proposalId));
        }

        // Step 2: load proposal & check UTC expiry (COND-02).
        LocalDateTime nowUtc = nowUtc();
        RepairProposal proposal = findProposalOrThrow(proposalId);
        if (viewHelper.tryExpireIfOverdue(proposal, nowUtc)
                || ProposalStatus.EXPIRED.name().equals(proposal.getStatus())) {
            throw new AgentApiException(HttpStatus.CONFLICT, "PROPOSAL_EXPIRED", "提案已过期，禁止审批");
        }

        // Step 3: verify immutable proposalHash.
        if (!proposal.getProposalHash().equals(req.getExpectedProposalHash())) {
            throw new AgentApiException(
                    HttpStatus.CONFLICT,
                    "PROPOSAL_HASH_MISMATCH",
                    "expectedProposalHash 与提案不可变哈希不匹配"
            );
        }

        // Step 4: require PENDING_REVIEW and apply CAS transition atomically.
        if (!ProposalStatus.PENDING_REVIEW.name().equals(proposal.getStatus())) {
            throw new AgentApiException(
                    HttpStatus.CONFLICT,
                    "PROPOSAL_STATE_CONFLICT",
                    String.format("提案当前状态为 %s，不允许审批", proposal.getStatus()),
                    Map.of("currentStatus", proposal.getStatus())
            );
        }

        if (req.getDecision() == ApprovalDecision.APPROVE && "ALIGN_REDIS_STOCK".equals(proposal.getActionType())) {
            String binding = stockService.requireGap(proposal.getTemplateNo(), proposal.getObservedRedisRemaining(),
                    proposal.getRecommendedTargetValue());
            var bindings = viewHelper.readStringList(proposal.getPrecheckChecklistJson()).stream()
                    .filter(s -> s.startsWith(AgentStockService.GUARD)).toList();
            if (!bindings.equals(List.of(binding))) {
                throw new AgentApiException(HttpStatus.CONFLICT, "PROPOSAL_STATE_CONFLICT",
                        "库存批次或版本已变化，旧提案不能批准");
            }
        }
        ProposalStatus nextStatus = req.getDecision() == ApprovalDecision.APPROVE
                ? ProposalStatus.APPROVED_AWAITING_EXECUTION
                : ProposalStatus.REJECTED;

        RepairApprovalLog logRow = new RepairApprovalLog();
        logRow.setApprovalId("appr_" + shortUuid());
        logRow.setProposalId(proposalId);
        logRow.setIdempotencyKey(req.getIdempotencyKey());
        logRow.setRequestDigest(requestDigest);
        logRow.setDecision(req.getDecision().name());
        logRow.setExpectedProposalHash(req.getExpectedProposalHash());
        logRow.setApprover(req.getApprover());
        logRow.setComment(req.getComment());
        logRow.setDecidedAt(nowUtc);

        transactionTemplate.executeWithoutResult(status -> {
            approvalLogMapper.insert(logRow);
            int updated = proposalMapper.update(null,
                    new LambdaUpdateWrapper<RepairProposal>()
                            .eq(RepairProposal::getProposalId, proposalId)
                            .eq(RepairProposal::getStatus, ProposalStatus.PENDING_REVIEW.name())
                            .apply("expires_at > UTC_TIMESTAMP()")
                            .eq(RepairProposal::getProposalVersion, proposal.getProposalVersion())
                            .set(RepairProposal::getStatus, nextStatus.name())
                            .set(RepairProposal::getProposalVersion, proposal.getProposalVersion() + 1)
                            .set(RepairProposal::getUpdatedAt, nowUtc));
            if (updated != 1) {
                if (!proposal.getExpiresAt().isAfter(nowUtc())) {
                    throw new AgentApiException(HttpStatus.CONFLICT, "PROPOSAL_EXPIRED", "核验期间提案已过期");
                }
                throw new AgentApiException(
                        HttpStatus.CONFLICT,
                        "PROPOSAL_STATE_CONFLICT",
                        "审批发生并发冲突，请刷新后重试"
                );
            }
        });

        proposal.setStatus(nextStatus.name());
        proposal.setProposalVersion(proposal.getProposalVersion() + 1);
        proposal.setUpdatedAt(nowUtc);
        return viewHelper.buildDetail(proposal);
    }

    public ProposalDetailResponse recordExecution(String proposalId, ProposalExecutionRequest req) {
        LocalDateTime executedAtUtc = UtcTimeUtil.parseUtcIsoToLocalDateTime(req.getExecutedAt(), "executedAt");
        Map<String, Object> digestPayload = new LinkedHashMap<>();
        digestPayload.put("proposalId", proposalId);
        digestPayload.put("expectedProposalHash", req.getExpectedProposalHash());
        digestPayload.put("executor", req.getExecutor());
        digestPayload.put("executionChannel", req.getExecutionChannel().name());
        digestPayload.put("externalTicketId", req.getExternalTicketId());
        digestPayload.put("reportedStatus", req.getReportedStatus().name());
        digestPayload.put("executedActionSummary", req.getExecutedActionSummary());
        digestPayload.put("beforeSnapshotNote", req.getBeforeSnapshotNote());
        digestPayload.put("afterSnapshotNote", req.getAfterSnapshotNote());
        digestPayload.put("note", req.getNote());
        digestPayload.put("executedAt", UtcTimeUtil.formatUtcIso(executedAtUtc));
        String requestDigest = RequestDigestUtil.computeDigest(digestPayload);

        // Step 1: check idempotency key FIRST.
        RepairExecutionRecord existing = executionRecordMapper.selectOne(
                new LambdaQueryWrapper<RepairExecutionRecord>()
                        .eq(RepairExecutionRecord::getIdempotencyKey, req.getIdempotencyKey())
        );
        if (existing != null) {
            if (!requestDigest.equals(existing.getRequestDigest())
                    || !proposalId.equals(existing.getProposalId())) {
                throw new AgentApiException(
                        HttpStatus.CONFLICT,
                        "IDEMPOTENCY_KEY_CONFLICT",
                        "相同 idempotencyKey 的执行回报载荷不一致"
                );
            }
            return viewHelper.buildDetail(findProposalOrThrow(proposalId));
        }

        // Step 2: load proposal & check UTC expiry (COND-02).
        LocalDateTime nowUtc = nowUtc();
        RepairProposal proposal = findProposalOrThrow(proposalId);
        if (viewHelper.tryExpireIfOverdue(proposal, nowUtc)
                || ProposalStatus.EXPIRED.name().equals(proposal.getStatus())) {
            throw new AgentApiException(HttpStatus.CONFLICT, "PROPOSAL_EXPIRED", "提案已过期，禁止回报执行结果");
        }

        // Step 3: verify immutable proposalHash.
        if (!proposal.getProposalHash().equals(req.getExpectedProposalHash())) {
            throw new AgentApiException(
                    HttpStatus.CONFLICT,
                    "PROPOSAL_HASH_MISMATCH",
                    "expectedProposalHash 与提案不可变哈希不匹配"
            );
        }

        // Step 4: require APPROVED_AWAITING_EXECUTION and apply CAS transition atomically.
        if (!ProposalStatus.APPROVED_AWAITING_EXECUTION.name().equals(proposal.getStatus())) {
            throw new AgentApiException(
                    HttpStatus.CONFLICT,
                    "PROPOSAL_STATE_CONFLICT",
                    String.format("提案当前状态为 %s，不允许回填执行结果", proposal.getStatus()),
                    Map.of("currentStatus", proposal.getStatus())
            );
        }

        ProposalStatus nextStatus = mapExecutionStatus(req.getReportedStatus());

        RepairExecutionRecord record = new RepairExecutionRecord();
        record.setExecutionId("exec_" + shortUuid());
        record.setProposalId(proposalId);
        record.setDiagnosisId(proposal.getDiagnosisId());
        record.setIdempotencyKey(req.getIdempotencyKey());
        record.setRequestDigest(requestDigest);
        record.setExpectedProposalHash(req.getExpectedProposalHash());
        record.setExecutor(req.getExecutor());
        record.setExecutionChannel(req.getExecutionChannel().name());
        record.setExternalTicketId(req.getExternalTicketId());
        record.setReportedStatus(req.getReportedStatus().name());
        record.setExecutedActionSummary(req.getExecutedActionSummary());
        record.setBeforeSnapshotNote(req.getBeforeSnapshotNote());
        record.setAfterSnapshotNote(req.getAfterSnapshotNote());
        record.setNote(req.getNote());
        record.setExecutedAt(executedAtUtc);
        record.setReportedAt(nowUtc);

        transactionTemplate.executeWithoutResult(status -> {
            executionRecordMapper.insert(record);
            int updated = proposalMapper.update(null,
                    new LambdaUpdateWrapper<RepairProposal>()
                            .eq(RepairProposal::getProposalId, proposalId)
                            .eq(RepairProposal::getStatus, ProposalStatus.APPROVED_AWAITING_EXECUTION.name())
                            .eq(RepairProposal::getProposalVersion, proposal.getProposalVersion())
                            .set(RepairProposal::getStatus, nextStatus.name())
                            .set(RepairProposal::getProposalVersion, proposal.getProposalVersion() + 1)
                            .set(RepairProposal::getUpdatedAt, nowUtc));
            if (updated != 1) {
                throw new AgentApiException(
                        HttpStatus.CONFLICT,
                        "PROPOSAL_STATE_CONFLICT",
                        "执行回报发生并发冲突，请刷新后重试"
                );
            }
        });

        proposal.setStatus(nextStatus.name());
        proposal.setProposalVersion(proposal.getProposalVersion() + 1);
        proposal.setUpdatedAt(nowUtc);
        return viewHelper.buildDetail(proposal);
    }

    private ProposalStatus mapExecutionStatus(ExecutionReportedStatus reportedStatus) {
        return switch (reportedStatus) {
            case SUCCESS -> ProposalStatus.EXECUTION_REPORTED_SUCCESS;
            case FAILED -> ProposalStatus.EXECUTION_REPORTED_FAILED;
            case ABORTED -> ProposalStatus.ABORTED;
        };
    }

    private RepairProposal findProposalOrThrow(String proposalId) {
        RepairProposal proposal = proposalMapper.selectOne(
                new LambdaQueryWrapper<RepairProposal>()
                        .eq(RepairProposal::getProposalId, proposalId)
        );
        if (proposal == null) {
            throw new AgentApiException(
                    HttpStatus.NOT_FOUND,
                    "PROPOSAL_NOT_FOUND",
                    "修复提案不存在: " + proposalId
            );
        }
        return proposal;
    }

    protected LocalDateTime nowUtc() {
        return UtcTimeUtil.nowUtcSeconds();
    }

    private String shortUuid() {
        return UUID.randomUUID().toString().replace("-", "").substring(0, 12);
    }
}
