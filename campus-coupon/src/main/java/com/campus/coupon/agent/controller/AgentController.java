package com.campus.coupon.agent.controller;

import com.campus.coupon.admin.dto.ProposalDetailResponse;
import com.campus.coupon.admin.dto.ProposalDetailResponse.ReverificationRecordView;
import com.campus.coupon.agent.dto.request.CreateProposalRequest;
import com.campus.coupon.agent.dto.request.SubmitReverificationRequest;
import com.campus.coupon.agent.dto.response.AgentHealthResponse;
import com.campus.coupon.agent.dto.response.AgentInvariantVerifyResponse;
import com.campus.coupon.agent.dto.response.AgentIssuanceAuditResponse;
import com.campus.coupon.agent.dto.response.AgentLogQueryResponse;
import com.campus.coupon.agent.dto.response.AgentOrderAuditResponse;
import com.campus.coupon.agent.dto.response.AgentStockSnapshotResponse;
import com.campus.coupon.agent.service.AgentAuditService;
import com.campus.coupon.agent.service.AgentInvariantService;
import com.campus.coupon.agent.service.AgentLogService;
import com.campus.coupon.agent.service.AgentProposalService;
import com.campus.coupon.agent.service.AgentProposalService.ProposalCreateResult;
import com.campus.coupon.agent.service.AgentProposalService.ReverificationResult;
import com.campus.coupon.agent.service.AgentStockService;
import jakarta.validation.Valid;
import lombok.RequiredArgsConstructor;
import lombok.extern.slf4j.Slf4j;
import org.springframework.data.redis.core.RedisCallback;
import org.springframework.data.redis.core.StringRedisTemplate;
import org.springframework.http.HttpStatus;
import org.springframework.http.ResponseEntity;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RequestParam;
import org.springframework.web.bind.annotation.RestController;

import java.time.Instant;
import java.time.temporal.ChronoUnit;

/**
 * Deterministic read-only diagnostic APIs and controlled proposal/reverification APIs
 * for InvariantOps Agent (ADR-005 / ADR-006).
 * Authentication is enforced by ApiKeyAuthInterceptor; errors are formatted by AgentApiExceptionHandler.
 */
@Slf4j
@RestController
@RequestMapping("/api/agent")
@RequiredArgsConstructor
public class AgentController {

    private final JdbcTemplate jdbcTemplate;
    private final StringRedisTemplate stringRedisTemplate;
    private final AgentStockService agentStockService;
    private final AgentAuditService agentAuditService;
    private final AgentInvariantService agentInvariantService;
    private final AgentLogService agentLogService;
    private final AgentProposalService agentProposalService;

    @GetMapping("/health")
    public ResponseEntity<AgentHealthResponse> health() {
        String mysql = "ok";
        String redis = "ok";
        try {
            jdbcTemplate.queryForObject("SELECT 1", Integer.class);
        } catch (Exception e) {
            log.warn("Agent health MySQL check failed: {}", e.getMessage());
            mysql = "error";
        }
        try {
            String pong = stringRedisTemplate.execute((RedisCallback<String>) connection -> connection.ping());
            if (pong == null || pong.isBlank()) {
                redis = "error";
            }
        } catch (Exception e) {
            log.warn("Agent health Redis check failed: {}", e.getMessage());
            redis = "error";
        }
        boolean mysqlHealthy = "ok".equals(mysql);
        AgentHealthResponse body = new AgentHealthResponse(
                mysqlHealthy ? "ok" : "error",
                mysql,
                redis,
                Instant.now().truncatedTo(ChronoUnit.SECONDS).toString()
        );
        return ResponseEntity.status(mysqlHealthy ? HttpStatus.OK : HttpStatus.SERVICE_UNAVAILABLE).body(body);
    }

    @GetMapping("/stock/{templateNo}")
    public AgentStockSnapshotResponse stock(@PathVariable String templateNo) {
        return agentStockService.getStockSnapshot(templateNo);
    }

    @GetMapping("/invariants/verify/{templateNo}")
    public AgentInvariantVerifyResponse verifyInvariants(
            @PathVariable String templateNo,
            @RequestParam(defaultValue = "3") int samples,
            @RequestParam(defaultValue = "1000") int intervalMs
    ) {
        return agentInvariantService.verify(templateNo, samples, intervalMs);
    }

    @GetMapping("/audit/issuance/{templateNo}")
    public AgentIssuanceAuditResponse auditIssuance(
            @PathVariable String templateNo,
            @RequestParam(defaultValue = "1") int page,
            @RequestParam(defaultValue = "20") int pageSize
    ) {
        return agentAuditService.auditIssuance(templateNo, page, pageSize);
    }

    @GetMapping("/audit/orders/{templateNo}")
    public AgentOrderAuditResponse auditOrders(
            @PathVariable String templateNo,
            @RequestParam(defaultValue = "20") int sampleLimit
    ) {
        return agentAuditService.auditOrders(templateNo, sampleLimit);
    }

    @GetMapping("/logs")
    public AgentLogQueryResponse queryLogs(
            @RequestParam(required = false) String traceId,
            @RequestParam(required = false) String from,
            @RequestParam(required = false) String to,
            @RequestParam(required = false) String level,
            @RequestParam(required = false) String keyword,
            @RequestParam(defaultValue = "50") int limit
    ) {
        return agentLogService.queryLogs(traceId, from, to, level, keyword, limit);
    }

    @PostMapping("/proposals")
    public ResponseEntity<ProposalDetailResponse> createProposal(
            @Valid @RequestBody CreateProposalRequest request
    ) {
        ProposalCreateResult result = agentProposalService.createProposal(request);
        HttpStatus status = result.created() ? HttpStatus.CREATED : HttpStatus.OK;
        return ResponseEntity.status(status).body(result.body());
    }

    @GetMapping("/proposals/{proposalId}")
    public ProposalDetailResponse getProposal(@PathVariable String proposalId) {
        return agentProposalService.getProposal(proposalId);
    }

    @PostMapping("/proposals/{proposalId}/reverification")
    public ResponseEntity<ReverificationRecordView> submitReverification(
            @PathVariable String proposalId,
            @Valid @RequestBody SubmitReverificationRequest request
    ) {
        ReverificationResult result = agentProposalService.submitReverification(proposalId, request);
        return ResponseEntity.status(HttpStatus.OK).body(result.body());
    }
}
