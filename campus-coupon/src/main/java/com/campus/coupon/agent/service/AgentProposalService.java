package com.campus.coupon.agent.service;

import com.baomidou.mybatisplus.core.conditions.query.LambdaQueryWrapper;
import com.baomidou.mybatisplus.core.conditions.update.LambdaUpdateWrapper;
import com.campus.coupon.admin.dto.ProposalDetailResponse;
import com.campus.coupon.admin.dto.ProposalDetailResponse.ReverificationRecordView;
import com.campus.coupon.admin.entity.RepairProposal;
import com.campus.coupon.admin.entity.ReverificationRecord;
import com.campus.coupon.admin.enums.ActionType;
import com.campus.coupon.admin.enums.ProposalStatus;
import com.campus.coupon.admin.enums.RiskLevel;
import com.campus.coupon.admin.mapper.RepairProposalMapper;
import com.campus.coupon.admin.mapper.ReverificationRecordMapper;
import com.campus.coupon.admin.service.ProposalViewHelper;
import com.campus.coupon.admin.util.CanonicalJsonUtil;
import com.campus.coupon.admin.util.ProposalHashUtil;
import com.campus.coupon.admin.util.RequestDigestUtil;
import com.campus.coupon.admin.util.UtcTimeUtil;
import com.campus.coupon.agent.dto.request.CreateProposalRequest;
import com.campus.coupon.agent.dto.request.SubmitReverificationRequest;
import com.campus.coupon.agent.security.AgentApiException;
import lombok.RequiredArgsConstructor;
import org.springframework.http.HttpStatus;
import org.springframework.stereotype.Service;
import org.springframework.transaction.support.TransactionTemplate;

import java.time.LocalDateTime;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.Set;
import java.util.UUID;
import java.util.regex.Pattern;

/**
 * Agent control-plane service for creating/reading proposals and recording independent reverifications (REQ-202, REQ-204).
 * Never mutates any business table (coupon_template, user_coupon, orders) or Redis.
 */
@Service
@RequiredArgsConstructor
public class AgentProposalService {
    private static final Pattern SAFE_TRACE_ID = Pattern.compile("^[A-Za-z0-9_-]{1,64}$");
    private static final Set<String> REVERIFIABLE_STATUSES = Set.of(
            ProposalStatus.EXECUTION_REPORTED_SUCCESS.name(),
            ProposalStatus.VERIFIED_INCONCLUSIVE.name(),
            ProposalStatus.VERIFIED_STILL_FAILING.name()
    );

    private final RepairProposalMapper proposalMapper;
    private final ReverificationRecordMapper reverificationRecordMapper;
    private final ProposalViewHelper viewHelper;
    private final TransactionTemplate transactionTemplate;
    private final AgentStockService stockService;

    public record ProposalCreateResult(boolean created, ProposalDetailResponse body) {
    }

    public record ReverificationResult(boolean idempotentReplay, ReverificationRecordView body) {
    }

