package com.campus.coupon.admin.dto;

import com.campus.coupon.admin.enums.ApprovalDecision;
import jakarta.validation.constraints.NotBlank;
import jakarta.validation.constraints.NotNull;
import jakarta.validation.constraints.Size;
import lombok.Data;
import lombok.EqualsAndHashCode;

@Data
@EqualsAndHashCode(callSuper = false)
public class ProposalDecisionRequest extends StrictRequestBase {
    @NotBlank
    @Size(max = 128)
    private String idempotencyKey;

    @NotNull
    private ApprovalDecision decision;

    @NotBlank
    @Size(max = 128)
    private String expectedProposalHash;

    @NotBlank
    @Size(max = 64)
    private String approver;

    @Size(max = 512)
    private String comment;
}
