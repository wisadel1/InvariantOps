package com.campus.coupon.agent.dto.response;

import lombok.AllArgsConstructor;
import lombok.Data;
import lombok.NoArgsConstructor;

@Data
@NoArgsConstructor
@AllArgsConstructor
public class AgentHealthResponse {
    private String status;
    private String mysql;
    private String redis;
    private String timestamp;
}
