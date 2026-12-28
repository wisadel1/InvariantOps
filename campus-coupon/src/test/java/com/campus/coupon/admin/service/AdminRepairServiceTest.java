package com.campus.coupon.admin.service;

import com.baomidou.mybatisplus.core.MybatisConfiguration;
import com.baomidou.mybatisplus.core.metadata.TableInfoHelper;
import com.campus.coupon.admin.dto.ProposalDecisionRequest;
import com.campus.coupon.admin.dto.ProposalDetailResponse;
import com.campus.coupon.admin.dto.ProposalExecutionRequest;
import com.campus.coupon.admin.dto.ProposalPageResponse;
import com.campus.coupon.admin.entity.RepairApprovalLog;
import com.campus.coupon.admin.entity.RepairExecutionRecord;
import com.campus.coupon.admin.entity.RepairProposal;
import com.campus.coupon.admin.entity.ReverificationRecord;
import com.campus.coupon.admin.enums.ApprovalDecision;
import com.campus.coupon.admin.enums.ExecutionChannel;
import com.campus.coupon.admin.enums.ExecutionReportedStatus;
import com.campus.coupon.admin.enums.ProposalStatus;
import com.campus.coupon.admin.mapper.RepairApprovalLogMapper;
import com.campus.coupon.admin.mapper.RepairExecutionRecordMapper;
import com.campus.coupon.admin.mapper.RepairProposalMapper;
import com.campus.coupon.admin.mapper.ReverificationRecordMapper;
import com.campus.coupon.admin.util.UtcTimeUtil;
import com.campus.coupon.agent.security.AgentApiException;
import com.fasterxml.jackson.databind.ObjectMapper;
import org.apache.ibatis.builder.MapperBuilderAssistant;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.BeforeAll;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.extension.ExtendWith;
import org.mockito.ArgumentCaptor;
import org.mockito.Mock;
import org.mockito.junit.jupiter.MockitoExtension;
import org.springframework.http.HttpStatus;
import org.springframework.transaction.TransactionStatus;
import org.springframework.transaction.support.TransactionTemplate;

import java.time.Duration;
import java.time.LocalDateTime;
import java.time.ZoneOffset;
import java.util.List;
import java.util.TimeZone;
import java.util.function.Consumer;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertThrows;
import static org.junit.jupiter.api.Assertions.assertTrue;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.ArgumentMatchers.eq;
import static org.mockito.Mockito.lenient;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.verify;
import static org.mockito.Mockito.when;

@ExtendWith(MockitoExtension.class)
class AdminRepairServiceTest {

    @Mock
    private RepairProposalMapper proposalMapper;
    @Mock
    private RepairApprovalLogMapper approvalLogMapper;
    @Mock
    private RepairExecutionRecordMapper executionRecordMapper;
    @Mock
    private ReverificationRecordMapper reverificationRecordMapper;
    @Mock
    private TransactionTemplate transactionTemplate;
    @Mock
    private com.campus.coupon.agent.service.AgentStockService stockService;

    private AdminRepairService service;
    private TimeZone originalTimeZone;

    @BeforeAll
    static void initTableInfo() {
        MapperBuilderAssistant assistant = new MapperBuilderAssistant(new MybatisConfiguration(), "");
        TableInfoHelper.initTableInfo(assistant, RepairProposal.class);
        TableInfoHelper.initTableInfo(assistant, RepairApprovalLog.class);
        TableInfoHelper.initTableInfo(assistant, RepairExecutionRecord.class);
        TableInfoHelper.initTableInfo(assistant, ReverificationRecord.class);
    }

    @BeforeEach
    void setUp() {
        originalTimeZone = TimeZone.getDefault();
        lenient().when(stockService.requireGap(any(), any(), any())).thenReturn("STOCK_GUARD:1:test:0");
        ProposalViewHelper helper = new ProposalViewHelper(
                new ObjectMapper(), proposalMapper, approvalLogMapper, executionRecordMapper, reverificationRecordMapper
        );
        service = new AdminRepairService(
                proposalMapper, approvalLogMapper, executionRecordMapper, stockService, helper, transactionTemplate
        );
        lenient().doAnswer(inv -> {
            Consumer<TransactionStatus> action = inv.getArgument(0);
            action.accept(mock(TransactionStatus.class));
            return null;
        }).when(transactionTemplate).executeWithoutResult(any());
    }

    @AfterEach
    void tearDown() {
        TimeZone.setDefault(originalTimeZone);
    }

    @Test
    void oldOrChangedGuardCannotBeApproved() {
        RepairProposal p = pendingProposal("prop_1", "sha256:ok", UtcTimeUtil.nowUtcSeconds().plusMinutes(30));
        when(proposalMapper.selectOne(any())).thenReturn(p);
        for (String checks : java.util.List.of("[]", "[\"STOCK_GUARD:1:test:1\"]")) {
            p.setPrecheckChecklistJson(checks);
            var req = decisionReq("apr", "sha256:ok", ApprovalDecision.APPROVE);
            assertEquals("PROPOSAL_STATE_CONFLICT",
                    assertThrows(AgentApiException.class, () -> service.decideProposal("prop_1", req)).getCode());
        }
        verify(proposalMapper, org.mockito.Mockito.never()).update(any(), any());
    }

