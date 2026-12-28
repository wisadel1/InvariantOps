package com.campus.coupon.agent.dto.request;

import com.campus.coupon.admin.dto.StrictRequestBase;
import com.campus.coupon.admin.enums.ActionType;
import com.campus.coupon.admin.enums.RiskLevel;
import jakarta.validation.constraints.NotBlank;
import jakarta.validation.constraints.NotNull;
import jakarta.validation.constraints.Size;
import lombok.Data;
import lombok.EqualsAndHashCode;

import java.util.List;

@Data
@EqualsAndHashCode(callSuper = false)
public class CreateProposalRequest extends StrictRequestBase {
    @NotBlank
    @Size(max = 128)
    private String idempotencyKey;

    @NotBlank
    @Size(max = 64)
    private String diagnosisId;

    @NotBlank
    @Size(max = 64)
    private String traceId;

    @NotBlank
    @Size(max = 64)
    private String templateNo;

    @NotBlank
    @Size(max = 64)
    private String invariantId;

    @NotNull
    private ActionType actionType;

    private Integer observedRedisRemaining;
    private Integer observedDbCounterRemaining;
    private Integer observedActualRemaining;
    private Integer recommendedTargetValue;

    @NotNull
    private List<String> rootCauseCodes;

    @NotNull
    private List<String> evidenceIds;

    @NotNull
    private RiskLevel riskLevel;

    @NotBlank
    @Size(max = 512)
    private String riskSummary;

    @NotNull
    private List<String> prohibitedActions;

    @NotNull
    private List<String> precheckChecklist;

    @NotBlank
    private String expiresAt;
}
