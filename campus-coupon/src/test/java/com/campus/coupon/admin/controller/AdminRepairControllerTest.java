package com.campus.coupon.admin.controller;

import com.campus.coupon.admin.dto.ProposalPageResponse;
import com.campus.coupon.admin.service.AdminRepairService;
import com.campus.coupon.agent.security.AgentApiExceptionHandler;
import com.campus.coupon.agent.security.ApiKeyAuthInterceptor;
import com.campus.coupon.common.GlobalExceptionHandler;
import com.campus.coupon.common.TraceIdFilter;
import com.fasterxml.jackson.databind.ObjectMapper;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.extension.ExtendWith;
import org.mockito.InjectMocks;
import org.mockito.Mock;
import org.mockito.junit.jupiter.MockitoExtension;
import org.springframework.http.MediaType;
import org.springframework.test.util.ReflectionTestUtils;
import org.springframework.test.web.servlet.MockMvc;
import org.springframework.test.web.servlet.setup.MockMvcBuilders;

import java.util.List;

import static org.mockito.Mockito.never;
import static org.mockito.Mockito.verify;
import static org.mockito.Mockito.when;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.get;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.post;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.jsonPath;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.status;

@ExtendWith(MockitoExtension.class)
class AdminRepairControllerTest {

    private static final String AGENT_KEY = "secret-agent-key";
    private static final String ADMIN_KEY = "secret-admin-key";

    @Mock
    private AdminRepairService adminRepairService;

    @InjectMocks
    private AdminRepairController controller;

    private MockMvc mockMvc;

    @BeforeEach
    void setUp() {
        ApiKeyAuthInterceptor interceptor = new ApiKeyAuthInterceptor(new ObjectMapper());
        ReflectionTestUtils.setField(interceptor, "agentApiKey", AGENT_KEY);
        ReflectionTestUtils.setField(interceptor, "adminApiKey", ADMIN_KEY);

        mockMvc = MockMvcBuilders.standaloneSetup(controller)
                .addFilters(new TraceIdFilter())
                .addInterceptors(interceptor)
                .setControllerAdvice(new AgentApiExceptionHandler(), new GlobalExceptionHandler())
                .build();
    }

    @Test
    void agentKeyCallingAdmin_returns403() throws Exception {
        mockMvc.perform(get("/api/admin/repairs/proposals")
                        .header("X-Admin-Api-Key", AGENT_KEY))
                .andExpect(status().isForbidden())
                .andExpect(jsonPath("$.code").value("FORBIDDEN"));

        verify(adminRepairService, never()).listProposals(null, null, 1, 20);
    }

    @Test
    void validAdminKey_listsProposals() throws Exception {
        when(adminRepairService.listProposals("EXPIRED", "T1", 1, 20))
                .thenReturn(new ProposalPageResponse(1, 20, 0, false, List.of()));

        mockMvc.perform(get("/api/admin/repairs/proposals?status=EXPIRED&templateNo=T1")
                        .header("X-Admin-Api-Key", ADMIN_KEY))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.total").value(0));
    }

    @Test
    void forbiddenFieldInDecision_returns422() throws Exception {
        String badJson = """
                {
                  "idempotencyKey": "d-1",
                  "decision": "APPROVE",
                  "expectedProposalHash": "sha256:abc",
                  "approver": "alice",
                  "redisCommand": "SET coupon:stock:1 80"
                }
                """;

        mockMvc.perform(post("/api/admin/repairs/proposals/prop_1/decision")
                        .header("X-Admin-Api-Key", ADMIN_KEY)
                        .contentType(MediaType.APPLICATION_JSON)
                        .content(badJson))
                .andExpect(status().isUnprocessableEntity())
                .andExpect(jsonPath("$.code").value("PROPOSAL_FORBIDDEN_FIELD"));
    }
}
