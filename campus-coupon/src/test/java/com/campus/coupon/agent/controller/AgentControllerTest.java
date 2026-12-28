package com.campus.coupon.agent.controller;

import com.campus.coupon.agent.dto.response.AgentInvariantVerifyResponse;
import com.campus.coupon.agent.dto.response.AgentIssuanceAuditResponse;
import com.campus.coupon.agent.dto.response.AgentOrderAuditResponse;
import com.campus.coupon.agent.dto.response.AgentStockSnapshotResponse;
import com.campus.coupon.agent.dto.response.AgentStockSnapshotResponse.MySqlStock;
import com.campus.coupon.agent.dto.response.AgentStockSnapshotResponse.RedisStock;
import com.campus.coupon.agent.security.AgentApiException;
import com.campus.coupon.agent.security.AgentApiExceptionHandler;
import com.campus.coupon.agent.security.ApiKeyAuthInterceptor;
import com.campus.coupon.agent.service.AgentAuditService;
import com.campus.coupon.agent.service.AgentInvariantService;
import com.campus.coupon.agent.service.AgentLogService;
import com.campus.coupon.agent.service.AgentProposalService;
import com.campus.coupon.agent.service.AgentStockService;
import com.campus.coupon.common.GlobalExceptionHandler;
import com.campus.coupon.common.TraceIdFilter;
import com.fasterxml.jackson.databind.ObjectMapper;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.extension.ExtendWith;
import org.mockito.InjectMocks;
import org.mockito.Mock;
import org.mockito.junit.jupiter.MockitoExtension;
import org.springframework.dao.DataAccessResourceFailureException;
import org.springframework.data.redis.connection.RedisConnection;
import org.springframework.data.redis.core.RedisCallback;
import org.springframework.data.redis.core.StringRedisTemplate;
import org.springframework.http.HttpStatus;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.test.util.ReflectionTestUtils;
import org.springframework.test.web.servlet.MockMvc;
import org.springframework.test.web.servlet.setup.MockMvcBuilders;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RestController;

import java.util.List;
import java.util.Map;

import static org.mockito.ArgumentMatchers.any;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.never;
import static org.mockito.Mockito.verify;
import static org.mockito.Mockito.when;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.get;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.header;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.jsonPath;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.status;

/**
 * Contract tests for Agent/Admin dual-key auth, scoped exception handler, and diagnostic routes.
 * Updated from legacy HTTP 200 Result<T> assertions per ADR-005 / ADR-006 (TASK-101).
 */
@ExtendWith(MockitoExtension.class)
class AgentControllerTest {

    private static final String AGENT_KEY = "secret-agent-key";
    private static final String ADMIN_KEY = "secret-admin-key";

    @Mock
    private JdbcTemplate jdbcTemplate;

    @Mock
    private StringRedisTemplate stringRedisTemplate;

    @Mock
    private AgentStockService agentStockService;

    @Mock
    private AgentAuditService agentAuditService;

    @Mock
    private AgentInvariantService agentInvariantService;

    @Mock
    private AgentLogService agentLogService;

    @Mock
    private AgentProposalService agentProposalService;

    @InjectMocks
    private AgentController agentController;

    private ApiKeyAuthInterceptor authInterceptor;
    private MockMvc mockMvc;

    @RestController
    @RequestMapping("/api/admin/repairs")
    static class StubAdminController {
        @GetMapping("/ping")
        public Map<String, String> ping() {
            return Map.of("status", "ok");
        }
    }

    @BeforeEach
    void setUp() {
        authInterceptor = new ApiKeyAuthInterceptor(new ObjectMapper());
        ReflectionTestUtils.setField(authInterceptor, "agentApiKey", AGENT_KEY);
        ReflectionTestUtils.setField(authInterceptor, "adminApiKey", ADMIN_KEY);

        mockMvc = MockMvcBuilders.standaloneSetup(agentController, new StubAdminController())
                .addFilters(new TraceIdFilter())
                .addInterceptors(authInterceptor)
                .setControllerAdvice(new AgentApiExceptionHandler(), new GlobalExceptionHandler())
                .build();
    }

    @Test
    void stock_missingApiKey_returnsHttp401WithTraceId() throws Exception {
        mockMvc.perform(get("/api/agent/stock/T202601")
                        .header(TraceIdFilter.TRACE_ID_HEADER, "diag-missing-1"))
                .andExpect(status().isUnauthorized())
                .andExpect(header().string(TraceIdFilter.TRACE_ID_HEADER, "diag-missing-1"))
                .andExpect(jsonPath("$.code").value("UNAUTHORIZED"))
                .andExpect(jsonPath("$.traceId").value("diag-missing-1"))
                .andExpect(jsonPath("$.timestamp").isNotEmpty());

        verify(agentStockService, never()).getStockSnapshot("T202601");
    }

