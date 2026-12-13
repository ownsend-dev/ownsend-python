"""Request and response shapes, as the API sends them (snake_case).

They are ``TypedDict``: plain dicts at run time, checked by a type checker. A response may carry more keys than listed
here; a request key the SDK does not know is passed on, so the server names it instead of the SDK dropping it.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Literal, TypedDict

# ----------------------------------------------------------------------------------------------------------------------
# Requests


class _AttachmentRequired(TypedDict):
    filename: str


class Attachment(_AttachmentRequired, total=False):
    #: Base64 text, or bytes the SDK encodes (a list of byte values too, as Resend's Python SDK takes).
    content: str | bytes | bytearray | memoryview | Sequence[int]
    #: An https URL Ownsend fetches before sending.
    path: str
    content_type: str
    #: Makes the part inline (``cid:``).
    content_id: str


class Tag(TypedDict):
    name: str
    value: str


class _TemplateRequired(TypedDict):
    #: ``tpl_…`` or the template's alias.
    id: str


class TemplateRef(_TemplateRequired, total=False):
    variables: dict[str, str | int | float]


class _EmailTo(TypedDict):
    to: str | Sequence[str]


# "from" is a Python keyword, so this one cannot be written as a class.
_EmailFrom = TypedDict("_EmailFrom", {"from": str}, total=False)


class BatchEmail(_EmailTo, _EmailFrom, total=False):
    """One email of a batch: everything a send takes, except attachments."""

    cc: str | Sequence[str]
    bcc: str | Sequence[str]
    #: One address.
    reply_to: str | Sequence[str]
    subject: str
    html: str
    text: str
    headers: dict[str, str]
    tags: Sequence[Tag]
    #: ISO 8601 or words ("in 10 min", "tomorrow at 9am ET"), at most 30 days ahead. A datetime needs a timezone.
    scheduled_at: str | datetime
    template: TemplateRef


class SendEmailParams(BatchEmail, total=False):
    attachments: Sequence[Attachment]


# ----------------------------------------------------------------------------------------------------------------------
# Responses


class _SendEmailResponseRequired(TypedDict):
    id: str


class SendEmailResponse(_SendEmailResponseRequired, total=False):
    #: RFC Message-ID Cloudflare gave the message (absent for a scheduled send, some replays, or status "unknown").
    message_id: str
    #: "unknown" (HTTP 202): Cloudflare's answer was missing or unreadable; the outcome settles later (webhooks, get).
    status: Literal["unknown"]
    #: True when Ownsend replayed a stored answer for the same idempotency key.
    replayed: bool


#: accepted, sent, deferred, delivered, bounced_soft, bounced_hard, complained, failed, rejected, suppressed, unknown.
RecipientStatus = str


class EmailRecipient(TypedDict):
    address: str
    field: Literal["to", "cc", "bcc"]
    status: RecipientStatus
    terminal: bool
    stale: bool
    reason: str | None
    last_event_at: str | None


class EmailOwnsend(TypedDict):
    status: str
    cf_message_id: str | None
    rfc_message_id: str | None
    reason: str | None
    recipients: list[EmailRecipient]


_EmailFromField = TypedDict("_EmailFromField", {"from": str})


class _EmailRequired(_EmailFromField):
    object: Literal["email"]
    id: str
    to: list[str]
    cc: list[str]
    bcc: list[str]
    reply_to: list[str] | None
    subject: str
    html: str | None
    text: str | None
    created_at: str
    #: sent, delivery_delayed, delivered, bounced, complained, failed, unknown, scheduled, canceled, or None.
    last_event: str | None
    scheduled_at: str | None
    ownsend: EmailOwnsend


class Email(_EmailRequired, total=False):
    sandbox: bool


class EmailRef(TypedDict):
    object: Literal["email"]
    id: str


class BatchItem(TypedDict):
    id: str


class BatchError(TypedDict):
    index: int
    message: str


class _BatchResponseRequired(TypedDict):
    data: list[BatchItem]


class BatchResponse(_BatchResponseRequired, total=False):
    #: Permissive mode (always present there, possibly empty): the refused emails, by index in the request.
    errors: list[BatchError]


class Address(TypedDict):
    name: str | None
    address: str


class Envelope(TypedDict):
    to: str


# "from" again.
_EnvelopeFrom = TypedDict("_EnvelopeFrom", {"from": str})


class InboundEnvelope(Envelope, _EnvelopeFrom):
    pass


_InboundFrom = TypedDict("_InboundFrom", {"from": str | None})


class InboundSummary(_InboundFrom):
    object: Literal["inbound"]
    id: str
    cursor: str
    received_at: str
    state: str
    domain: str
    envelope: InboundEnvelope
    subject: str | None
    size_bytes: int
    attachments: int
    expires_at: str | None


class _InboundListRequired(TypedDict):
    object: Literal["list"]
    has_more: bool
    data: list[InboundSummary]


class InboundList(_InboundListRequired, total=False):
    next_before: str | None
    next_after: str | None


class InboundAttachment(TypedDict):
    n: int
    filename: str
    content_type: str
    size: int
    content_id: str | None
    related: bool
    url: str | None


class _AuthResultRequired(TypedDict):
    spf: str
    dkim: str
    dmarc: str


class AuthResult(_AuthResultRequired, total=False):
    details: Any


class InboundRule(TypedDict):
    id: str
    name: str | None


class Header(TypedDict):
    name: str
    value: str


class _InboundMessage(_InboundFrom):
    """The parsed message's fields, shared by GET /inbound/{id} and the inbound.received webhook."""

    id: str
    domain: str
    received_at: str
    envelope: InboundEnvelope
    from_addr: Address | None
    reply_to: list[Address]
    to: list[str]
    to_addrs: list[Address]
    cc: list[str]
    cc_addrs: list[Address]
    subject: str | None
    message_id: str | None
    date: str | None
    size_bytes: int
    auth: AuthResult
    rule: InboundRule | None
    parsed: bool
    note: str | None
    text: str | None
    html: str | None
    headers: list[Header]
    headers_truncated: bool
    attachments: list[InboundAttachment]


