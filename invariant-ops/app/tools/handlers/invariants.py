from app.invariants.registry import InvariantRegistry
from app.services.invariant_verification_service import (
    InvariantVerificationService,
)


def create_list_invariants_handler(invariant_registry: InvariantRegistry):
    def list_invariants() -> dict:
        invariants = [
            item.model_dump(mode="json")
            for item in invariant_registry.list_all()
        ]
        return {
            "count": len(invariants),
            "invariants": invariants,
        }

    return list_invariants


def create_verify_invariants_handler(
    verification_service: InvariantVerificationService,
):
    async def verify_coupon_invariants(template_no: str) -> dict:
        report = await verification_service.verify_template(template_no)
        return report.model_dump(mode="json")

    return verify_coupon_invariants
