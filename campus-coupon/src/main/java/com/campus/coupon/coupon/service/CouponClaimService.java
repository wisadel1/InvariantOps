package com.campus.coupon.coupon.service;

import com.campus.coupon.coupon.dto.ClaimRequest;
import com.campus.coupon.coupon.dto.ClaimStatusResponse;

public interface CouponClaimService {
    String claim(ClaimRequest request);

    ClaimStatusResponse getClaimStatus(String couponNo);

    boolean isAsyncClaimEnabled();
}
