package com.campus.coupon.admin.dto;

import com.campus.coupon.agent.security.AgentApiException;
import com.fasterxml.jackson.annotation.JsonAnySetter;
import org.springframework.http.HttpStatus;

/**
 * Rejects any unknown/forbidden field (e.g., sql, redisCommand, script) with HTTP 422.
 */
public abstract class StrictRequestBase {
    @JsonAnySetter
    public void rejectUnknownField(String name, Object value) {
        throw new AgentApiException(
                HttpStatus.UNPROCESSABLE_ENTITY,
                "PROPOSAL_FORBIDDEN_FIELD",
                "请求包含未知或禁止字段: " + name
        );
    }
}
