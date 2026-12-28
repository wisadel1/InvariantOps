import re
from typing import Any
from uuid import uuid4

from app.clients.campus_coupon import CampusCouponClient
from app.clients.campus_coupon.schemas import CreateProposalRequestDTO
from app.invariants.registry import InvariantRegistry


_FAKE_BOUNDARY_TAG_PATTERN = re.compile(r"</?\s*untrusted_log_data[^>]*>", re.IGNORECASE)


def _neutralize_untrusted_text(text: str) -> str:
    return _FAKE_BOUNDARY_TAG_PATTERN.sub("[REDACTED_TAG]", text)


def _resolve_trace_id(trace_id: str | None) -> str:
    return trace_id or f"tool-{uuid4().hex[:12]}"


def _validate_proposal_safety_client_side(
    *,
    action_type: str,
    root_cause_codes: list[str],
    risk_level: str,
    observed_redis_remaining: int | None,
    observed_db_counter_remaining: int | None,
    observed_actual_remaining: int | None,
    recommended_target_value: int | None,
) -> None:
    """Client-side defense-in-depth mirror of Java anti-wrong-direction rules (REQ-401)."""
    if (
        action_type == "ALIGN_REDIS_STOCK"
        and "DB_ISSUED_COUNTER_DRIFT" in root_cause_codes
        and (
            observed_redis_remaining is None
            or observed_actual_remaining is None
            or observed_redis_remaining == observed_actual_remaining
        )
    ):
        raise ValueError(
            "PROPOSAL_WRONG_DIRECTION: 严禁在 DB_ISSUED_COUNTER_DRIFT 场景提交 ALIGN_REDIS_STOCK"
        )

    if action_type == "ALIGN_REDIS_STOCK":
        if (
            observed_actual_remaining is None
            or observed_db_counter_remaining is None
            or observed_db_counter_remaining != observed_actual_remaining
            or recommended_target_value is None
            or recommended_target_value < 0
            or recommended_target_value != observed_actual_remaining
            or (
                observed_redis_remaining is not None
                and observed_redis_remaining >= observed_actual_remaining
            )
        ):
            raise ValueError(
                "PROPOSAL_TARGET_INVALID: ALIGN_REDIS_STOCK 必须满足计数与真实剩余一致、目标等于真实剩余且严禁超分配调高"
            )

    if (
        ("COUPON_OVERSOLD" in root_cause_codes or "REDIS_OVER_ALLOCATED_RISK" in root_cause_codes)
        and risk_level != "CRITICAL"
    ):
        raise ValueError("PROPOSAL_RISK_TOO_LOW: 超发/超卖风险提案必须标记为 CRITICAL")


def create_http_list_invariants_handler(invariant_registry: InvariantRegistry):
    async def handler() -> dict[str, Any]:
        items = [item.model_dump(mode="json") for item in invariant_registry.list_all()]
        return {"total": len(items), "invariants": items}

    return handler


def create_get_stock_snapshot_handler(client: CampusCouponClient):
    async def handler(template_no: str, trace_id: str | None = None) -> dict[str, Any]:
        dto = await client.get_stock_snapshot(
            template_no, trace_id=_resolve_trace_id(trace_id)
        )
        return dto.model_dump(mode="json")

    return handler


def create_verify_invariants_http_handler(client: CampusCouponClient):
    async def handler(
        template_no: str,
        samples: int = 3,
        interval_ms: int = 1000,
        trace_id: str | None = None,
    ) -> dict[str, Any]:
        dto = await client.verify_invariants(
            template_no,
            samples=samples,
            interval_ms=interval_ms,
            trace_id=_resolve_trace_id(trace_id),
        )
        return dto.model_dump(mode="json")

    return handler


def create_audit_issuance_handler(client: CampusCouponClient):
    async def handler(
        template_no: str,
        page: int = 1,
        page_size: int = 20,
        trace_id: str | None = None,
    ) -> dict[str, Any]:
        dto = await client.audit_issuance(
            template_no,
            page=page,
            page_size=page_size,
            trace_id=_resolve_trace_id(trace_id),
        )
        return dto.model_dump(mode="json")

    return handler


