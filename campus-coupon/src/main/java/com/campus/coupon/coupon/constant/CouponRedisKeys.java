package com.campus.coupon.coupon.constant;

public class CouponRedisKeys {
    private CouponRedisKeys(){}

    public static String stockKey(Long templateId){
        return "coupon:stock:" + templateId;
    }

    public static String claimedUsersKey(Long templateId){
        return "coupon:claimed:users:" + templateId;
    }

    public static String claimStatusKey(String couponNo){
        return "coupon:claim:status:" + couponNo;
    }

    public static String epoch(Long id) { return "coupon:stock:epoch:" + id; }

    public static String ticket(String no) { return "coupon:compensation:" + no; }
}
