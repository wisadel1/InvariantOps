package com.campus.coupon.admin.controller;

import com.campus.coupon.admin.dto.ProposalDecisionRequest;
import com.campus.coupon.admin.dto.ProposalDetailResponse;
import com.campus.coupon.admin.dto.ProposalExecutionRequest;
import com.campus.coupon.admin.dto.ProposalPageResponse;
import com.campus.coupon.admin.service.AdminRepairService;
import jakarta.validation.Valid;
import lombok.RequiredArgsConstructor;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RequestParam;
import org.springframework.web.bind.annotation.RestController;

/**
 * Human-facing repair approval and execution reporting APIs (X-Admin-Api-Key only).
 * Protected by ApiKeyAuthInterceptor and AgentApiExceptionHandler.
 */
@RestController
@RequestMapping("/api/admin/repairs")
@RequiredArgsConstructor
public class AdminRepairController {

    private final AdminRepairService adminRepairService;

    @GetMapping("/proposals")
    public ProposalPageResponse listProposals(
            @RequestParam(required = false) String status,
            @RequestParam(required = false) String templateNo,
            @RequestParam(defaultValue = "1") int page,
            @RequestParam(defaultValue = "20") int pageSize
    ) {
        return adminRepairService.listProposals(status, templateNo, page, pageSize);
    }

    @PostMapping("/proposals/{proposalId}/decision")
    public ProposalDetailResponse decideProposal(
            @PathVariable String proposalId,
            @Valid @RequestBody ProposalDecisionRequest request
    ) {
        return adminRepairService.decideProposal(proposalId, request);
    }

    @PostMapping("/proposals/{proposalId}/execution")
    public ProposalDetailResponse recordExecution(
            @PathVariable String proposalId,
            @Valid @RequestBody ProposalExecutionRequest request
    ) {
        return adminRepairService.recordExecution(proposalId, request);
    }
}
