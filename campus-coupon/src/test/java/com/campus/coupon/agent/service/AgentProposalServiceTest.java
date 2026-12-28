package com.campus.coupon.agent.service;

import com.baomidou.mybatisplus.core.MybatisConfiguration;
import com.baomidou.mybatisplus.core.metadata.TableInfoHelper;
import com.campus.coupon.admin.dto.ProposalDetailResponse;
import com.campus.coupon.admin.entity.RepairProposal;
import com.campus.coupon.admin.entity.ReverificationRecord;
import com.campus.coupon.admin.enums.ActionType;
import com.campus.coupon.admin.enums.ProposalStatus;
import com.campus.coupon.admin.enums.ReverificationVerdict;
import com.campus.coupon.admin.enums.RiskLevel;
import com.campus.coupon.admin.mapper.RepairApprovalLogMapper;
import com.campus.coupon.admin.mapper.RepairExecutionRecordMapper;
import com.campus.coupon.admin.mapper.RepairProposalMapper;
import com.campus.coupon.admin.mapper.ReverificationRecordMapper;
import com.campus.coupon.admin.service.ProposalViewHelper;
import com.campus.coupon.admin.util.UtcTimeUtil;
import com.campus.coupon.agent.controller.AgentController;
import com.campus.coupon.agent.dto.request.CreateProposalRequest;
import com.campus.coupon.agent.dto.request.SubmitReverificationRequest;
import com.campus.coupon.agent.security.AgentApiException;
import com.campus.coupon.agent.security.AgentApiExceptionHandler;
import com.fasterxml.jackson.databind.ObjectMapper;
import org.apache.ibatis.builder.MapperBuilderAssistant;
import org.junit.jupiter.api.BeforeAll;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.extension.ExtendWith;
import org.mockito.Mock;
import org.mockito.junit.jupiter.MockitoExtension;
import org.springframework.data.redis.core.StringRedisTemplate;
import org.springframework.http.HttpStatus;
import org.springframework.http.MediaType;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.test.web.servlet.MockMvc;
import org.springframework.test.web.servlet.setup.MockMvcBuilders;
import org.springframework.transaction.TransactionStatus;
import org.springframework.transaction.support.TransactionTemplate;

import java.time.LocalDateTime;
import java.util.List;
import java.util.Map;
import java.util.function.Consumer;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertThrows;
import static org.junit.jupiter.api.Assertions.assertTrue;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.Mockito.lenient;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.verify;
import static org.mockito.Mockito.when;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.post;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.jsonPath;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.status;

@ExtendWith(MockitoExtension.class)
class AgentProposalServiceTest {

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
    private AgentStockService stockService;

    private AgentProposalService service;
    private final ObjectMapper objectMapper = new ObjectMapper();

    @BeforeAll
    static void initTableInfo() {
        MapperBuilderAssistant assistant = new MapperBuilderAssistant(new MybatisConfiguration(), "");
        TableInfoHelper.initTableInfo(assistant, RepairProposal.class);
        TableInfoHelper.initTableInfo(assistant, ReverificationRecord.class);
    }

    @BeforeEach
    void setUp() {
        lenient().when(stockService.requireGap(any(), any(), any())).thenReturn("STOCK_GUARD:1:test:0");
        ProposalViewHelper helper = new ProposalViewHelper(
                objectMapper, proposalMapper, approvalLogMapper, executionRecordMapper, reverificationRecordMapper
        );
        service = new AgentProposalService(proposalMapper, reverificationRecordMapper, helper, transactionTemplate, stockService);

        lenient().doAnswer(inv -> {
            Consumer<TransactionStatus> action = inv.getArgument(0);
            action.accept(mock(TransactionStatus.class));
            return null;
        }).when(transactionTemplate).executeWithoutResult(any());
    }

