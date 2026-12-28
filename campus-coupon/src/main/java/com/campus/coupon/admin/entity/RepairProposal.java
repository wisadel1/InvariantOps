package com.campus.coupon.admin.entity;

import com.baomidou.mybatisplus.annotation.IdType;
import com.baomidou.mybatisplus.annotation.TableId;
import com.baomidou.mybatisplus.annotation.TableName;
import lombok.Data;

import java.time.LocalDateTime;

@Data
@TableName("repair_proposal")
public class RepairProposal {
    @TableId(type = IdType.AUTO)
    private Long id;
    private String proposalId;
    private String idempotencyKey;
    private String requestDigest;
    private String diagnosisId;
    private String traceId;
    private String templateNo;
    private String invariantId;
    private String actionType;
    private String status;
    private Integer proposalVersion;
    private String proposalHash;
    private Integer observedRedisRemaining;
    private Integer observedDbCounterRemaining;
    private Integer observedActualRemaining;
    private Integer recommendedTargetValue;
    private String rootCauseCodesJson;
    private String evidenceIdsJson;
    private String riskLevel;
    private String riskSummary;
    private String prohibitedActionsJson;
    private String precheckChecklistJson;
    private LocalDateTime expiresAt;
    private LocalDateTime createdAt;
    private LocalDateTime updatedAt;
}
