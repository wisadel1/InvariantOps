package com.campus.coupon.admin.dto;

import com.campus.coupon.admin.enums.ExecutionChannel;
import com.campus.coupon.admin.enums.ExecutionReportedStatus;
import jakarta.validation.constraints.NotBlank;
import jakarta.validation.constraints.NotNull;
import jakarta.validation.constraints.Size;
import lombok.Data;
import lombok.EqualsAndHashCode;

@Data
@EqualsAndHashCode(callSuper = false)
public class ProposalExecutionRequest extends StrictRequestBase {
    @NotBlank
    @Size(max = 128)
    private String idempotencyKey;

    @NotBlank
    @Size(max = 128)
    private String expectedProposalHash;

    @NotBlank
    @Size(max = 64)
    private String executor;

    @NotNull
    private ExecutionChannel executionChannel;

    @Size(max = 64)
    private String externalTicketId;

    @NotNull
    private ExecutionReportedStatus reportedStatus;

    @NotBlank
    @Size(max = 512)
    private String executedActionSummary;

    @Size(max = 512)
    private String beforeSnapshotNote;

    @Size(max = 512)
    private String afterSnapshotNote;

    @Size(max = 512)
    private String note;

    @NotBlank
    private String executedAt;
}