    @Test
    void createProposal_unknownSqlField_returns422ForbiddenFieldViaMockMvc() throws Exception {
        AgentController controller = new AgentController(
                mock(JdbcTemplate.class),
                mock(StringRedisTemplate.class),
                mock(AgentStockService.class),
                mock(AgentAuditService.class),
                mock(AgentInvariantService.class),
                mock(AgentLogService.class),
                service
        );
        MockMvc mvc = MockMvcBuilders.standaloneSetup(controller)
                .setControllerAdvice(new AgentApiExceptionHandler())
                .build();

        String badJson = """
                {
                  "idempotencyKey": "idem-sql",
                  "diagnosisId": "diag-1",
                  "traceId": "tr-1",
                  "templateNo": "T1",
                  "invariantId": "STOCK_CONSISTENCY",
                  "actionType": "ALIGN_REDIS_STOCK",
                  "rootCauseCodes": ["REDIS_PRE_DEDUCT_LEAK"],
                  "evidenceIds": ["E1"],
                  "riskLevel": "HIGH",
                  "riskSummary": "sum",
                  "prohibitedActions": ["NO_SQL"],
                  "precheckChecklist": ["CHECK_MQ"],
                  "expiresAt": "2026-12-23T12:00:00Z",
                  "sql": "UPDATE coupon_template SET issued_quantity=0"
                }
                """;

        mvc.perform(post("/api/agent/proposals")
                        .contentType(MediaType.APPLICATION_JSON)
                        .content(badJson))
                .andExpect(status().isUnprocessableEntity())
                .andExpect(jsonPath("$.code").value("PROPOSAL_FORBIDDEN_FIELD"));
    }

    @Test
    void createProposal_invalidActionTypeEnum_returns422InvalidEnumValueViaMockMvc() throws Exception {
        AgentController controller = new AgentController(
                mock(JdbcTemplate.class),
                mock(StringRedisTemplate.class),
                mock(AgentStockService.class),
                mock(AgentAuditService.class),
                mock(AgentInvariantService.class),
                mock(AgentLogService.class),
                service
        );
        MockMvc mvc = MockMvcBuilders.standaloneSetup(controller)
                .setControllerAdvice(new AgentApiExceptionHandler())
                .build();

        String badEnumJson = """
                {
                  "idempotencyKey": "idem-enum",
                  "diagnosisId": "diag-1",
                  "traceId": "tr-1",
                  "templateNo": "T1",
                  "invariantId": "STOCK_CONSISTENCY",
                  "actionType": "DROP_TABLE",
                  "rootCauseCodes": ["REDIS_PRE_DEDUCT_LEAK"],
                  "evidenceIds": ["E1"],
                  "riskLevel": "HIGH",
                  "riskSummary": "sum",
                  "prohibitedActions": ["NO_SQL"],
                  "precheckChecklist": ["CHECK_MQ"],
                  "expiresAt": "2026-12-23T12:00:00Z"
                }
                """;

        mvc.perform(post("/api/agent/proposals")
                        .contentType(MediaType.APPLICATION_JSON)
                        .content(badEnumJson))
                .andExpect(status().isUnprocessableEntity())
                .andExpect(jsonPath("$.code").value("INVALID_ENUM_VALUE"));
    }

    @Test
    void createProposal_duplicateKeyException_returns409DuplicateKeyConflictViaMockMvc() throws Exception {
        AgentProposalService throwingService = mock(AgentProposalService.class);
        when(throwingService.createProposal(any()))
                .thenThrow(new org.springframework.dao.DuplicateKeyException("uk_idempotency_key"));
        AgentController controller = new AgentController(
                mock(JdbcTemplate.class),
                mock(StringRedisTemplate.class),
                mock(AgentStockService.class),
                mock(AgentAuditService.class),
                mock(AgentInvariantService.class),
                mock(AgentLogService.class),
                throwingService
        );
        MockMvc mvc = MockMvcBuilders.standaloneSetup(controller)
                .setControllerAdvice(new AgentApiExceptionHandler())
                .build();

        String json = objectMapper.writeValueAsString(validAlignRequest("idem-dup"));
        mvc.perform(post("/api/agent/proposals")
                        .contentType(MediaType.APPLICATION_JSON)
                        .content(json))
                .andExpect(status().isConflict())
                .andExpect(jsonPath("$.code").value("DUPLICATE_KEY_CONFLICT"));
    }

