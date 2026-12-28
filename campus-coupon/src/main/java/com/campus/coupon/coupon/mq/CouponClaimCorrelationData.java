package com.campus.coupon.coupon.mq;

import lombok.Getter;
import org.springframework.amqp.rabbit.connection.CorrelationData;

/**
 * 携带领券上下文的 Publisher Confirm 关联对象，用于在 Broker 拒收时精确回滚 Redis 预扣与用户标记。
 */
@Getter
public class CouponClaimCorrelationData extends CorrelationData {
    private final String couponNo;
    private final Long templateId;
    private final Long userId;

    public CouponClaimCorrelationData(String couponNo, Long templateId, Long userId) {
        super(couponNo);
        this.couponNo = couponNo;
        this.templateId = templateId;
        this.userId = userId;
    }
}