    @Test
    void stock_wrongApiKey_returnsHttp401() throws Exception {
        mockMvc.perform(get("/api/agent/stock/T202601")
                        .header("X-Agent-Api-Key", "wrong-key"))
                .andExpect(status().isUnauthorized())
                .andExpect(jsonPath("$.code").value("UNAUTHORIZED"));

        verify(agentStockService, never()).getStockSnapshot("T202601");
    }

    @Test
    void stock_blankAgentOrAdminConfig_failsClosedWith401() throws Exception {
        ReflectionTestUtils.setField(authInterceptor, "agentApiKey", "");
        mockMvc.perform(get("/api/agent/stock/T202601")
                        .header("X-Agent-Api-Key", ""))
                .andExpect(status().isUnauthorized())
                .andExpect(jsonPath("$.code").value("UNAUTHORIZED"));

        ReflectionTestUtils.setField(authInterceptor, "agentApiKey", AGENT_KEY);
        ReflectionTestUtils.setField(authInterceptor, "adminApiKey", "");
        mockMvc.perform(get("/api/agent/stock/T202601")
                        .header("X-Agent-Api-Key", AGENT_KEY))
                .andExpect(status().isUnauthorized())
                .andExpect(jsonPath("$.code").value("UNAUTHORIZED"));

        verify(agentStockService, never()).getStockSnapshot("T202601");
    }

    @Test
    void dualKeysEqual_failsClosedWith401OnBothNamespaces() throws Exception {
        ReflectionTestUtils.setField(authInterceptor, "agentApiKey", "same-key");
        ReflectionTestUtils.setField(authInterceptor, "adminApiKey", "same-key");

        mockMvc.perform(get("/api/agent/stock/T202601")
                        .header("X-Agent-Api-Key", "same-key"))
                .andExpect(status().isUnauthorized());

        mockMvc.perform(get("/api/admin/repairs/ping")
                        .header("X-Admin-Api-Key", "same-key"))
                .andExpect(status().isUnauthorized());

        verify(agentStockService, never()).getStockSnapshot("T202601");
    }

    @Test
    void crossRoleAccess_returnsHttp403() throws Exception {
        mockMvc.perform(get("/api/agent/stock/T202601")
                        .header("X-Agent-Api-Key", ADMIN_KEY))
                .andExpect(status().isForbidden())
                .andExpect(jsonPath("$.code").value("FORBIDDEN"));

        mockMvc.perform(get("/api/agent/stock/T202601")
                        .header("X-Admin-Api-Key", ADMIN_KEY))
                .andExpect(status().isForbidden())
                .andExpect(jsonPath("$.code").value("FORBIDDEN"));

        mockMvc.perform(get("/api/admin/repairs/ping")
                        .header("X-Admin-Api-Key", AGENT_KEY))
                .andExpect(status().isForbidden())
                .andExpect(jsonPath("$.code").value("FORBIDDEN"));

        mockMvc.perform(get("/api/admin/repairs/ping")
                        .header("X-Agent-Api-Key", AGENT_KEY))
                .andExpect(status().isForbidden())
                .andExpect(jsonPath("$.code").value("FORBIDDEN"));

        mockMvc.perform(get("/api/admin/repairs/ping")
                        .header("X-Admin-Api-Key", ADMIN_KEY))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.status").value("ok"));

        verify(agentStockService, never()).getStockSnapshot("T202601");
    }

    @Test
    void stock_validApiKey_returnsNestedDtoDirectly() throws Exception {
        AgentStockSnapshotResponse snapshot = new AgentStockSnapshotResponse(
                "T202601",
                1L,
                1,
                new MySqlStock(100, 30, 70, 30, 70),
                new RedisStock("coupon:stock:1", "PRESENT", 65, "65", -1L, null),
                "2026-12-23T06:30:00Z"
        );
        when(agentStockService.getStockSnapshot("T202601")).thenReturn(snapshot);

        mockMvc.perform(get("/api/agent/stock/T202601")
                        .header("X-Agent-Api-Key", AGENT_KEY))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.templateNo").value("T202601"))
                .andExpect(jsonPath("$.mysql.actualRemaining").value(70))
                .andExpect(jsonPath("$.redis.status").value("PRESENT"))
                .andExpect(jsonPath("$.redis.remainingQuantity").value(65))
                .andExpect(jsonPath("$.data").doesNotExist());
    }

