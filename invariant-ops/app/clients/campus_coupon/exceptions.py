from typing import Any


class CampusCouponError(Exception):
    """Base exception for Java CampusCoupon Agent API calls."""

    def __init__(
        self,
        message: str,
        *,
        status_code: int | None = None,
        code: str | None = None,
        trace_id: str | None = None,
        details: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message)
        self.message = message
        self.status_code = status_code
        self.code = code
        self.trace_id = trace_id
        self.details = details or {}


class CampusCouponTimeoutError(CampusCouponError):
    """Raised when connecting to or reading from Java times out."""


class CampusCouponUnavailableError(CampusCouponError):
    """Raised when Java is unreachable or returns 502/503/504."""


class CampusCouponAuthError(CampusCouponError):
    """Raised on HTTP 401/403 authentication or authorization failure."""


class CampusCouponNotFoundError(CampusCouponError):
    """Raised on HTTP 404 resource not found."""


class CampusCouponConflictError(CampusCouponError):
    """Raised on HTTP 409 state/hash/expiry/idempotency conflicts."""


class CampusCouponValidationError(CampusCouponError):
    """Raised on HTTP 400/422 validation or anti-wrong-direction failures."""


class CampusCouponProtocolError(CampusCouponError):
    """Raised on invalid JSON, schema mismatch, or oversized response."""
