"""Webhook signature verification. Needs no API key and no client."""

from __future__ import annotations

import hashlib
import hmac
import json
import math
import re
import time
from collections.abc import Sequence
from typing import cast

from .errors import WebhookVerificationError
from .types import WebhookEvent

#: The header Ownsend signs each delivery with.
SIGNATURE_HEADER = "Ownsend-Signature"

_TIMESTAMP = re.compile(r"[0-9]{1,12}")


def _not_json(_: str) -> None:
    raise ValueError("not JSON")


def verify(
    payload: str | bytes | bytearray | memoryview,
    signature: str | None,
    secret: str | Sequence[str],
    *,
    tolerance: float = 300,
    now: float | None = None,
) -> WebhookEvent:
    """Check ``Ownsend-Signature`` and return the parsed event.

    The header is ``t=<unix>,v1=<hex>[,v1=<hex>]``: HMAC-SHA256 of ``"<t>.<raw body>"`` with the ``whsec_…`` secret.

    :param payload: the raw request body, exactly as received (before JSON parsing).
    :param signature: the ``Ownsend-Signature`` header.
    :param secret: the ``whsec_…`` secret, or several (during a rotation): any may match.
    :param tolerance: seconds the timestamp may be away from now.
    :param now: Unix seconds; for tests.
    :raises WebhookVerificationError: the signature is missing, malformed, too old, or does not match.
    """
    if not signature:
        raise WebhookVerificationError("Missing Ownsend-Signature header.")
    t: str | None = None
    sigs: list[str] = []
    for part in signature.split(","):
        i = part.find("=")
        if i <= 0:
            raise WebhookVerificationError("Malformed Ownsend-Signature header.")
        k, v = part[:i].strip(), part[i + 1 :].strip()
        if k == "t":
            if t is not None:
                raise WebhookVerificationError("Malformed Ownsend-Signature header.")
            t = v
        elif k == "v1":
            sigs.append(v.lower())
    if t is None or not _TIMESTAMP.fullmatch(t):
        raise WebhookVerificationError("Ownsend-Signature has no valid timestamp.")
    if not sigs:
        raise WebhookVerificationError("Ownsend-Signature has no v1 signature.")
    current = math.floor(time.time()) if now is None else now
    # A NaN or infinite value would make the freshness check pass for any timestamp.
    if isinstance(tolerance, bool) or not isinstance(tolerance, (int, float)) or not math.isfinite(tolerance) or tolerance < 0:
        raise WebhookVerificationError("tolerance must be a finite number of seconds, 0 or more.")
    if isinstance(current, bool) or not isinstance(current, (int, float)) or not math.isfinite(current):
        raise WebhookVerificationError("now must be a finite Unix time in seconds.")
    if abs(current - int(t)) > tolerance:
        raise WebhookVerificationError("Ownsend-Signature timestamp is outside the tolerance.")
    body = payload.encode("utf-8") if isinstance(payload, str) else bytes(payload)
    signed = f"{t}.".encode("ascii") + body
    secrets = [secret] if isinstance(secret, str) else list(secret)
    if not secrets or any(not isinstance(s, str) or not s for s in secrets):
        raise WebhookVerificationError("No webhook secret given.")
    ok = False
    for s in secrets:
        expected = hmac.new(s.encode("utf-8"), signed, hashlib.sha256).hexdigest().encode("ascii")
        for v in sigs:
            # Every candidate is compared, in constant time each: no early exit to time.
            if hmac.compare_digest(v.encode("utf-8"), expected):
                ok = True
    if not ok:
        raise WebhookVerificationError("Ownsend-Signature does not match the payload.")
    try:
        event = json.loads(body.decode("utf-8"), parse_constant=_not_json)
    except ValueError:
        raise WebhookVerificationError("The payload is not JSON.") from None
    return cast(WebhookEvent, event)


class Webhooks:
    """``client.webhooks.verify``: the same function, for code that already holds a client."""

    verify = staticmethod(verify)
