package com.campus.coupon.agent.dto.response;

import lombok.AllArgsConstructor;
import lombok.Data;
import lombok.NoArgsConstructor;

import java.time.Instant;
import java.time.temporal.ChronoUnit;
import java.util.Collections;
import java.util.Map;

/**
 * Standard HTTP error response body for /api/agent/** and /api/admin/repairs/**.
 */
@Data
@NoArgsConstructor
@AllArgsConstructor
public class AgentApiErrorResponse {
    private String code;
    private String message;
    private String traceId;
    private Map<String, Object> details;
    private String timestamp;

    public static AgentApiErrorResponse of(
            String code,
            String message,
            String traceId,
            Map<String, Object> details
    ) {
        return new AgentApiErrorResponse(
                code,
                message,
                traceId,
                details == null ? Collections.emptyMap() : details,
                Instant.now().truncatedTo(ChronoUnit.SECONDS).toString()
        );
    }
}
