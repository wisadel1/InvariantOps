package com.campus.coupon.admin.entity;

import com.baomidou.mybatisplus.annotation.IdType;
import com.baomidou.mybatisplus.annotation.TableId;
import com.baomidou.mybatisplus.annotation.TableName;
import lombok.Data;

import java.time.LocalDateTime;

@Data
@TableName("repair_execution_record")
public class RepairExecutionRecord {
    @TableId(type = IdType.AUTO)
    private Long id;
    private String executionId;
    private String proposalId;
    private String diagnosisId;
    private String idempotencyKey;
    private String requestDigest;
    private String expectedProposalHash;
    private String executor;
    private String executionChannel;
    private String externalTicketId;
    private String reportedStatus;
    private String executedActionSummary;
    private String beforeSnapshotNote;
    private String afterSnapshotNote;
    private String note;
    private LocalDateTime executedAt;
    private LocalDateTime reportedAt;
}
