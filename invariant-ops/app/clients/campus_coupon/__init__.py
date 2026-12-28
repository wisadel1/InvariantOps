from app.clients.campus_coupon.client import CampusCouponClient
from app.clients.campus_coupon.exceptions import (
    CampusCouponAuthError,
    CampusCouponConflictError,
    CampusCouponError,
    CampusCouponNotFoundError,
    CampusCouponProtocolError,
    CampusCouponTimeoutError,
    CampusCouponUnavailableError,
    CampusCouponValidationError,
)

__all__ = [
    "CampusCouponClient",
    "CampusCouponError",
    "CampusCouponTimeoutError",
    "CampusCouponUnavailableError",
    "CampusCouponAuthError",
    "CampusCouponNotFoundError",
    "CampusCouponConflictError",
    "CampusCouponValidationError",
    "CampusCouponProtocolError",
]
