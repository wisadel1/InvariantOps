package com.campus.coupon.template.dto;

import lombok.Data;

@Data
public class StockResponse {
    private String templateNo;
    private int totalQuantity;
    private int issuedQuantity;
    private int dbRemaining;
    private int redisRemaining;
}
