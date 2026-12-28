package com.campus.coupon.admin.entity;

import com.baomidou.mybatisplus.annotation.IdType;
import com.baomidou.mybatisplus.annotation.TableId;
import com.baomidou.mybatisplus.annotation.TableName;
import lombok.Data;

import java.time.LocalDateTime;

@Data
@TableName("reverification_record")
public class ReverificationRecord {
    @TableId(type = IdType.AUTO)
    private Long id;
    private String reverificationId;
    private String proposalId;
    private String idempotencyKey;
    private String requestDigest;
    private String verificationId;
    private String originalDiagnosisId;
    private String originalTraceId;
    private String reverifyTraceId;
    private String verdict;
    private String beforeSnapshotJson;
    private String afterSnapshotJson;
    private String evidenceIdsJson;
    private String summary;
    private LocalDateTime verifiedAt;
    private LocalDateTime createdAt;
}
