"""Errors raised by the SDK."""

from __future__ import annotations

from typing import Any


class ErrorNames:
    """The API's error names, plus the two the SDK uses when there is no Ownsend answer. Match on ``OwnsendError.name``."""

    MISSING_API_KEY = "missing_api_key"
    INVALID_API_KEY = "invalid_api_key"
    INVALID_PARAMETER = "invalid_parameter"
    INVALID_IDEMPOTENCY_KEY = "invalid_idempotency_key"
    APP_PAUSED = "app_paused"
    FORBIDDEN_SENDER = "forbidden_sender"
    RECIPIENT_NOT_ALLOWED = "recipient_not_allowed"
    NOT_FOUND = "not_found"
    INVALID_IDEMPOTENT_REQUEST = "invalid_idempotent_request"
    CONCURRENT_IDEMPOTENT_REQUESTS = "concurrent_idempotent_requests"
    IDEMPOTENT_REQUEST_REJECTED = "idempotent_request_rejected"
    VALIDATION_ERROR = "validation_error"
    ALL_RECIPIENTS_SUPPRESSED = "all_recipients_suppressed"
    DAILY_QUOTA_EXCEEDED = "daily_quota_exceeded"
    RATE_LIMIT_EXCEEDED = "rate_limit_exceeded"
    PROVIDER_QUOTA_EXCEEDED = "provider_quota_exceeded"
    PROVIDER_ERROR = "provider_error"
    SENDING_DISABLED = "sending_disabled"
    STORAGE_FULL = "storage_full"
    INTERNAL_ERROR = "internal_error"
    #: The response was not Ownsend's JSON (a proxy, a wrong base URL).
    APPLICATION_ERROR = "application_error"
    #: The request never got an answer: DNS, connection, TLS, timeout.
    NETWORK_ERROR = "network_error"


class OwnsendError(Exception):
    """An API call failed: Ownsend refused it, something else answered, or nothing answered.

    ``name`` is what to match on; ``message`` is for people.
    """

    def __init__(
        self,
        *,
        status_code: int | None,
        name: str,
        message: str,
        request_id: str | None = None,
        retry_after: int | None = None,
        details: Any = None,
    ) -> None:
        super().__init__(f"{name}: {message}")
        #: HTTP status; ``None`` when no answer came back (``network_error``).
        self.status_code = status_code
        self.name = name
        self.message = message
        #: ``X-Ownsend-Request-Id`` of the response: quote it when reporting a problem.
        self.request_id = request_id
        #: Seconds, from ``Retry-After`` (rate limits).
        self.retry_after = retry_after
        #: Extra detail some errors carry (for example which field failed).
        self.details = details

    def __repr__(self) -> str:
        return (
            f"OwnsendError(status_code={self.status_code!r}, name={self.name!r}, message={self.message!r}, request_id={self.request_id!r})"
        )


class OwnsendConfigError(ValueError):
    """A mistake in the code calling the SDK (no key, no base URL, a datetime without a timezone), never an API answer."""


class WebhookVerificationError(Exception):
    """The webhook's signature is missing, malformed, too old, or does not match the payload."""
