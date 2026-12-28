package com.campus.coupon.agent.security;

import com.campus.coupon.agent.dto.response.AgentApiErrorResponse;
import com.campus.coupon.common.TraceIdFilter;
import com.fasterxml.jackson.databind.ObjectMapper;
import jakarta.servlet.http.HttpServletRequest;
import jakarta.servlet.http.HttpServletResponse;
import lombok.extern.slf4j.Slf4j;
import org.slf4j.MDC;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.http.HttpStatus;
import org.springframework.http.MediaType;
import org.springframework.stereotype.Component;
import org.springframework.web.servlet.HandlerInterceptor;

import java.io.IOException;
import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.util.Map;

/**
 * Dual API key interceptor enforcing strict isolation between Agent and Admin control plane APIs.
 *
 * Rules (ADR-005 / ADR-006):
 * - Fail-closed (401) if either configured key is blank or agentKey == adminKey.
 * - Missing or wrong key -> 401 Unauthorized.
 * - Valid key from the wrong role -> 403 Forbidden.
 */
@Slf4j
@Component
public class ApiKeyAuthInterceptor implements HandlerInterceptor {
    public static final String AGENT_KEY_HEADER = "X-Agent-Api-Key";
    public static final String ADMIN_KEY_HEADER = "X-Admin-Api-Key";
    public static final String AGENT_PATH_PREFIX = "/api/agent/";
    public static final String ADMIN_PATH_PREFIX = "/api/admin/repairs/";

    private final ObjectMapper objectMapper;

    @Value("${app.agent.api-key:}")
    private String agentApiKey;

    @Value("${app.admin.api-key:}")
    private String adminApiKey;

    public ApiKeyAuthInterceptor(ObjectMapper objectMapper) {
        this.objectMapper = objectMapper;
    }

    @Override
    public boolean preHandle(
            HttpServletRequest request,
            HttpServletResponse response,
            Object handler
    ) throws IOException {
        String uri = request.getRequestURI();
        boolean isAgentPath = uri.equals("/api/agent") || uri.startsWith(AGENT_PATH_PREFIX);
        boolean isAdminPath = uri.equals("/api/admin/repairs") || uri.startsWith(ADMIN_PATH_PREFIX);
        if (!isAgentPath && !isAdminPath) {
            return true;
        }

        if (isBlank(agentApiKey) || isBlank(adminApiKey)) {
            log.error("API key configuration invalid (blank agent or admin key); failing closed for {}", uri);
            writeError(response, HttpStatus.UNAUTHORIZED, "UNAUTHORIZED", "API Key 配置缺失，拒绝访问");
            return false;
        }
        if (constantTimeEquals(agentApiKey, adminApiKey)) {
            log.error("API key configuration invalid (agent key equals admin key); failing closed for {}", uri);
            writeError(response, HttpStatus.UNAUTHORIZED, "UNAUTHORIZED", "API Key 配置冲突，拒绝访问");
            return false;
        }

        if (isAgentPath) {
            return authorizeRole(
                    request,
                    response,
                    AGENT_KEY_HEADER,
                    ADMIN_KEY_HEADER,
                    agentApiKey,
                    adminApiKey,
                    "Agent"
            );
        }
        return authorizeRole(
                request,
                response,
                ADMIN_KEY_HEADER,
                AGENT_KEY_HEADER,
                adminApiKey,
                agentApiKey,
                "Admin"
        );
    }

    private boolean authorizeRole(
            HttpServletRequest request,
            HttpServletResponse response,
            String expectedHeader,
            String otherRoleHeader,
            String expectedKey,
            String otherRoleKey,
            String roleName
    ) throws IOException {
        String provided = request.getHeader(expectedHeader);
        String otherProvided = request.getHeader(otherRoleHeader);

        if (!isBlank(provided) && constantTimeEquals(provided, expectedKey)) {
            return true;
        }
        if ((!isBlank(provided) && constantTimeEquals(provided, otherRoleKey))
                || (isBlank(provided) && !isBlank(otherProvided) && constantTimeEquals(otherProvided, otherRoleKey))) {
            writeError(
                    response,
                    HttpStatus.FORBIDDEN,
                    "FORBIDDEN",
                    String.format("禁止使用其他角色密钥访问 %s 接口", roleName)
            );
            return false;
        }
        writeError(response, HttpStatus.UNAUTHORIZED, "UNAUTHORIZED", "未授权访问");
        return false;
    }

    private void writeError(
            HttpServletResponse response,
            HttpStatus status,
            String code,
            String message
    ) throws IOException {
        String traceId = AgentApiExceptionHandler.currentTraceId();
        response.setStatus(status.value());
        response.setContentType(MediaType.APPLICATION_JSON_VALUE);
        response.setCharacterEncoding(StandardCharsets.UTF_8.name());
        if (MDC.get(TraceIdFilter.MDC_TRACE_ID_KEY) != null) {
            response.setHeader(TraceIdFilter.TRACE_ID_HEADER, traceId);
        }
        AgentApiErrorResponse body = AgentApiErrorResponse.of(code, message, traceId, Map.of());
        response.getWriter().write(objectMapper.writeValueAsString(body));
    }

    private boolean isBlank(String value) {
        return value == null || value.isBlank();
    }

    private boolean constantTimeEquals(String a, String b) {
        return MessageDigest.isEqual(
                a.getBytes(StandardCharsets.UTF_8),
                b.getBytes(StandardCharsets.UTF_8)
        );
    }
}
