package com.campus.coupon.coupon.controller;

import com.campus.coupon.common.BusinessException;
import com.campus.coupon.common.ErrorCode;
import com.campus.coupon.common.GlobalExceptionHandler;
import com.campus.coupon.coupon.constant.ClaimStatus;
import com.campus.coupon.coupon.dto.ClaimStatusResponse;
import com.campus.coupon.coupon.service.CouponClaimService;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.extension.ExtendWith;
import org.mockito.InjectMocks;
import org.mockito.Mock;
import org.mockito.junit.jupiter.MockitoExtension;
import org.springframework.http.MediaType;
import org.springframework.test.web.servlet.MockMvc;
import org.springframework.test.web.servlet.setup.MockMvcBuilders;

import static org.mockito.ArgumentMatchers.any;
import static org.mockito.Mockito.when;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.get;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.post;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.jsonPath;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.status;

@ExtendWith(MockitoExtension.class)
class CouponClaimControllerTest {

    @Mock
    private CouponClaimService couponClaimService;

    @InjectMocks
    private CouponClaimController couponClaimController;

    private MockMvc mockMvc;

    @BeforeEach
    void setUp() {
        mockMvc = MockMvcBuilders.standaloneSetup(couponClaimController)
                .setControllerAdvice(new GlobalExceptionHandler())
                .build();
    }

    @Test
    void claim_asyncEnabled_returnsCouponNoWithProcessingStatus() throws Exception {
        when(couponClaimService.claim(any())).thenReturn("C202612170001");
        when(couponClaimService.isAsyncClaimEnabled()).thenReturn(true);

        mockMvc.perform(post("/api/coupon/claim")
                        .contentType(MediaType.APPLICATION_JSON)
                        .content("{\"templateNo\":\"T202601\",\"userId\":1001}"))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.code").value(0))
                .andExpect(jsonPath("$.data.couponNo").value("C202612170001"))
                .andExpect(jsonPath("$.data.status").value(ClaimStatus.PROCESSING));
    }

    @Test
    void claimStatus_returnsCurrentStatus() throws Exception {
        when(couponClaimService.getClaimStatus("C202612170001"))
                .thenReturn(new ClaimStatusResponse("C202612170001", ClaimStatus.SUCCESS));

        mockMvc.perform(get("/api/coupon/claim/status/C202612170001"))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.code").value(0))
                .andExpect(jsonPath("$.data.couponNo").value("C202612170001"))
                .andExpect(jsonPath("$.data.status").value(ClaimStatus.SUCCESS));
    }

    @Test
    void claimStatus_missingCoupon_returnsBusinessError() throws Exception {
        when(couponClaimService.getClaimStatus("C404"))
                .thenThrow(new BusinessException(ErrorCode.USER_COUPON_NOT_FOUND));

        mockMvc.perform(get("/api/coupon/claim/status/C404"))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.code").value(ErrorCode.USER_COUPON_NOT_FOUND.getCode()));
    }
}
