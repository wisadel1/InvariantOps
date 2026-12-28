from typing import Any, Generic, Literal, TypeVar

from pydantic import BaseModel, ConfigDict, Field
from pydantic.alias_generators import to_camel


T = TypeVar("T")

RedisStockStatus = Literal["PRESENT", "MISSING", "INVALID", "NEGATIVE", "ERROR"]
CheckStatus = Literal["PASS", "FAIL", "INCONCLUSIVE"]
StabilityStatus = Literal[
    "CONSISTENT",
    "CONVERGED",
    "PERSISTENT_MISMATCH",
    "PERSISTENT_REDIS_KEY_MISSING",
    "PERSISTENT_REDIS_INVALID",
    "PERSISTENT_REDIS_NEGATIVE",
    "PERSISTENT_REDIS_ERROR",
    "INSUFFICIENT_SAMPLES",
    "INCONCLUSIVE",
]
InvariantId = Literal[
    "STOCK_CONSISTENCY",
    "ISSUANCE_CONSISTENCY",
    "ORDER_COUPON_BINDING",
]
ActionType = Literal[
    "ALIGN_REDIS_STOCK",
    "FIX_DB_ISSUED_COUNTER",
    "INVESTIGATE_ORDER_COUPON",
    "NO_ACTION",
]
RiskLevel = Literal["LOW", "MEDIUM", "HIGH", "CRITICAL"]
AuditStatus = Literal["CONSISTENT", "ANOMALY_DETECTED"]
ProposalStatus = Literal[
    "PENDING_REVIEW",
    "REJECTED",
    "EXPIRED",
    "APPROVED_AWAITING_EXECUTION",
    "ABORTED",
    "EXECUTION_REPORTED_FAILED",
    "EXECUTION_REPORTED_SUCCESS",
    "VERIFIED_RECOVERED",
    "VERIFIED_STILL_FAILING",
    "VERIFIED_INCONCLUSIVE",
]
ReverificationVerdict = Literal[
    "VERIFIED_RECOVERED",
    "VERIFIED_STILL_FAILING",
    "VERIFIED_INCONCLUSIVE",
]
LogLevel = Literal["INFO", "WARN", "ERROR"]


class CamelModel(BaseModel):
    model_config = ConfigDict(
        alias_generator=to_camel,
        populate_by_name=True,
    )


class StrictCamelModel(BaseModel):
    model_config = ConfigDict(
        alias_generator=to_camel,
        populate_by_name=True,
        extra="forbid",
    )


class ErrorResponseDTO(CamelModel):
    code: str
    message: str
    trace_id: str | None = None
    details: dict[str, Any] = Field(default_factory=dict)
    timestamp: str | None = None


class AgentHealthDTO(CamelModel):
    status: Literal["ok", "error"]
    mysql: Literal["ok", "error"]
    redis: Literal["ok", "error"]
    timestamp: str


class MySqlStockDTO(CamelModel):
    total_quantity: int
    issued_quantity: int
    db_counter_remaining: int
    actual_issued_count: int
    actual_remaining: int


class RedisStockDTO(CamelModel):
    key: str
    status: RedisStockStatus
    remaining_quantity: int | None = None
    raw_value: str | None = None
    ttl: int | None = None
    error_message: str | None = None


class StockSnapshotDTO(CamelModel):
    template_no: str
    template_id: int
    template_status: int
    mysql: MySqlStockDTO
    redis: RedisStockDTO
    collected_at: str


class StabilitySummaryDTO(CamelModel):
    status: StabilityStatus
    requested_samples: int
    sample_count: int
    mismatch_count: int
    missing_key_count: int
    invalid_count: int
    negative_count: int
    error_count: int


class SampleDetailDTO(CamelModel):
    sample_index: int
    collected_at: str
    redis_status: RedisStockStatus
    redis_remaining: int | None = None
    db_counter_remaining: int
    actual_remaining: int
    comparison_status: str
    difference: int | None = None


class IssuanceSummaryDTO(CamelModel):
    template_total_quantity: int
    template_issued_quantity: int
    actual_issued_count: int
    actual_remaining: int
    issuance_diff: int
    is_oversold: bool


