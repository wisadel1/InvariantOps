package com.campus.coupon.coupon.dto;

import lombok.AllArgsConstructor;
import lombok.Data;
import lombok.NoArgsConstructor;

/**
 * 领券处理结果查询响应。
 */
@Data
@NoArgsConstructor
@AllArgsConstructor
public class ClaimStatusResponse {
    private String couponNo;
    private String status;
}
