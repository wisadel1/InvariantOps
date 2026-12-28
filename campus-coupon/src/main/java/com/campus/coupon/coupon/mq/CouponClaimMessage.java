package com.campus.coupon.coupon.mq;

import lombok.AllArgsConstructor;
import lombok.Data;
import lombok.NoArgsConstructor;

import java.time.LocalDateTime;

/**
 * 异步领券队列消息体。
 */
@Data
@NoArgsConstructor
@AllArgsConstructor
public class CouponClaimMessage {
    private String couponNo;
    private Long templateId;
    private String templateNo;
    private Long userId;
    private LocalDateTime expireTime;
    private LocalDateTime createdAt;
    private String traceId;

    public CouponClaimMessage(
            String couponNo,
            Long templateId,
            String templateNo,
            Long userId,
            LocalDateTime expireTime,
            LocalDateTime createdAt
    ) {
        this(couponNo, templateId, templateNo, userId, expireTime, createdAt, null);
    }
}
