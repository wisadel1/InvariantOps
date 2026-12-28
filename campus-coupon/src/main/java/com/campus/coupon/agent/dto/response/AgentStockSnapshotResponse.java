package com.campus.coupon.agent.dto.response;

import lombok.AllArgsConstructor;
import lombok.Data;
import lombok.NoArgsConstructor;

@Data
@NoArgsConstructor
@AllArgsConstructor
public class AgentStockSnapshotResponse {
    private String templateNo;
    private Long templateId;
    private Integer templateStatus;
    private MySqlStock mysql;
    private RedisStock redis;
    private String collectedAt;

    @Data
    @NoArgsConstructor
    @AllArgsConstructor
    public static class MySqlStock {
        private Integer totalQuantity;
        private Integer issuedQuantity;
        private Integer dbCounterRemaining;
        private Integer actualIssuedCount;
        private Integer actualRemaining;
    }

    @Data
    @NoArgsConstructor
    @AllArgsConstructor
    public static class RedisStock {
        private String key;
        private String status;
        private Integer remainingQuantity;
        private String rawValue;
        private Long ttl;
        private String errorMessage;
    }
}
