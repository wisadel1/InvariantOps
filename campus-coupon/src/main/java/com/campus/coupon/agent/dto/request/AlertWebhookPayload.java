package com.campus.coupon.agent.dto.request;

import com.fasterxml.jackson.annotation.JsonProperty;
import lombok.AllArgsConstructor;
import lombok.Builder;
import lombok.Data;
import lombok.NoArgsConstructor;

import java.time.OffsetDateTime;
import java.util.Map;

/**
 * 推送给 InvariantOps /alerts/webhook 的异常告警负载，字段名与 Python Pydantic Schema 严格对齐。
 */
@Data
@Builder
@NoArgsConstructor
@AllArgsConstructor
public class AlertWebhookPayload {
    private String source;

    @JsonProperty("anomaly_type")
    private String anomalyType;

    @JsonProperty("template_no")
    private String templateNo;

    private String severity;

    private String message;

    private Map<String, Object> metadata;

    @JsonProperty("occurred_at")
    private OffsetDateTime occurredAt;
}
