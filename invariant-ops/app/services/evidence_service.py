import hashlib
import json
from datetime import datetime, timezone
from typing import Any

from app.schemas.evidence import (
    Evidence,
    EvidencePhase,
    EvidenceReliability,
    EvidenceType,
)


def _canonical_hash(data: Any) -> str:
    raw = json.dumps(data, sort_keys=True, ensure_ascii=False, default=str).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()[:16]


def _extract_entities(template_no: str | None, content: dict[str, Any]) -> list[str]:
    entities: list[str] = []
    seen: set[str] = set()

    def _add(tag: str) -> None:
        if tag and tag not in seen:
            seen.add(tag)
            entities.append(tag)

    if template_no:
        _add(f"template:{template_no}")
    if isinstance(content.get("template_no"), str):
        _add(f"template:{content['template_no']}")
    if isinstance(content.get("templateNo"), str):
        _add(f"template:{content['templateNo']}")

    for bucket_name in (
        "zombie_locked_coupons",
        "unlocked_active_order_coupons",
        "paid_not_redeemed_coupons",
        "redeemed_without_paid_order",
        "user_mismatch_items",
        "expired_created_orders",
        "duplicate_bound_coupons",
    ):
        bucket = content.get(bucket_name)
        if isinstance(bucket, dict):
            for item in bucket.get("items", [])[:10]:
                if isinstance(item, dict):
                    if item.get("order_no"):
                        _add(f"order:{item['order_no']}")
                    for sample_order_no in item.get("sample_order_nos") or []:
                        if isinstance(sample_order_no, str) and sample_order_no:
                            _add(f"order:{sample_order_no}")
                    if item.get("coupon_no"):
                        _add(f"coupon:{item['coupon_no']}")
    return entities


def _parse_collected_at(content: dict[str, Any]) -> datetime:
    for key in ("verified_at", "collected_at", "audited_at", "to"):
        raw = content.get(key)
        if isinstance(raw, str) and raw:
            try:
                return datetime.fromisoformat(raw.replace("Z", "+00:00"))
            except ValueError:
                pass
    return datetime.now(timezone.utc)


class EvidenceService:
    """Creates, labels, and deduplicates Evidence items per phase (REQ-701)."""

    _TOOL_SPEC: dict[str, tuple[str, EvidenceType, EvidenceReliability]] = {
        "get_stock_snapshot": (
            "java:/api/agent/stock/{templateNo}",
            "STOCK_SNAPSHOT",
            "OBSERVATIONAL",
        ),
        "verify_invariants": (
            "java:/api/agent/invariants/verify/{templateNo}",
            "INVARIANT_RESULT",
            "DETERMINISTIC",
        ),
        "audit_issuance": (
            "java:/api/agent/audit/issuance/{templateNo}",
            "ISSUANCE_AUDIT",
            "DETERMINISTIC",
        ),
        "audit_orders": (
            "java:/api/agent/audit/orders/{templateNo}",
            "ORDER_AUDIT",
            "DETERMINISTIC",
        ),
        "search_logs": (
            "java:/api/agent/logs",
            "LOG_ENTRY",
            "UNTRUSTED_TEXT",
        ),
        "reverify_invariants": (
            "java:/api/agent/invariants/verify/{templateNo}",
            "REVERIFICATION_RESULT",
            "DETERMINISTIC",
        ),
    }

    @classmethod
    def build_evidence_id(cls, phase: EvidencePhase, existing_count: int) -> str:
        prefix_offset = 101 if phase == "REVERIFICATION" else 1
        return f"E{prefix_offset + existing_count:03d}"

    @classmethod
    def create_from_tool_output(
        cls,
        *,
        diagnosis_id: str,
        trace_id: str,
        tool_name: str,
        content: dict[str, Any],
        existing_evidence: list[Evidence],
        template_no: str | None = None,
        phase: EvidencePhase = "DIAGNOSIS",
        source_reference: str | None = None,
    ) -> tuple[Evidence | None, bool]:
        """Build an Evidence item and deduplicate against existing_evidence in the same phase.

        Returns (evidence_or_none_if_duplicate, is_new).
        """
        if tool_name not in cls._TOOL_SPEC:
            raise ValueError(f"Unsupported tool for Evidence creation: {tool_name}")

        source_tpl, evidence_type, reliability = cls._TOOL_SPEC[tool_name]
        source = (
            source_tpl.format(templateNo=template_no)
            if template_no and "{templateNo}" in source_tpl
            else source_tpl
        )
        dedupe_payload = {
            "phase": phase,
            "evidence_type": evidence_type,
            "source": source,
            "content": content,
        }
        dedupe_key = f"{phase}:{evidence_type}:{_canonical_hash(dedupe_payload)}"

        phase_items = [e for e in existing_evidence if e.phase == phase]
        if any(e.dedupe_key == dedupe_key for e in phase_items):
            return None, False

        evidence_id = cls.build_evidence_id(phase, len(phase_items))
        ev = Evidence(
            evidence_id=evidence_id,
            diagnosis_id=diagnosis_id,
            trace_id=trace_id,
            phase=phase,
            source=source,
            evidence_type=evidence_type,
            collected_at=_parse_collected_at(content),
            content=content,
            reliability=reliability,
            related_entities=_extract_entities(template_no, content),
            source_reference=source_reference or content.get("verification_id"),
            dedupe_key=dedupe_key,
        )
        return ev, True

    @classmethod
    def merge_deduplicated(
        cls,
        existing: list[dict[str, Any]],
        new_items: list[Evidence],
    ) -> list[dict[str, Any]]:
        seen_keys = {item.get("dedupe_key") for item in existing if isinstance(item, dict)}
        merged = list(existing)
        for item in new_items:
            if item.dedupe_key not in seen_keys:
                seen_keys.add(item.dedupe_key)
                merged.append(item.model_dump(mode="json"))
        return merged