class OrderSummaryDTO(CamelModel):
    status: AuditStatus
    zombie_locked_count: int
    unlocked_active_count: int
    paid_not_redeemed_count: int
    redeemed_without_paid_order_count: int
    duplicate_bound_count: int
    user_mismatch_count: int
    expired_created_count: int


class InvariantCheckItemDTO(CamelModel):
    invariant_id: InvariantId
    name: str
    status: CheckStatus
    severity: RiskLevel
    root_cause_codes: list[str] = Field(default_factory=list)
    summary: str
    expected: Any = None
    actual: Any = None
    difference: int | None = None
    evidence: dict[str, Any] = Field(default_factory=dict)


class InvariantVerificationDTO(CamelModel):
    verification_id: str
    template_no: str
    trace_id: str
    overall_status: CheckStatus
    violated_invariants: list[str] = Field(default_factory=list)
    root_cause_codes: list[str] = Field(default_factory=list)
    stability: StabilitySummaryDTO
    samples_detail: list[SampleDetailDTO] = Field(default_factory=list)
    issuance_summary: IssuanceSummaryDTO
    order_summary: OrderSummaryDTO
    checks: list[InvariantCheckItemDTO] = Field(default_factory=list)
    suggested_actions: list[str] = Field(default_factory=list)
    verified_at: str


class IssuanceAnomalyItemDTO(CamelModel):
    coupon_no: str
    user_id: int | None = None
    status: int | None = None
    order_no: str | None = None
    received_time: str | None = None
    anomaly_reason: str


class IssuanceAuditDTO(CamelModel):
    template_no: str
    status: AuditStatus
    template_total_quantity: int
    template_issued_quantity: int
    actual_issued_count: int
    unused_count: int
    locked_count: int
    redeemed_count: int
    other_status_count: int
    issuance_diff: int
    actual_remaining: int
    is_oversold: bool
    duplicate_user_template_groups: int
    page: int
    page_size: int
    total_anomalies: int
    has_more: bool
    anomaly_items: list[IssuanceAnomalyItemDTO] = Field(default_factory=list)
    audited_at: str


class AnomalyBucketDTO(CamelModel, Generic[T]):
    count: int
    has_more: bool
    items: list[T] = Field(default_factory=list)


class ZombieLockedCouponItemDTO(CamelModel):
    coupon_no: str
    order_no: str | None = None
    order_status: str | None = None


class UnlockedActiveOrderCouponItemDTO(CamelModel):
    order_no: str
    coupon_no: str
    order_status: str
    coupon_status: int | None = None
    coupon_order_no: str | None = None


class PaidNotRedeemedCouponItemDTO(CamelModel):
    order_no: str
    coupon_no: str
    coupon_status: int | None = None
    paid_at: str | None = None


class RedeemedWithoutPaidOrderItemDTO(CamelModel):
    coupon_no: str
    order_no: str | None = None
    order_status: str | None = None


class DuplicateBoundCouponItemDTO(CamelModel):
    coupon_no: str
    order_count: int
    sample_order_nos: list[str] = Field(default_factory=list)


class UserMismatchItemDTO(CamelModel):
    order_no: str
    coupon_no: str
    order_user_id: int
    coupon_user_id: int


class ExpiredCreatedOrderItemDTO(CamelModel):
    order_no: str
    coupon_no: str
    expire_time: str


class OrderAuditDTO(CamelModel):
    template_no: str
    status: AuditStatus
    zombie_locked_coupons: AnomalyBucketDTO[ZombieLockedCouponItemDTO]
    unlocked_active_order_coupons: AnomalyBucketDTO[UnlockedActiveOrderCouponItemDTO]
    paid_not_redeemed_coupons: AnomalyBucketDTO[PaidNotRedeemedCouponItemDTO]
    redeemed_without_paid_order: AnomalyBucketDTO[RedeemedWithoutPaidOrderItemDTO]
    duplicate_bound_coupons: AnomalyBucketDTO[DuplicateBoundCouponItemDTO]
    user_mismatch_items: AnomalyBucketDTO[UserMismatchItemDTO]
    expired_created_orders: AnomalyBucketDTO[ExpiredCreatedOrderItemDTO]
    audited_at: str


