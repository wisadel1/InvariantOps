package com.campus.coupon.template.dto;

import lombok.Data;

import java.time.LocalDateTime;

/**
 * 领券入口校验使用的轻量级模板元数据缓存对象，避免把 issuedQuantity 混入高频并发路径。
 */
@Data
public class TemplateClaimMeta {
    private Long id;
    private String templateNo;
    private Integer status;
    private LocalDateTime validStart;
    private LocalDateTime validEnd;
}