    public ProposalCreateResult createProposal(CreateProposalRequest req) {
        LocalDateTime expiresAtUtc = UtcTimeUtil.parseUtcIsoToLocalDateTime(req.getExpiresAt(), "expiresAt");
        List<String> rootCauseCodes = CanonicalJsonUtil.sortedDistinct(req.getRootCauseCodes());
        List<String> evidenceIds = CanonicalJsonUtil.sortedDistinct(req.getEvidenceIds());
        List<String> prohibitedActions = CanonicalJsonUtil.sortedDistinct(req.getProhibitedActions());
        List<String> precheckChecklist = CanonicalJsonUtil.sortedDistinct(req.getPrecheckChecklist());

        String requestDigest = buildCreateDigest(
                req, rootCauseCodes, evidenceIds, prohibitedActions, precheckChecklist, expiresAtUtc
        );

        // Step 1 (REV-001): idempotency check MUST happen before business/safety validation.
        RepairProposal existing = proposalMapper.selectOne(
                new LambdaQueryWrapper<RepairProposal>()
                        .eq(RepairProposal::getIdempotencyKey, req.getIdempotencyKey())
        );
        if (existing != null) {
            if (!requestDigest.equals(existing.getRequestDigest())) {
                throw new AgentApiException(
                        HttpStatus.CONFLICT,
                        "IDEMPOTENCY_KEY_CONFLICT",
                        "相同 idempotencyKey 的请求载荷不一致"
                );
            }
            return new ProposalCreateResult(false, viewHelper.buildDetail(existing));
        }

        // Step 2 (M2-REV-003 / REV-002): validate expiresAt range and server-side safety rules for new keys only.
        LocalDateTime nowUtc = nowUtc();
        validateExpiresAtRange(expiresAtUtc, nowUtc);
        validateProposalSafety(req, rootCauseCodes);

        if (req.getActionType() == ActionType.ALIGN_REDIS_STOCK) {
            if (precheckChecklist.stream().anyMatch(s -> s.startsWith(AgentStockService.GUARD))) {
                throw new AgentApiException(HttpStatus.BAD_REQUEST, "INVALID_PARAMETER", "库存绑定项仅允许服务端生成");
            }
            var checks = new java.util.ArrayList<>(precheckChecklist);
            checks.add(stockService.requireGap(req.getTemplateNo(), req.getObservedRedisRemaining(),
                    req.getRecommendedTargetValue()));
            precheckChecklist = CanonicalJsonUtil.sortedDistinct(checks);
        }

        // Step 3: compute and freeze proposal_hash (SHA-256) and UTC timestamps.
        String proposalHash = ProposalHashUtil.computeHash(
                req.getDiagnosisId(),
                req.getTraceId(),
                req.getTemplateNo(),
                req.getInvariantId(),
                req.getActionType().name(),
                req.getObservedRedisRemaining(),
                req.getObservedDbCounterRemaining(),
                req.getObservedActualRemaining(),
                req.getRecommendedTargetValue(),
                rootCauseCodes,
                evidenceIds,
                req.getRiskLevel().name(),
                req.getRiskSummary(),
                prohibitedActions,
                precheckChecklist,
                expiresAtUtc
        );

        RepairProposal proposal = new RepairProposal();
        proposal.setProposalId("prop_" + shortUuid());
        proposal.setIdempotencyKey(req.getIdempotencyKey());
        proposal.setRequestDigest(requestDigest);
        proposal.setDiagnosisId(req.getDiagnosisId());
        proposal.setTraceId(req.getTraceId());
        proposal.setTemplateNo(req.getTemplateNo());
        proposal.setInvariantId(req.getInvariantId());
        proposal.setActionType(req.getActionType().name());
        proposal.setStatus(ProposalStatus.PENDING_REVIEW.name());
        proposal.setProposalVersion(1);
        proposal.setProposalHash(proposalHash);
        proposal.setObservedRedisRemaining(req.getObservedRedisRemaining());
        proposal.setObservedDbCounterRemaining(req.getObservedDbCounterRemaining());
        proposal.setObservedActualRemaining(req.getObservedActualRemaining());
        proposal.setRecommendedTargetValue(req.getRecommendedTargetValue());
        proposal.setRootCauseCodesJson(viewHelper.writeJson(rootCauseCodes));
        proposal.setEvidenceIdsJson(viewHelper.writeJson(evidenceIds));
        proposal.setRiskLevel(req.getRiskLevel().name());
        proposal.setRiskSummary(req.getRiskSummary());
        proposal.setProhibitedActionsJson(viewHelper.writeJson(prohibitedActions));
        proposal.setPrecheckChecklistJson(viewHelper.writeJson(precheckChecklist));
        proposal.setExpiresAt(expiresAtUtc);
        proposal.setCreatedAt(nowUtc);
        proposal.setUpdatedAt(nowUtc);

        proposalMapper.insert(proposal);
        return new ProposalCreateResult(true, viewHelper.buildDetail(proposal));
    }

    public ProposalDetailResponse getProposal(String proposalId) {
        RepairProposal proposal = findProposalOrThrow(proposalId);
        viewHelper.tryExpireIfOverdue(proposal, nowUtc());
        return viewHelper.buildDetail(proposal);
    }