class LogEntryDTO(CamelModel):
    timestamp: str
    level: LogLevel
    logger: str
    trace_id: str = ""
    message: str


class LogQueryResponseDTO(CamelModel):
    trace_id: str | None = None
    from_time: str = Field(alias="from")
    to: str
    total: int
    has_more: bool
    truncated: bool
    logs: list[LogEntryDTO] = Field(default_factory=list)


class ApprovalRecordViewDTO(CamelModel):
    approval_id: str
    proposal_id: str
    decision: Literal["APPROVE", "REJECT"]
    expected_proposal_hash: str
    approver: str
    comment: str | None = None
    decided_at: str


class ExecutionRecordViewDTO(CamelModel):
    execution_id: str
    proposal_id: str
    diagnosis_id: str
    expected_proposal_hash: str
    executor: str
    execution_channel: Literal["OPS_RUNBOOK", "ADMIN_CONSOLE", "MANUAL_CLI"]
    external_ticket_id: str | None = None
    reported_status: Literal["SUCCESS", "FAILED", "ABORTED"]
    executed_action_summary: str
    before_snapshot_note: str | None = None
    after_snapshot_note: str | None = None
    note: str | None = None
    executed_at: str
    reported_at: str


class ReverificationRecordViewDTO(CamelModel):
    reverification_id: str
    proposal_id: str
    verification_id: str
    original_diagnosis_id: str
    original_trace_id: str
    reverify_trace_id: str
    verdict: ReverificationVerdict
    before_snapshot: dict[str, Any] = Field(default_factory=dict)
    after_snapshot: dict[str, Any] = Field(default_factory=dict)
    evidence_ids: list[str] = Field(default_factory=list)
    summary: str
    verified_at: str
    created_at: str


class ProposalDTO(CamelModel):
    proposal_id: str
    diagnosis_id: str
    trace_id: str
    template_no: str
    invariant_id: str
    action_type: ActionType
    status: ProposalStatus
    proposal_version: int
    proposal_hash: str
    observed_redis_remaining: int | None = None
    observed_db_counter_remaining: int | None = None
    observed_actual_remaining: int | None = None
    recommended_target_value: int | None = None
    root_cause_codes: list[str] = Field(default_factory=list)
    evidence_ids: list[str] = Field(default_factory=list)
    risk_level: RiskLevel
    risk_summary: str
    prohibited_actions: list[str] = Field(default_factory=list)
    precheck_checklist: list[str] = Field(default_factory=list)
    expires_at: str
    created_at: str
    updated_at: str
    approval_record: ApprovalRecordViewDTO | None = None
    execution_record: ExecutionRecordViewDTO | None = None
    latest_reverification: ReverificationRecordViewDTO | None = None
    reverification_history: list[ReverificationRecordViewDTO] = Field(default_factory=list)


class CreateProposalRequestDTO(StrictCamelModel):
    idempotency_key: str = Field(min_length=1, max_length=128)
    diagnosis_id: str = Field(min_length=1, max_length=64)
    trace_id: str = Field(min_length=1, max_length=64)
    template_no: str = Field(min_length=1, max_length=64)
    invariant_id: str = Field(min_length=1, max_length=64)
    action_type: ActionType
    observed_redis_remaining: int | None = None
    observed_db_counter_remaining: int | None = None
    observed_actual_remaining: int | None = None
    recommended_target_value: int | None = None
    root_cause_codes: list[str]
    evidence_ids: list[str]
    risk_level: RiskLevel
    risk_summary: str = Field(min_length=1, max_length=512)
    prohibited_actions: list[str]
    precheck_checklist: list[str]
    expires_at: str = Field(min_length=1)


class SubmitReverificationRequestDTO(StrictCamelModel):
    idempotency_key: str = Field(min_length=1, max_length=128)
    verification_id: str = Field(min_length=1, max_length=64)
    reverify_trace_id: str = Field(min_length=1, max_length=64)
    verdict: ReverificationVerdict
    before_snapshot: dict[str, Any]
    after_snapshot: dict[str, Any]
    evidence_ids: list[str]
    summary: str = Field(min_length=1, max_length=512)
    verified_at: str = Field(min_length=1)
