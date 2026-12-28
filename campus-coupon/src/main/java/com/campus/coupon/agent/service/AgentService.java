package com.campus.coupon.agent.service;

import com.campus.coupon.template.dto.StockResponse;

public interface AgentService {
    StockResponse getStock(String templateNo);
}
