package com.campus.coupon.agent.dto.request;

import com.campus.coupon.admin.dto.StrictRequestBase;
import com.campus.coupon.admin.enums.ReverificationVerdict;
import jakarta.validation.constraints.NotBlank;
import jakarta.validation.constraints.NotNull;
import jakarta.validation.constraints.Size;
import lombok.Data;
import lombok.EqualsAndHashCode;

import java.util.List;
import java.util.Map;

@Data
@EqualsAndHashCode(callSuper = false)
public class SubmitReverificationRequest extends StrictRequestBase {
    @NotBlank
    @Size(max = 128)
    private String idempotencyKey;

    @NotBlank
    @Size(max = 64)
    private String verificationId;

    @NotBlank
    @Size(max = 64)
    private String reverifyTraceId;

    @NotNull
    private ReverificationVerdict verdict;

    @NotNull
    private Map<String, Object> beforeSnapshot;

    @NotNull
    private Map<String, Object> afterSnapshot;

    @NotNull
    private List<String> evidenceIds;

    @NotBlank
    @Size(max = 512)
    private String summary;

    @NotBlank
    private String verifiedAt;
}
