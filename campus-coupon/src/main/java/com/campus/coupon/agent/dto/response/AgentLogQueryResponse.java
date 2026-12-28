package com.campus.coupon.agent.dto.response;

import lombok.AllArgsConstructor;
import lombok.Data;
import lombok.NoArgsConstructor;

import java.util.List;

@Data
@NoArgsConstructor
@AllArgsConstructor
public class AgentLogQueryResponse {
    private String traceId;
    private String from;
    private String to;
    private Integer total;
    private Boolean hasMore;
    private Boolean truncated;
    private List<LogEntry> logs;

    @Data
    @NoArgsConstructor
    @AllArgsConstructor
    public static class LogEntry {
        private String timestamp;
        private String level;
        private String logger;
        private String traceId;
        private String message;
    }
}