    @Test
    void createProposal_expiresAtRangeValidation_enforcesWindow() {
        LocalDateTime fixedNow = LocalDateTime.of(2026, 12, 23, 8, 0, 0);
        ProposalViewHelper helper = new ProposalViewHelper(
                objectMapper, proposalMapper, approvalLogMapper, executionRecordMapper, reverificationRecordMapper
        );
        AgentProposalService fixedClockService = new AgentProposalService(
                proposalMapper, reverificationRecordMapper, helper, transactionTemplate, stockService
        ) {
            @Override
            protected LocalDateTime nowUtc() {
                return fixedNow;
            }
        };
        when(proposalMapper.selectOne(any())).thenReturn(null);

        CreateProposalRequest past = validAlignRequest("idem-exp-1");
        past.setExpiresAt(UtcTimeUtil.formatUtcIso(fixedNow.minusSeconds(10)));
        assertEquals("PROPOSAL_EXPIRES_AT_INVALID",
                assertThrows(AgentApiException.class, () -> fixedClockService.createProposal(past)).getCode());

        CreateProposalRequest boundaryLow = validAlignRequest("idem-exp-2");
        boundaryLow.setExpiresAt(UtcTimeUtil.formatUtcIso(fixedNow.plusSeconds(60)));
        assertEquals("PROPOSAL_EXPIRES_AT_INVALID",
                assertThrows(AgentApiException.class, () -> fixedClockService.createProposal(boundaryLow)).getCode());

        CreateProposalRequest tooFar = validAlignRequest("idem-exp-3");
        tooFar.setExpiresAt(UtcTimeUtil.formatUtcIso(fixedNow.plusSeconds(86_401)));
        assertEquals("PROPOSAL_EXPIRES_AT_INVALID",
                assertThrows(AgentApiException.class, () -> fixedClockService.createProposal(tooFar)).getCode());

        CreateProposalRequest boundaryHigh = validAlignRequest("idem-exp-4");
        boundaryHigh.setExpiresAt(UtcTimeUtil.formatUtcIso(fixedNow.plusSeconds(86_400)));
        assertTrue(fixedClockService.createProposal(boundaryHigh).created());
    }

    @Test
    void createProposal_wrongDirectionAndInvalidTargetAndLowRisk_rejectedWith422() {
        when(proposalMapper.selectOne(any())).thenReturn(null);

        CreateProposalRequest wrongDir = validAlignRequest("idem-1");
        wrongDir.setRootCauseCodes(List.of("DB_ISSUED_COUNTER_DRIFT"));
        wrongDir.setObservedRedisRemaining(80);
        wrongDir.setObservedDbCounterRemaining(85);
        wrongDir.setObservedActualRemaining(80);
        wrongDir.setRecommendedTargetValue(80);
        assertEquals("PROPOSAL_WRONG_DIRECTION",
                assertThrows(AgentApiException.class, () -> service.createProposal(wrongDir)).getCode());

        CreateProposalRequest badTarget = validAlignRequest("idem-2");
        badTarget.setRecommendedTargetValue(85);
        assertEquals("PROPOSAL_TARGET_INVALID",
                assertThrows(AgentApiException.class, () -> service.createProposal(badTarget)).getCode());

        CreateProposalRequest lowRisk = validAlignRequest("idem-3");
        lowRisk.setRootCauseCodes(List.of("COUPON_OVERSOLD"));
        lowRisk.setRiskLevel(RiskLevel.HIGH);
        assertEquals("PROPOSAL_RISK_TOO_LOW",
                assertThrows(AgentApiException.class, () -> service.createProposal(lowRisk)).getCode());
    }

