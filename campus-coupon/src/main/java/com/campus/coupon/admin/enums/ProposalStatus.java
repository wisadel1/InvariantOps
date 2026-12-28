package com.campus.coupon.admin.enums;

/**
 * Repair proposal lifecycle states (ADR-011: intentionally excludes REVERIFYING).
 */
public enum ProposalStatus {
    PENDING_REVIEW,
    REJECTED,
    EXPIRED,
    APPROVED_AWAITING_EXECUTION,
    ABORTED,
    EXECUTION_REPORTED_FAILED,
    EXECUTION_REPORTED_SUCCESS,
    VERIFIED_RECOVERED,
    VERIFIED_STILL_FAILING,
    VERIFIED_INCONCLUSIVE
}
