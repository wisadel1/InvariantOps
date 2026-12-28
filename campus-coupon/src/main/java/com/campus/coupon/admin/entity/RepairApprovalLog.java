package com.campus.coupon.admin.entity;

import com.baomidou.mybatisplus.annotation.IdType;
import com.baomidou.mybatisplus.annotation.TableId;
import com.baomidou.mybatisplus.annotation.TableName;
import lombok.Data;

import java.time.LocalDateTime;

@Data
@TableName("repair_approval_log")
public class RepairApprovalLog {
    @TableId(type = IdType.AUTO)
    private Long id;
    private String approvalId;
    private String proposalId;
    private String idempotencyKey;
    private String requestDigest;
    private String decision;
    private String expectedProposalHash;
    private String approver;
    private String comment;
    private LocalDateTime decidedAt;
}