class InboundEmail(_InboundMessage):
    object: Literal["inbound"]
    state: str
    #: Absolute URL; needs the API key.
    raw_url: str | None
    expires_at: str | None


@dataclass(frozen=True)
class Download:
    """A raw message or an attachment."""

    content: bytes
    content_type: str
    #: From Content-Disposition, when given.
    filename: str | None


# ----------------------------------------------------------------------------------------------------------------------
# Webhook events


class _EventEmailRequired(_EmailFromField):
    id: str
    message_id: str | None
    to: list[str]
    subject: str
    created_at: str


class EventEmail(_EventEmailRequired, total=False):
    pass


class EventRecipient(TypedDict):
    address: str
    status: RecipientStatus
    terminal: bool
    reason: str | None
    at: str


class EmailEventData(TypedDict, total=False):
    email: EventEmail
    recipient: EventRecipient
    #: Set (and email/recipient omitted) when the payload was too large to deliver whole: GET /emails/{id} has it all.
    truncated: bool


EmailEventType = Literal[
    "email.sent",
    "email.delivered",
    "email.delivery_delayed",
    "email.bounced",
    "email.complained",
    "email.failed",
    "email.suppressed",
    "email.unknown",
]


class EmailEvent(TypedDict):
    type: EmailEventType
    id: str
    created_at: str
    api_version: str
    data: EmailEventData


class InboundEventMessage(_InboundMessage):
    truncated: bool


class InboundEventData(TypedDict):
    inbound: InboundEventMessage


class InboundEvent(TypedDict):
    type: Literal["inbound.received"]
    id: str
    created_at: str
    api_version: str
    data: InboundEventData


class AlertData(TypedDict):
    id: str
    kind: str
    scope: str
    state: str
    opened_at: str
    resolved_at: str | None
    text: str
    link: str
    ownsend: str


class AlertEvent(TypedDict):
    type: Literal["alert.opened", "alert.resolved", "alert.test"]
    created_at: str
    text: str
    content: str
    data: AlertData


#: What ``webhooks.verify`` returns. Comparing ``event["type"]`` with a name tells a type checker which one it is.
WebhookEvent = EmailEvent | InboundEvent | AlertEvent
