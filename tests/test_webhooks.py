from __future__ import annotations

import hashlib
import hmac
import json
import math
import re
from pathlib import Path
from typing import Any

import pytest

from ownsend import Ownsend, WebhookVerificationError, webhooks

from .conftest import BASE, KEY


def sign(secrets: list[str], body: str, t: int | str) -> str:
    """The server's signer (ownsend-dev src/webhooks.ts signPayload), reimplemented."""
    return ",".join([f"t={t}", *(f"v1={hmac.new(s.encode(), f'{t}.{body}'.encode(), hashlib.sha256).hexdigest()}" for s in secrets)])


BODY = json.dumps(
    {
        "type": "email.delivered",
        "id": "evt_1",
        "created_at": "2026-12-13T00:00:00.000Z",
        "api_version": "2026-12-01",
        "data": {"email": {"id": "em_1"}, "recipient": {"address": "a@example.org", "status": "delivered"}},
    }
)
NOW = 1_765_600_000

# Pinned in ownsend-go and ownsend-node, produced with the server's signPayload. Literal values: do not compute.
VECTORS = json.loads((Path(__file__).parent / "webhook_vectors.json").read_text(encoding="utf-8"))
FIXED_SECRET = "whsec_test_secret_0123456789abcdef"
FIXED_NOW = 1765016469


def test_accepts_a_valid_signature_and_returns_the_parsed_event_from_text_or_bytes() -> None:
    ev = webhooks.verify(BODY, sign(["whsec_a"], BODY, NOW), "whsec_a", now=NOW)
    assert ev["type"] == "email.delivered"
    assert ev == json.loads(BODY)
    for raw in (BODY.encode(), bytearray(BODY.encode()), memoryview(BODY.encode())):
        assert webhooks.verify(raw, sign(["whsec_a"], BODY, NOW), "whsec_a", now=NOW)["type"] == "email.delivered"


def test_the_client_carries_the_same_function_and_the_header_name() -> None:
    with Ownsend(KEY, base_url=BASE) as client:
        assert client.webhooks.verify(BODY, sign(["whsec_a"], BODY, NOW), "whsec_a", now=NOW)["type"] == "email.delivered"
    assert webhooks.SIGNATURE_HEADER == "Ownsend-Signature"


def test_matches_the_vectors_pinned_in_the_other_sdks() -> None:
    ev: Any = webhooks.verify(VECTORS["body"], VECTORS["header"], FIXED_SECRET, now=FIXED_NOW)
    assert (ev["type"], ev["data"]["email"]["subject"]) == ("email.delivered", "Your receipt — café")
    assert sign([FIXED_SECRET], VECTORS["body"], FIXED_NOW) == VECTORS["header"]
    assert webhooks.verify(VECTORS["body"].encode("utf-8"), VECTORS["header_two"], "whsec_old_secret", now=FIXED_NOW)
    assert webhooks.verify(VECTORS["body"], VECTORS["header_two"], "whsec_new_secret", now=FIXED_NOW)
    assert sign(["whsec_new_secret", "whsec_old_secret"], VECTORS["body"], FIXED_NOW) == VECTORS["header_two"]
    flipped = VECTORS["header"][:-1] + ("1" if VECTORS["header"][-1] == "0" else "0")
    with pytest.raises(WebhookVerificationError, match="does not match"):
        webhooks.verify(VECTORS["body"], flipped, FIXED_SECRET, now=FIXED_NOW)


def test_during_a_rotation_two_signatures_and_either_secret_works() -> None:
    sig = sign(["whsec_old", "whsec_new"], BODY, NOW)
    assert webhooks.verify(BODY, sig, "whsec_new", now=NOW)
    assert webhooks.verify(BODY, sig, "whsec_old", now=NOW)
    assert webhooks.verify(BODY, sign(["whsec_new"], BODY, NOW), ["whsec_x", "whsec_new"], now=NOW)
    assert webhooks.verify(BODY, sign(["whsec_new"], BODY, NOW), ("whsec_new", "whsec_x"), now=NOW)
    # Spaces around the parts and upper-case hex are read as the same signature.
    spaced = sign(["whsec_a"], BODY, NOW).replace(",", " , ").replace("v1=", "v1 = ")
    assert webhooks.verify(BODY, spaced.upper().replace("T=", "t=").replace("V1", "v1"), "whsec_a", now=NOW)