    @Test
    void createProposal_idempotencyReplay200AndConflict409() {
        when(proposalMapper.selectOne(any())).thenReturn(null);
        CreateProposalRequest req = validAlignRequest("idem-ok");

        AgentProposalService.ProposalCreateResult created = service.createProposal(req);
        assertTrue(created.created());
        assertEquals("PENDING_REVIEW", created.body().getStatus());
        assertTrue(created.body().getProposalHash().startsWith("sha256:"));

        RepairProposal stored = new RepairProposal();
        stored.setProposalId(created.body().getProposalId());
        stored.setIdempotencyKey("idem-ok");
        // Capture digest via a real insert spy by re-running with stored matching digest
        org.mockito.ArgumentCaptor<RepairProposal> captor = org.mockito.ArgumentCaptor.forClass(RepairProposal.class);
        verify(proposalMapper).insert(captor.capture());
        stored = captor.getValue();

        when(proposalMapper.selectOne(any())).thenReturn(stored);
        AgentProposalService.ProposalCreateResult replay = service.createProposal(req);
        assertFalse(replay.created());
        assertEquals(stored.getProposalId(), replay.body().getProposalId());

        CreateProposalRequest tampered = validAlignRequest("idem-ok");
        tampered.setRiskSummary("changed summary");
        AgentApiException conflict = assertThrows(AgentApiException.class, () -> service.createProposal(tampered));
        assertEquals(HttpStatus.CONFLICT, conflict.getHttpStatus());
        assertEquals("IDEMPOTENCY_KEY_CONFLICT", conflict.getCode());
    }

    @Test
    void submitReverification_rulesAndRetryAfterRecoveredAndSecondAttempt() {
        RepairProposal proposal = new RepairProposal();
        proposal.setProposalId("prop_1");
        proposal.setDiagnosisId("diag_1");
        proposal.setTraceId("orig-trace");
        proposal.setStatus(ProposalStatus.PENDING_REVIEW.name());
        proposal.setProposalVersion(1);

        SubmitReverificationRequest req = validReverifyRequest("rev-idem-1", "reverify-trace-1", ReverificationVerdict.VERIFIED_INCONCLUSIVE);

        // PENDING_REVIEW -> 409
        when(reverificationRecordMapper.selectOne(any())).thenReturn(null);
        when(proposalMapper.selectOne(any())).thenReturn(proposal);
        assertEquals("PROPOSAL_STATE_CONFLICT",
                assertThrows(AgentApiException.class, () -> service.submitReverification("prop_1", req)).getCode());

        // Same traceId -> 422
        proposal.setStatus(ProposalStatus.EXECUTION_REPORTED_SUCCESS.name());
        SubmitReverificationRequest sameTrace = validReverifyRequest("rev-idem-2", "orig-trace", ReverificationVerdict.VERIFIED_RECOVERED);
        assertEquals("REVERIFY_TRACE_MUST_DIFFER",
                assertThrows(AgentApiException.class, () -> service.submitReverification("prop_1", sameTrace)).getCode());

        // EXECUTION_REPORTED_SUCCESS -> VERIFIED_INCONCLUSIVE succeeds
        when(proposalMapper.update(any(), any())).thenReturn(1);
        AgentProposalService.ReverificationResult first = service.submitReverification("prop_1", req);
        assertFalse(first.idempotentReplay());
        assertEquals("VERIFIED_INCONCLUSIVE", first.body().getVerdict());

        // Secondary reverification from VERIFIED_INCONCLUSIVE -> VERIFIED_RECOVERED succeeds
        proposal.setStatus(ProposalStatus.VERIFIED_INCONCLUSIVE.name());
        SubmitReverificationRequest secondReq = validReverifyRequest("rev-idem-3", "reverify-trace-2", ReverificationVerdict.VERIFIED_RECOVERED);
        AgentProposalService.ReverificationResult second = service.submitReverification("prop_1", secondReq);
        assertEquals("VERIFIED_RECOVERED", second.body().getVerdict());

        // New key after VERIFIED_RECOVERED -> 409
        proposal.setStatus(ProposalStatus.VERIFIED_RECOVERED.name());
        SubmitReverificationRequest thirdReq = validReverifyRequest("rev-idem-4", "reverify-trace-3", ReverificationVerdict.VERIFIED_STILL_FAILING);
        assertEquals("PROPOSAL_STATE_CONFLICT",
                assertThrows(AgentApiException.class, () -> service.submitReverification("prop_1", thirdReq)).getCode());

        // Retry with SAME idempotencyKey after VERIFIED_RECOVERED -> 200 idempotent replay!
        org.mockito.ArgumentCaptor<ReverificationRecord> recCaptor = org.mockito.ArgumentCaptor.forClass(ReverificationRecord.class);
        verify(reverificationRecordMapper, org.mockito.Mockito.times(2)).insert(recCaptor.capture());
        ReverificationRecord secondStored = recCaptor.getAllValues().get(1);
        when(reverificationRecordMapper.selectOne(any())).thenReturn(secondStored);

        AgentProposalService.ReverificationResult replay = service.submitReverification("prop_1", secondReq);
        assertTrue(replay.idempotentReplay());
        assertEquals(secondStored.getReverificationId(), replay.body().getReverificationId());
    }

