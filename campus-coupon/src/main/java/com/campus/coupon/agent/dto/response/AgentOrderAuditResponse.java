package com.campus.coupon.agent.dto.response;

import lombok.AllArgsConstructor;
import lombok.Data;
import lombok.NoArgsConstructor;

import java.util.List;

@Data
@NoArgsConstructor
@AllArgsConstructor
public class AgentOrderAuditResponse {
    private String templateNo;
    private String status;
    private AnomalyBucket<ZombieLockedCouponItem> zombieLockedCoupons;
    private AnomalyBucket<UnlockedActiveOrderCouponItem> unlockedActiveOrderCoupons;
    private AnomalyBucket<PaidNotRedeemedCouponItem> paidNotRedeemedCoupons;
    private AnomalyBucket<RedeemedWithoutPaidOrderItem> redeemedWithoutPaidOrder;
    private AnomalyBucket<DuplicateBoundCouponItem> duplicateBoundCoupons;
    private AnomalyBucket<UserMismatchItem> userMismatchItems;
    private AnomalyBucket<ExpiredCreatedOrderItem> expiredCreatedOrders;
    private String auditedAt;

    @Data
    @NoArgsConstructor
    @AllArgsConstructor
    public static class AnomalyBucket<T> {
        private Integer count;
        private Boolean hasMore;
        private List<T> items;
    }

    @Data
    @NoArgsConstructor
    @AllArgsConstructor
    public static class ZombieLockedCouponItem {
        private String couponNo;
        private String orderNo;
        private String orderStatus;
    }

    @Data
    @NoArgsConstructor
    @AllArgsConstructor
    public static class UnlockedActiveOrderCouponItem {
        private String orderNo;
        private String couponNo;
        private String orderStatus;
        private Integer couponStatus;
        private String couponOrderNo;
    }

    @Data
    @NoArgsConstructor
    @AllArgsConstructor
    public static class PaidNotRedeemedCouponItem {
        private String orderNo;
        private String couponNo;
        private Integer couponStatus;
        private String paidAt;
    }

    @Data
    @NoArgsConstructor
    @AllArgsConstructor
    public static class RedeemedWithoutPaidOrderItem {
        private String couponNo;
        private String orderNo;
        private String orderStatus;
    }

    @Data
    @NoArgsConstructor
    @AllArgsConstructor
    public static class DuplicateBoundCouponItem {
        private String couponNo;
        private Integer orderCount;
        private List<String> sampleOrderNos;
    }

    @Data
    @NoArgsConstructor
    @AllArgsConstructor
    public static class UserMismatchItem {
        private String orderNo;
        private String couponNo;
        private Long orderUserId;
        private Long couponUserId;
    }

    @Data
    @NoArgsConstructor
    @AllArgsConstructor
    public static class ExpiredCreatedOrderItem {
        private String orderNo;
        private String couponNo;
        private String expireTime;
    }
}