@pytest.mark.parametrize(
    ("why", "payload", "signature"),
    [
        ("tampered body", BODY.replace("delivered", "bounced"), sign(["whsec_a"], BODY, NOW)),
        ("wrong secret", BODY, sign(["whsec_b"], BODY, NOW)),
        ("too old", BODY, sign(["whsec_a"], BODY, NOW - 301)),
        ("too far ahead", BODY, sign(["whsec_a"], BODY, NOW + 301)),
        ("no timestamp", BODY, re.sub(r"^t=\d+,", "", sign(["whsec_a"], BODY, NOW))),
        ("two timestamps", BODY, f"t={NOW}," + sign(["whsec_a"], BODY, NOW)),
        ("no v1", BODY, f"t={NOW}"),
        ("garbage", BODY, "nonsense"),
        ("a part without a name", BODY, sign(["whsec_a"], BODY, NOW) + ",=x"),
        ("empty", BODY, ""),
        ("missing", BODY, None),
        ("timestamp signed differently", BODY, sign(["whsec_a"], BODY, NOW).replace(f"t={NOW}", f"t={NOW - 1}")),
        # Signed as written, so only the timestamp's form can refuse them: int() would read each as a number.
        ("a timestamp with a sign", BODY, sign(["whsec_a"], BODY, f"+{NOW}")),
        ("a timestamp in other digits", BODY, sign(["whsec_a"], BODY, "١٧٦٥٦٠٠٠٠٠")),
        ("a timestamp with underscores", BODY, sign(["whsec_a"], BODY, "1_765_600_000")),
        ("a timestamp with a line break inside", BODY, sign(["whsec_a"], BODY, "17656\n00000")),
        ("a timestamp too long", BODY, sign(["whsec_a"], BODY, "0001765600000")),
        ("a signature that is not ASCII", BODY, f"t={NOW},v1=é"),
    ],
)
def test_refuses(why: str, payload: str, signature: str | None) -> None:
    with pytest.raises(WebhookVerificationError):
        webhooks.verify(payload, signature, "whsec_a", now=NOW)


@pytest.mark.parametrize(
    "option",
    [
        {"tolerance": math.nan},
        {"tolerance": math.inf},
        {"tolerance": -1},
        {"now": math.nan},
        {"now": math.inf},
        {"tolerance": "300"},
        {"tolerance": True},
    ],
)
def test_refuses_a_bad_option_instead_of_failing_open(option: dict[str, Any]) -> None:
    with pytest.raises(WebhookVerificationError, match="must be a finite"):
        webhooks.verify(BODY, sign(["whsec_a"], BODY, 1), "whsec_a", **{"now": NOW, **option})


def test_tolerance_is_configurable_and_at_exactly_the_limit_it_passes() -> None:
    assert webhooks.verify(BODY, sign(["whsec_a"], BODY, NOW - 300), "whsec_a", now=NOW)
    assert webhooks.verify(BODY, sign(["whsec_a"], BODY, NOW + 300), "whsec_a", now=NOW)
    assert webhooks.verify(BODY, sign(["whsec_a"], BODY, NOW - 1000), "whsec_a", now=NOW, tolerance=1000)
    with pytest.raises(WebhookVerificationError, match="tolerance"):
        webhooks.verify(BODY, sign(["whsec_a"], BODY, NOW - 1), "whsec_a", now=NOW, tolerance=0)
    assert webhooks.verify(BODY, sign(["whsec_a"], BODY, NOW), "whsec_a", now=NOW, tolerance=0)


def test_without_now_the_clock_is_used(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("ownsend.webhooks.time.time", lambda: NOW + 0.9)
    assert webhooks.verify(BODY, sign(["whsec_a"], BODY, NOW - 300), "whsec_a")
    with pytest.raises(WebhookVerificationError, match="tolerance"):
        webhooks.verify(BODY, sign(["whsec_a"], BODY, NOW - 301), "whsec_a")


def test_refuses_an_empty_secret_instead_of_verifying_with_it() -> None:
    with pytest.raises(WebhookVerificationError, match="secret"):
        webhooks.verify(BODY, sign([""], BODY, NOW), "", now=NOW)
    with pytest.raises(WebhookVerificationError, match="secret"):
        webhooks.verify(BODY, sign(["whsec_a"], BODY, NOW), [], now=NOW)
    with pytest.raises(WebhookVerificationError, match="secret"):
        webhooks.verify(BODY, sign(["whsec_a"], BODY, NOW), ["whsec_a", ""], now=NOW)


@pytest.mark.parametrize("payload", ["not json", '{"a": NaN}', b"\xff\xfe", ""])
def test_a_signed_payload_that_is_not_json_is_refused(payload: str | bytes) -> None:
    raw = payload if isinstance(payload, bytes) else payload.encode()
    sig = f"t={NOW},v1=" + hmac.new(b"whsec_a", f"{NOW}.".encode() + raw, hashlib.sha256).hexdigest()
    with pytest.raises(WebhookVerificationError, match="not JSON"):
        webhooks.verify(payload, sig, "whsec_a", now=NOW)