    public ReverificationResult submitReverification(String proposalId, SubmitReverificationRequest req) {
        if (!SAFE_TRACE_ID.matcher(req.getReverifyTraceId()).matches()) {
            throw new AgentApiException(HttpStatus.BAD_REQUEST, "INVALID_PARAMETER", "reverifyTraceId 格式非法");
        }
        LocalDateTime verifiedAtUtc = UtcTimeUtil.parseUtcIsoToLocalDateTime(req.getVerifiedAt(), "verifiedAt");
        List<String> evidenceIds = CanonicalJsonUtil.sortedDistinct(req.getEvidenceIds());

        Map<String, Object> digestPayload = new LinkedHashMap<>();
        digestPayload.put("proposalId", proposalId);
        digestPayload.put("verificationId", req.getVerificationId());
        digestPayload.put("reverifyTraceId", req.getReverifyTraceId());
        digestPayload.put("verdict", req.getVerdict().name());
        digestPayload.put("beforeSnapshot", req.getBeforeSnapshot());
        digestPayload.put("afterSnapshot", req.getAfterSnapshot());
        digestPayload.put("evidenceIds", evidenceIds);
        digestPayload.put("summary", req.getSummary());
        digestPayload.put("verifiedAt", UtcTimeUtil.formatUtcIso(verifiedAtUtc));
        String requestDigest = RequestDigestUtil.computeDigest(digestPayload);

        // Step 1 (REV-004): check idempotency key FIRST so retries after VERIFIED_RECOVERED return 200.
        ReverificationRecord existing = reverificationRecordMapper.selectOne(
                new LambdaQueryWrapper<ReverificationRecord>()
                        .eq(ReverificationRecord::getIdempotencyKey, req.getIdempotencyKey())
        );
        if (existing != null) {
            if (!requestDigest.equals(existing.getRequestDigest())
                    || !proposalId.equals(existing.getProposalId())) {
                throw new AgentApiException(
                        HttpStatus.CONFLICT,
                        "IDEMPOTENCY_KEY_CONFLICT",
                        "相同 idempotencyKey 的复验请求载荷不一致"
                );
            }
            return new ReverificationResult(true, viewHelper.toReverificationView(existing));
        }

        // Step 2: load proposal and validate independent trace + allowed state.
        RepairProposal proposal = findProposalOrThrow(proposalId);
        if (req.getReverifyTraceId().equals(proposal.getTraceId())) {
            throw new AgentApiException(
                    HttpStatus.UNPROCESSABLE_ENTITY,
                    "REVERIFY_TRACE_MUST_DIFFER",
                    "独立复验 reverifyTraceId 必须不同于原诊断 traceId"
            );
        }

        String currentStatus = proposal.getStatus();
        if (!REVERIFIABLE_STATUSES.contains(currentStatus)) {
            throw new AgentApiException(
                    HttpStatus.CONFLICT,
                    "PROPOSAL_STATE_CONFLICT",
                    String.format("提案当前状态为 %s，不允许提交复验结果", currentStatus),
                    Map.of("currentStatus", currentStatus)
            );
        }

        LocalDateTime nowUtc = nowUtc();
        ReverificationRecord record = new ReverificationRecord();
        record.setReverificationId("rev_" + shortUuid());
        record.setProposalId(proposalId);
        record.setIdempotencyKey(req.getIdempotencyKey());
        record.setRequestDigest(requestDigest);
        record.setVerificationId(req.getVerificationId());
        record.setOriginalDiagnosisId(proposal.getDiagnosisId());
        record.setOriginalTraceId(proposal.getTraceId());
        record.setReverifyTraceId(req.getReverifyTraceId());
        record.setVerdict(req.getVerdict().name());
        record.setBeforeSnapshotJson(viewHelper.writeJson(req.getBeforeSnapshot()));
        record.setAfterSnapshotJson(viewHelper.writeJson(req.getAfterSnapshot()));
        record.setEvidenceIdsJson(viewHelper.writeJson(evidenceIds));
        record.setSummary(req.getSummary());
        record.setVerifiedAt(verifiedAtUtc);
        record.setCreatedAt(nowUtc);

        transactionTemplate.executeWithoutResult(status -> {
            reverificationRecordMapper.insert(record);
            int updated = proposalMapper.update(null,
                    new LambdaUpdateWrapper<RepairProposal>()
                            .eq(RepairProposal::getProposalId, proposalId)
                            .eq(RepairProposal::getStatus, currentStatus)
                            .eq(RepairProposal::getProposalVersion, proposal.getProposalVersion())
                            .set(RepairProposal::getStatus, req.getVerdict().name())
                            .set(RepairProposal::getProposalVersion, proposal.getProposalVersion() + 1)
                            .set(RepairProposal::getUpdatedAt, nowUtc));
            if (updated != 1) {
                throw new AgentApiException(
                        HttpStatus.CONFLICT,
                        "PROPOSAL_STATE_CONFLICT",
                        "提案状态发生并发变更，复验回写已回滚"
                );
            }
        });

        return new ReverificationResult(false, viewHelper.toReverificationView(record));
    }