    @Test
    void decideProposal_hashMismatchAndExpiredAndConcurrentCas_return409() {
        RepairProposal proposal = pendingProposal("prop_1", "sha256:expected", UtcTimeUtil.nowUtcSeconds().plusMinutes(30));
        when(approvalLogMapper.selectOne(any())).thenReturn(null);
        when(proposalMapper.selectOne(any())).thenReturn(proposal);

        // Hash mismatch -> 409
        ProposalDecisionRequest badHash = decisionReq("d-1", "sha256:wrong", ApprovalDecision.APPROVE);
        assertEquals("PROPOSAL_HASH_MISMATCH",
                assertThrows(AgentApiException.class, () -> service.decideProposal("prop_1", badHash)).getCode());

        // Concurrent CAS conflict (update returns 0) -> 409
        when(proposalMapper.update(any(), any())).thenReturn(0);
        ProposalDecisionRequest raceReq = decisionReq("d-2", "sha256:expected", ApprovalDecision.APPROVE);
        assertEquals("PROPOSAL_STATE_CONFLICT",
                assertThrows(AgentApiException.class, () -> service.decideProposal("prop_1", raceReq)).getCode());

        // Expired proposal -> 409 PROPOSAL_EXPIRED
        RepairProposal expired = pendingProposal("prop_2", "sha256:expected", UtcTimeUtil.nowUtcSeconds().minusSeconds(10));
        when(proposalMapper.selectOne(any())).thenReturn(expired);
        when(proposalMapper.update(any(), any())).thenReturn(1);
        ProposalDecisionRequest expReq = decisionReq("d-3", "sha256:expected", ApprovalDecision.APPROVE);
        assertEquals("PROPOSAL_EXPIRED",
                assertThrows(AgentApiException.class, () -> service.decideProposal("prop_2", expReq)).getCode());
    }

    @Test
    void decideProposal_underNonUtcSystemTimezone_usesUtcComparisonCorrectly() {
        // COND-02: even if JVM default timezone is Asia/Shanghai (+08:00), UTC expiry must be accurate.
        TimeZone.setDefault(TimeZone.getTimeZone("Asia/Shanghai"));

        // Fresh proposal expiring 30 min from UTC now (NOT expired)
        RepairProposal fresh = pendingProposal("prop_fresh", "sha256:ok", LocalDateTime.now(ZoneOffset.UTC).plusMinutes(30));
        when(approvalLogMapper.selectOne(any())).thenReturn(null);
        when(proposalMapper.selectOne(any())).thenReturn(fresh);
        when(proposalMapper.update(any(), any())).thenReturn(1);

        ProposalDetailResponse approved = service.decideProposal(
                "prop_fresh", decisionReq("d-tz-1", "sha256:ok", ApprovalDecision.APPROVE)
        );
        assertEquals("APPROVED_AWAITING_EXECUTION", approved.getStatus());

        // Overdue proposal expired 1 min ago UTC (MUST be caught even under UTC+8)
        RepairProposal overdue = pendingProposal("prop_overdue", "sha256:ok", LocalDateTime.now(ZoneOffset.UTC).minusMinutes(1));
        when(proposalMapper.selectOne(any())).thenReturn(overdue);
        assertEquals("PROPOSAL_EXPIRED",
                assertThrows(AgentApiException.class,
                        () -> service.decideProposal("prop_overdue", decisionReq("d-tz-2", "sha256:ok", ApprovalDecision.APPROVE)))
                        .getCode());
    }

    @Test
    void decideProposal_idempotencyReplayAndConflict() {
        RepairProposal proposal = pendingProposal("prop_1", "sha256:ok", UtcTimeUtil.nowUtcSeconds().plusMinutes(30));
        when(approvalLogMapper.selectOne(any())).thenReturn(null);
        when(proposalMapper.selectOne(any())).thenReturn(proposal);
        when(proposalMapper.update(any(), any())).thenReturn(1);

        ProposalDecisionRequest req = decisionReq("d-idem", "sha256:ok", ApprovalDecision.APPROVE);
        service.decideProposal("prop_1", req);

        ArgumentCaptor<RepairApprovalLog> captor = ArgumentCaptor.forClass(RepairApprovalLog.class);
        verify(approvalLogMapper).insert(captor.capture());
        RepairApprovalLog stored = captor.getValue();

        when(approvalLogMapper.selectOne(any())).thenReturn(stored);
        ProposalDetailResponse replay = service.decideProposal("prop_1", req);
        assertEquals("APPROVED_AWAITING_EXECUTION", replay.getStatus());

        ProposalDecisionRequest conflictReq = decisionReq("d-idem", "sha256:ok", ApprovalDecision.REJECT);
        AgentApiException conflict = assertThrows(AgentApiException.class, () -> service.decideProposal("prop_1", conflictReq));
        assertEquals(HttpStatus.CONFLICT, conflict.getHttpStatus());
        assertEquals("IDEMPOTENCY_KEY_CONFLICT", conflict.getCode());
    }