    @Test
    void stock_notFound_returnsHttp404WithTraceId() throws Exception {
        when(agentStockService.getStockSnapshot("MISSING"))
                .thenThrow(new AgentApiException(HttpStatus.NOT_FOUND, "TEMPLATE_NOT_FOUND", "优惠券模板不存在"));

        mockMvc.perform(get("/api/agent/stock/MISSING")
                        .header("X-Agent-Api-Key", AGENT_KEY)
                        .header(TraceIdFilter.TRACE_ID_HEADER, "diag-404"))
                .andExpect(status().isNotFound())
                .andExpect(jsonPath("$.code").value("TEMPLATE_NOT_FOUND"))
                .andExpect(jsonPath("$.traceId").value("diag-404"));
    }

    @Test
    void stock_mysqlDown_returnsHttp503() throws Exception {
        when(agentStockService.getStockSnapshot("T202601"))
                .thenThrow(new DataAccessResourceFailureException("db down"));

        mockMvc.perform(get("/api/agent/stock/T202601")
                        .header("X-Agent-Api-Key", AGENT_KEY))
                .andExpect(status().isServiceUnavailable())
                .andExpect(jsonPath("$.code").value("MYSQL_UNAVAILABLE"));
    }

    @Test
    void health_mysqlOkRedisError_returns200WithRedisError() throws Exception {
        when(jdbcTemplate.queryForObject("SELECT 1", Integer.class)).thenReturn(1);
        when(stringRedisTemplate.execute(any(RedisCallback.class)))
                .thenThrow(new RuntimeException("redis timeout"));

        mockMvc.perform(get("/api/agent/health")
                        .header("X-Agent-Api-Key", AGENT_KEY))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.status").value("ok"))
                .andExpect(jsonPath("$.mysql").value("ok"))
                .andExpect(jsonPath("$.redis").value("error"));
    }

    @Test
    void health_mysqlError_returns503() throws Exception {
        when(jdbcTemplate.queryForObject("SELECT 1", Integer.class))
                .thenThrow(new RuntimeException("mysql down"));
        RedisConnection conn = mock(RedisConnection.class);
        when(conn.ping()).thenReturn("PONG");
        when(stringRedisTemplate.execute(any(RedisCallback.class)))
                .thenAnswer(inv -> ((RedisCallback<?>) inv.getArgument(0)).doInRedis(conn));

        mockMvc.perform(get("/api/agent/health")
                        .header("X-Agent-Api-Key", AGENT_KEY))
                .andExpect(status().isServiceUnavailable())
                .andExpect(jsonPath("$.status").value("error"))
                .andExpect(jsonPath("$.mysql").value("error"))
                .andExpect(jsonPath("$.redis").value("ok"));
    }

    @Test
    void auditAndVerifyRoutes_delegateWithQueryParams() throws Exception {
        AgentIssuanceAuditResponse issuance = new AgentIssuanceAuditResponse();
        issuance.setTemplateNo("T202601");
        issuance.setStatus("CONSISTENT");
        when(agentAuditService.auditIssuance("T202601", 2, 10)).thenReturn(issuance);

        AgentOrderAuditResponse orders = new AgentOrderAuditResponse();
        orders.setTemplateNo("T202601");
        orders.setStatus("CONSISTENT");
        when(agentAuditService.auditOrders("T202601", 5)).thenReturn(orders);

        AgentInvariantVerifyResponse verifyResp = new AgentInvariantVerifyResponse();
        verifyResp.setTemplateNo("T202601");
        verifyResp.setOverallStatus("PASS");
        verifyResp.setViolatedInvariants(List.of());
        when(agentInvariantService.verify("T202601", 3, 0)).thenReturn(verifyResp);

        mockMvc.perform(get("/api/agent/audit/issuance/T202601?page=2&pageSize=10")
                        .header("X-Agent-Api-Key", AGENT_KEY))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.status").value("CONSISTENT"));

        mockMvc.perform(get("/api/agent/audit/orders/T202601?sampleLimit=5")
                        .header("X-Agent-Api-Key", AGENT_KEY))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.status").value("CONSISTENT"));

        mockMvc.perform(get("/api/agent/invariants/verify/T202601?samples=3&intervalMs=0")
                        .header("X-Agent-Api-Key", AGENT_KEY))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.overallStatus").value("PASS"));
    }
}