def create_audit_orders_handler(client: CampusCouponClient):
    async def handler(
        template_no: str,
        sample_limit: int = 20,
        trace_id: str | None = None,
    ) -> dict[str, Any]:
        dto = await client.audit_orders(
            template_no,
            sample_limit=sample_limit,
            trace_id=_resolve_trace_id(trace_id),
        )
        return dto.model_dump(mode="json")

    return handler


def create_search_logs_handler(client: CampusCouponClient):
    async def handler(
        filter_trace_id: str | None = None,
        from_time: str | None = None,
        to_time: str | None = None,
        level: str | None = None,
        keyword: str | None = None,
        limit: int = 50,
        trace_id: str | None = None,
    ) -> dict[str, Any]:
        dto = await client.search_logs(
            filter_trace_id=filter_trace_id,
            from_time=from_time,
            to_time=to_time,
            level=level,
            keyword=keyword,
            limit=limit,
            trace_id=_resolve_trace_id(trace_id),
        )
        payload = dto.model_dump(mode="json")
        for entry in payload.get("logs", []):
            if isinstance(entry.get("message"), str):
                entry["message"] = _neutralize_untrusted_text(entry["message"])
        payload["untrusted_data"] = True
        return payload

    return handler


def create_propose_repair_handler(client: CampusCouponClient):
    async def handler(
        idempotency_key: str,
        diagnosis_id: str,
        template_no: str,
        invariant_id: str,
        action_type: str,
        root_cause_codes: list[str],
        evidence_ids: list[str],
        risk_level: str,
        risk_summary: str,
        prohibited_actions: list[str],
        precheck_checklist: list[str],
        expires_at: str,
        observed_redis_remaining: int | None = None,
        observed_db_counter_remaining: int | None = None,
        observed_actual_remaining: int | None = None,
        recommended_target_value: int | None = None,
        trace_id_ref: str | None = None,
        trace_id: str | None = None,
    ) -> dict[str, Any]:
        _validate_proposal_safety_client_side(
            action_type=action_type,
            root_cause_codes=root_cause_codes,
            risk_level=risk_level,
            observed_redis_remaining=observed_redis_remaining,
            observed_db_counter_remaining=observed_db_counter_remaining,
            observed_actual_remaining=observed_actual_remaining,
            recommended_target_value=recommended_target_value,
        )
        header_trace_id = _resolve_trace_id(trace_id)
        proposal_trace_id = trace_id_ref or header_trace_id
        req = CreateProposalRequestDTO(
            idempotency_key=idempotency_key,
            diagnosis_id=diagnosis_id,
            trace_id=proposal_trace_id,
            template_no=template_no,
            invariant_id=invariant_id,
            action_type=action_type,
            observed_redis_remaining=observed_redis_remaining,
            observed_db_counter_remaining=observed_db_counter_remaining,
            observed_actual_remaining=observed_actual_remaining,
            recommended_target_value=recommended_target_value,
            root_cause_codes=root_cause_codes,
            evidence_ids=evidence_ids,
            risk_level=risk_level,
            risk_summary=risk_summary,
            prohibited_actions=prohibited_actions,
            precheck_checklist=precheck_checklist,
            expires_at=expires_at,
        )
        dto = await client.create_proposal(req, trace_id=header_trace_id)
        return dto.model_dump(mode="json")

    return handler


def create_reverify_invariants_handler(client: CampusCouponClient):
    async def handler(
        template_no: str,
        samples: int = 3,
        interval_ms: int = 1000,
        trace_id: str | None = None,
    ) -> dict[str, Any]:
        dto = await client.verify_invariants(
            template_no,
            samples=samples,
            interval_ms=interval_ms,
            trace_id=_resolve_trace_id(trace_id),
        )
        return dto.model_dump(mode="json")

    return handler
