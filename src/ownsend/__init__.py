"""Ownsend SDK: transactional email on your own Cloudflare account.

Ownsend is self-hosted, so there is no default base URL: pass your install's address (or set ``OWNSEND_BASE_URL``).
"""

from . import types, webhooks
from ._client import (
    DEFAULT_TIMEOUT,
    AsyncBatch,
    AsyncEmails,
    AsyncInbound,
    AsyncInboundPoll,
    AsyncOwnsend,
    Batch,
    Emails,
    Inbound,
    InboundPoll,
    Ownsend,
    normalize_base_url,
)
from ._version import __version__
from .errors import ErrorNames, OwnsendConfigError, OwnsendError, WebhookVerificationError
from .types import (
    Attachment,
    BatchEmail,
    BatchResponse,
    Download,
    Email,
    EmailEvent,
    EmailRef,
    InboundEmail,
    InboundEvent,
    InboundList,
    InboundSummary,
    SendEmailParams,
    SendEmailResponse,
    Tag,
    TemplateRef,
    WebhookEvent,
)

__all__ = [
    "DEFAULT_TIMEOUT",
    "AsyncBatch",
    "AsyncEmails",
    "AsyncInbound",
    "AsyncInboundPoll",
    "AsyncOwnsend",
    "Attachment",
    "Batch",
    "BatchEmail",
    "BatchResponse",
    "Download",
    "Email",
    "EmailEvent",
    "EmailRef",
    "Emails",
    "ErrorNames",
    "Inbound",
    "InboundEmail",
    "InboundEvent",
    "InboundList",
    "InboundPoll",
    "InboundSummary",
    "Ownsend",
    "OwnsendConfigError",
    "OwnsendError",
    "SendEmailParams",
    "SendEmailResponse",
    "Tag",
    "TemplateRef",
    "WebhookEvent",
    "WebhookVerificationError",
    "__version__",
    "normalize_base_url",
    "types",
    "webhooks",
]
