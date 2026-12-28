package com.campus.coupon.agent.security;

import lombok.Getter;
import org.springframework.http.HttpStatus;

import java.util.Collections;
import java.util.Map;

/**
 * Standard HTTP exception for /api/agent/** and /api/admin/repairs/** endpoints.
 */
@Getter
public class AgentApiException extends RuntimeException {
    private final HttpStatus httpStatus;
    private final String code;
    private final Map<String, Object> details;

    public AgentApiException(HttpStatus httpStatus, String code, String message) {
        this(httpStatus, code, message, Collections.emptyMap());
    }

    public AgentApiException(
            HttpStatus httpStatus,
            String code,
            String message,
            Map<String, Object> details
    ) {
        super(message);
        this.httpStatus = httpStatus;
        this.code = code;
        this.details = details == null ? Collections.emptyMap() : details;
    }
}