    private void validateExpiresAtRange(LocalDateTime expiresAtUtc, LocalDateTime nowUtc) {
        LocalDateTime minExclusive = nowUtc.plusSeconds(60);
        LocalDateTime maxInclusive = nowUtc.plusSeconds(86_400);
        if (!expiresAtUtc.isAfter(minExclusive) || expiresAtUtc.isAfter(maxInclusive)) {
            throw new AgentApiException(
                    HttpStatus.UNPROCESSABLE_ENTITY,
                    "PROPOSAL_EXPIRES_AT_INVALID",
                    "expiresAt 必须位于 (nowUtc + 60s, nowUtc + 86400s] 区间内"
            );
        }
    }

    private void validateProposalSafety(CreateProposalRequest req, List<String> rootCauseCodes) {
        ActionType actionType = req.getActionType();
        Integer redis = req.getObservedRedisRemaining();
        Integer dbCounter = req.getObservedDbCounterRemaining();
        Integer actual = req.getObservedActualRemaining();
        Integer target = req.getRecommendedTargetValue();

        // 1. PROPOSAL_RISK_TOO_LOW: oversold or over-allocated MUST be CRITICAL.
        boolean criticalCause = rootCauseCodes.contains("COUPON_OVERSOLD")
                || rootCauseCodes.contains("REDIS_OVER_ALLOCATED_RISK");
        if (criticalCause && req.getRiskLevel() != RiskLevel.CRITICAL) {
            throw new AgentApiException(
                    HttpStatus.UNPROCESSABLE_ENTITY,
                    "PROPOSAL_RISK_TOO_LOW",
                    "涉及超发或超卖风险的提案 riskLevel 必须为 CRITICAL"
            );
        }

        if (actionType == ActionType.ALIGN_REDIS_STOCK) {
            // 2. PROPOSAL_WRONG_DIRECTION: counter drift while Redis already matches actual.
            if (rootCauseCodes.contains("DB_ISSUED_COUNTER_DRIFT")
                    && redis != null && actual != null && redis.equals(actual)) {
                throw new AgentApiException(
                        HttpStatus.UNPROCESSABLE_ENTITY,
                        "PROPOSAL_WRONG_DIRECTION",
                        "DB_ISSUED_COUNTER_DRIFT 且 Redis 与真实剩余库存一致时，严禁提交 ALIGN_REDIS_STOCK"
                );
            }

            // 3. PROPOSAL_TARGET_INVALID: strict precondition checks on target and counter consistency.
            boolean validTarget = actual != null
                    && dbCounter != null
                    && dbCounter.equals(actual)
                    && target != null
                    && target >= 0
                    && target.equals(actual)
                    && (redis == null || redis < actual);
            if (!validTarget) {
                throw new AgentApiException(
                        HttpStatus.UNPROCESSABLE_ENTITY,
                        "PROPOSAL_TARGET_INVALID",
                        "ALIGN_REDIS_STOCK 目标值或前提不合法：需计数与真实剩余一致、目标等于真实剩余且不得在超分配时调高 Redis"
                );
            }
        }
    }

    private String buildCreateDigest(
            CreateProposalRequest req,
            List<String> rootCauseCodes,
            List<String> evidenceIds,
            List<String> prohibitedActions,
            List<String> precheckChecklist,
            LocalDateTime expiresAtUtc
    ) {
        Map<String, Object> payload = new LinkedHashMap<>();
        payload.put("diagnosisId", req.getDiagnosisId());
        payload.put("traceId", req.getTraceId());
        payload.put("templateNo", req.getTemplateNo());
        payload.put("invariantId", req.getInvariantId());
        payload.put("actionType", req.getActionType().name());
        payload.put("observedRedisRemaining", req.getObservedRedisRemaining());
        payload.put("observedDbCounterRemaining", req.getObservedDbCounterRemaining());
        payload.put("observedActualRemaining", req.getObservedActualRemaining());
        payload.put("recommendedTargetValue", req.getRecommendedTargetValue());
        payload.put("rootCauseCodes", rootCauseCodes);
        payload.put("evidenceIds", evidenceIds);
        payload.put("riskLevel", req.getRiskLevel().name());
        payload.put("riskSummary", req.getRiskSummary());
        payload.put("prohibitedActions", prohibitedActions);
        payload.put("precheckChecklist", precheckChecklist);
        payload.put("expiresAt", UtcTimeUtil.formatUtcIso(expiresAtUtc));
        return RequestDigestUtil.computeDigest(payload);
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