    @Test
    void getProposal_overdue_lazilyExpiresViaCas() {
        RepairProposal overdue = new RepairProposal();
        overdue.setProposalId("prop_old");
        overdue.setStatus(ProposalStatus.PENDING_REVIEW.name());
        overdue.setProposalVersion(1);
        overdue.setExpiresAt(UtcTimeUtil.nowUtcSeconds().minusMinutes(5));
        when(proposalMapper.selectOne(any())).thenReturn(overdue);
        when(proposalMapper.update(any(), any())).thenReturn(1);

        ProposalDetailResponse detail = service.getProposal("prop_old");

        assertEquals("EXPIRED", detail.getStatus());
        assertEquals(2, detail.getProposalVersion());
    }

    private CreateProposalRequest validAlignRequest(String idemKey) {
        CreateProposalRequest req = new CreateProposalRequest();
        req.setIdempotencyKey(idemKey);
        req.setDiagnosisId("diag-1");
        req.setTraceId("tr-1");
        req.setTemplateNo("T202601");
        req.setInvariantId("STOCK_CONSISTENCY");
        req.setActionType(ActionType.ALIGN_REDIS_STOCK);
        req.setObservedRedisRemaining(75);
        req.setObservedDbCounterRemaining(80);
        req.setObservedActualRemaining(80);
        req.setRecommendedTargetValue(80);
        req.setRootCauseCodes(List.of("REDIS_PRE_DEDUCT_LEAK"));
        req.setEvidenceIds(List.of("E001"));
        req.setRiskLevel(RiskLevel.HIGH);
        req.setRiskSummary("align redis to authoritative count");
        req.setProhibitedActions(List.of("DO_NOT_WRITE_DB"));
        req.setPrecheckChecklist(List.of("CHECK_MQ_IDLE"));
        req.setExpiresAt(UtcTimeUtil.formatUtcIso(UtcTimeUtil.nowUtcSeconds().plusHours(1)));
        return req;
    }

    private SubmitReverificationRequest validReverifyRequest(
            String idemKey, String reverifyTraceId, ReverificationVerdict verdict
    ) {
        SubmitReverificationRequest req = new SubmitReverificationRequest();
        req.setIdempotencyKey(idemKey);
        req.setVerificationId("ver_12345678");
        req.setReverifyTraceId(reverifyTraceId);
        req.setVerdict(verdict);
        req.setBeforeSnapshot(Map.of("redis", 75));
        req.setAfterSnapshot(Map.of("redis", 80));
        req.setEvidenceIds(List.of("E101"));
        req.setSummary("reverified");
        req.setVerifiedAt(UtcTimeUtil.formatUtcIso(UtcTimeUtil.nowUtcSeconds()));
        return req;
    }
}