    @Test
    void recordExecution_unapprovedReturns409AndApprovedAdvancesToSuccess() {
        RepairProposal pending = pendingProposal("prop_1", "sha256:ok", UtcTimeUtil.nowUtcSeconds().plusMinutes(30));
        when(executionRecordMapper.selectOne(any())).thenReturn(null);
        when(proposalMapper.selectOne(any())).thenReturn(pending);

        ProposalExecutionRequest execReq = executionReq("ex-1", "sha256:ok", ExecutionReportedStatus.SUCCESS);
        assertEquals("PROPOSAL_STATE_CONFLICT",
                assertThrows(AgentApiException.class, () -> service.recordExecution("prop_1", execReq)).getCode());

        pending.setStatus(ProposalStatus.APPROVED_AWAITING_EXECUTION.name());
        when(proposalMapper.update(any(), any())).thenReturn(1);
        ProposalDetailResponse updated = service.recordExecution("prop_1", execReq);
        assertEquals("EXECUTION_REPORTED_SUCCESS", updated.getStatus());
    }

    @Test
    void listProposals_expiredFilterPassesUtcClock() {
        TimeZone.setDefault(TimeZone.getTimeZone("Asia/Shanghai"));
        RepairProposal overdue = pendingProposal("prop_exp", "sha256:ok", LocalDateTime.now(ZoneOffset.UTC).minusMinutes(2));
        LocalDateTime before = LocalDateTime.now(ZoneOffset.UTC);
        when(proposalMapper.countProposals(eq("EXPIRED"), eq("T1"), any())).thenReturn(1L);
        when(proposalMapper.listProposals(eq("EXPIRED"), eq("T1"), any(), eq(20), eq(0))).thenReturn(List.of(overdue));

        ProposalPageResponse page = service.listProposals("EXPIRED", "T1", 1, 20);
        LocalDateTime after = LocalDateTime.now(ZoneOffset.UTC);

        ArgumentCaptor<LocalDateTime> utcCaptor = ArgumentCaptor.forClass(LocalDateTime.class);
        verify(proposalMapper).countProposals(eq("EXPIRED"), eq("T1"), utcCaptor.capture());
        assertTrue(Duration.between(before.minusSeconds(2), utcCaptor.getValue()).toSeconds() >= 0
                && Duration.between(utcCaptor.getValue(), after.plusSeconds(2)).toSeconds() >= 0);
        assertEquals(1, page.getTotal());
        assertEquals("EXPIRED", page.getItems().get(0).getStatus());
    }

    private RepairProposal pendingProposal(String id, String hash, LocalDateTime expiresAtUtc) {
        RepairProposal p = new RepairProposal();
        p.setProposalId(id);
        p.setDiagnosisId("diag_1");
        p.setTraceId("tr_1");
        p.setTemplateNo("T1");
        p.setInvariantId("STOCK_CONSISTENCY");
        p.setActionType("ALIGN_REDIS_STOCK");
        p.setStatus(ProposalStatus.PENDING_REVIEW.name());
        p.setProposalVersion(1);
        p.setProposalHash(hash);
        p.setExpiresAt(expiresAtUtc);
        p.setCreatedAt(UtcTimeUtil.nowUtcSeconds());
        p.setUpdatedAt(UtcTimeUtil.nowUtcSeconds());
        p.setRootCauseCodesJson("[\"REDIS_PRE_DEDUCT_LEAK\"]");
        p.setEvidenceIdsJson("[\"E1\"]");
        p.setProhibitedActionsJson("[\"NO_SQL\"]");
        p.setPrecheckChecklistJson("[\"CHECK_MQ\",\"STOCK_GUARD:1:test:0\"]");
        return p;
    }

    private ProposalDecisionRequest decisionReq(String idemKey, String expectedHash, ApprovalDecision decision) {
        ProposalDecisionRequest req = new ProposalDecisionRequest();
        req.setIdempotencyKey(idemKey);
        req.setExpectedProposalHash(expectedHash);
        req.setDecision(decision);
        req.setApprover("sre-alice");
        req.setComment("checked");
        return req;
    }

    private ProposalExecutionRequest executionReq(String idemKey, String expectedHash, ExecutionReportedStatus status) {
        ProposalExecutionRequest req = new ProposalExecutionRequest();
        req.setIdempotencyKey(idemKey);
        req.setExpectedProposalHash(expectedHash);
        req.setExecutor("sre-bob");
        req.setExecutionChannel(ExecutionChannel.OPS_RUNBOOK);
        req.setExternalTicketId("CHG-1001");
        req.setReportedStatus(status);
        req.setExecutedActionSummary("aligned redis key to 80");
        req.setExecutedAt(UtcTimeUtil.formatUtcIso(UtcTimeUtil.nowUtcSeconds()));
        return req;
    }
}
