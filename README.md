# ownsend

The official Python client for [Ownsend](https://ownsend.dev), the self-hosted, Resend-compatible transactional email API that runs on your own Cloudflare account.

- Send, read, reschedule and cancel emails; send batches; send templates.
- Read the inbound mail routed to your app, or poll for new mail after a cursor.
- Verify webhook signatures.
- A blocking client and an asyncio one, with the same methods. Typed (`py.typed`).
- Python 3.10 or later. One dependency: [httpx](https://www.python-httpx.org).

API reference: <https://ownsend.dev/api/>

## Install

```sh
pip install ownsend
```

## Quick start

Every Ownsend install is its own server, so there is no default base URL: give the client your install's address and an app key from the dashboard (the app's Keys tab).

```python
from ownsend import Ownsend

client = Ownsend("os_live_…", base_url="https://mail.example.com")

sent = client.emails.send(
    {
        "from": "Shop <noreply@mail.example.com>",
        "to": "ann@example.org",
        "subject": "Your receipt",
        "html": "<p>Thanks for your order.</p>",
        "text": "Thanks for your order.",
    },
    idempotency_key="order-4821-receipt",
)
print(sent["id"])
```

This version needs Ownsend 0.1.36 or later: that release renamed the response header `request_id` is read from, and the `ownsend` object of an email (`courier` before). On an older install both come back empty.

Without arguments the client reads `OWNSEND_API_KEY` and `OWNSEND_BASE_URL`. The base URL may be given with or without `/api`.

A call returns the API's answer as a dict, typed with the `TypedDict`s in `ownsend.types`. It raises `OwnsendError` when the API refuses the request, something else answers, or nothing answers; and `OwnsendConfigError` for a mistake in your code (no key, no base URL, an http base URL that is not localhost).

### asyncio

`AsyncOwnsend` has the same methods, awaited:

```python
import asyncio
from ownsend import AsyncOwnsend


async def main() -> None:
    async with AsyncOwnsend("os_live_…", base_url="https://mail.example.com") as client:
        sent = await client.emails.send({"from": "noreply@mail.example.com", "to": "ann@example.org", "subject": "Hi", "text": "Hi"})
        print(sent["id"])


asyncio.run(main())
```

### Timeouts and your own HTTP client

Each step of a request (connecting, sending, waiting for the answer) times out after 30 seconds (`timeout=` to change it). To set proxies or certificates, pass your own `httpx.Client` (or `httpx.AsyncClient`) as `http_client=`; you then close it yourself. The blocking client is also a context manager (`with Ownsend(…) as client:`), which closes its connections on the way out.

## Coming from Resend

Ownsend speaks the part of Resend's API that transactional sending uses, and this SDK takes the same dicts as Resend's Python SDK for it:

```python
# import resend
# resend.api_key = "re_…"
# resend.Emails.send(params)
from ownsend import Ownsend

client = Ownsend("os_live_…", base_url="https://mail.example.com")

client.emails.send(params)  # resend.Emails.send(params)
client.emails.get(id)  # resend.Emails.get(id)
client.emails.update(id, scheduled_at=when)  # resend.Emails.update({"id": id, "scheduled_at": when})
client.emails.cancel(id)  # resend.Emails.cancel(id)
client.batch.send([params, params])  # resend.Batch.send([params, params])
```

What differs:

- A client object holds the key and the base URL; there is no module-level `api_key`.
- The idempotency key is the keyword argument `idempotency_key`, and a batch's validation mode is `validation="permissive"`.
- One reply-to address; unknown fields are refused by the server rather than ignored.
- A replayed send says `replayed: True` in its answer.
- Webhooks are signed with `Ownsend-Signature`, not Svix: use `ownsend.webhooks.verify`, shown below.
- Only emails, batches and inbound: no domains, audiences, contacts or broadcasts endpoints.

The API's [compatibility notes](https://ownsend.dev/api/#compat) list the rest.

## Emails

```python
# Send. Attachment content may be base64 text or bytes; path is an https URL Ownsend fetches.
client.emails.send(
    {
        "from": "Shop <noreply@mail.example.com>",
        "to": ["ann@example.org"],
        "cc": "bo@example.org",
        "reply_to": "support@example.com",
        "subject": "Your invoice",
        "text": "Attached.",
        "headers": {"X-Order": "4821"},
        "tags": [{"name": "order", "value": "4821"}],
        "attachments": [
            {"filename": "invoice.pdf", "content": pdf_bytes, "content_type": "application/pdf"},
            {"filename": "logo.png", "path": "https://cdn.example.com/logo.png", "content_id": "logo"},
        ],
    }
)

# A published template, by id or alias.
client.emails.send({"to": "ann@example.org", "template": {"id": "order-confirmation", "variables": {"PRODUCT": "Desk lamp", "PRICE": 49}}})

# Read one email, with per-recipient status in email["ownsend"]["recipients"].
email = client.emails.get("em_…")

# Scheduled sends: ISO 8601, a datetime with a timezone, or words ("in 10 min", "tomorrow at 9am ET"), up to 30 days ahead.
later = client.emails.send({"from": sender, "to": to, "subject": subject, "text": text, "scheduled_at": "tomorrow at 9am ET"})
client.emails.update(later["id"], scheduled_at="in 2 hours")
client.emails.cancel(later["id"])
```

A send answers `{"id": …, "message_id": …}` (`{"id": …}` alone for a scheduled send). Two special cases:

- `"status": "unknown"` (HTTP 202): Cloudflare's answer was missing or unreadable (no answer within 15 seconds, a Cloudflare error, a broken response). The outcome settles later, by webhook and in `emails.get`. Do not resend without the same idempotency key.
- `"replayed": True`: the same idempotency key was sent before, and this is Ownsend's answer for that first request; nothing was sent again. A first answer of `"status": "unknown"` is replayed as the email's state now, so the replay may be an answer or an error.

A `datetime` given as `scheduled_at` must carry a timezone; one without raises `OwnsendConfigError`, because the SDK cannot know which time you meant.

## Batch

```python
result = client.batch.send(
    [
        {"from": "Shop <noreply@mail.example.com>", "to": "ann@example.org", "subject": "Receipt", "text": "Thanks"},
        {"from": "Shop <noreply@mail.example.com>", "to": "bo@example.org", "subject": "Receipt", "text": "Thanks"},
    ],
    validation="permissive",
    idempotency_key="receipts-2026-12-13",
)

# result["data"]: ids of the emails sent, in request order. result["errors"]: [{"index": …, "message": …}] for the refused ones.
```

Up to 100 emails, without attachments. `strict` (the default) refuses the whole batch if any email is invalid.

## Errors

```python
import time
from ownsend import ErrorNames, OwnsendError

try:
    client.emails.send(email)
except OwnsendError as e:
    if e.name in (ErrorNames.RATE_LIMIT_EXCEEDED, ErrorNames.PROVIDER_QUOTA_EXCEEDED):
        time.sleep(e.retry_after or 1)  # seconds
    elif e.name == ErrorNames.FORBIDDEN_SENDER:
        ...  # the from domain is not granted to this app
    print(e.status_code, e.name, e.message, e.request_id)
```

`e.name` is one of the API's names (listed in `ErrorNames`), or `application_error` when the answer was not Ownsend's (a wrong base URL, a proxy), or `network_error` when no answer came back; `e.status_code` is then `None`. Quote `request_id` when reporting a problem.

## Idempotency and retries

The SDK does not retry on its own, because resending an email without an idempotency key could deliver it twice. Pass `idempotency_key` (1 to 256 characters, remembered for 24 hours) and retry yourself on `network_error`, a 429 (after `retry_after`) or a 5xx: a retry of a request Ownsend already took is answered with `replayed: True` and sends nothing again.

## Inbound

```python
page = client.inbound.list(limit=20)  # newest first
message = client.inbound.get("in_…")  # the whole parsed message
eml = client.inbound.raw("in_…")  # eml.content: bytes of the original message
file = client.inbound.attachment("in_…", 0)  # file.content, file.content_type, file.filename

# Polling without a webhook. Keep the cursor between runs.
poll = client.inbound.poll(saved_cursor or "ic_0")
for summary in poll:
    handle(summary)
saved_cursor = poll.cursor
```

The cursor moves past a message when the loop asks for the next one. A message whose handling raised, or after which you `break`, comes again on the next run: at least once, never skipped. Make `handle` safe to repeat (dedupe on the message id). With `AsyncOwnsend`, write `async for summary in poll:`.

## Webhooks

Ownsend signs each delivery with `Ownsend-Signature`. Verify it against the raw body, before parsing. (The header has this name since Ownsend 0.1.36; before, it was `Courier-Signature`.)

```python
# Flask
import os
from flask import Flask, request
from ownsend import WebhookVerificationError, webhooks

app = Flask(__name__)


@app.post("/webhooks/ownsend")
def ownsend_webhook():
    try:
        event = webhooks.verify(
            request.get_data(),  # bytes or str: the raw body
            request.headers.get("Ownsend-Signature"),
            os.environ["OWNSEND_WEBHOOK_SECRET"],  # whsec_…
        )
    except WebhookVerificationError:
        return "", 400
    if event["type"] == "email.bounced":
        ...  # event["data"]["recipient"]["address"]
    return "", 200
```

`webhooks.verify` needs no client and no API key. In FastAPI or Starlette, pass `await request.body()`; in Django, `request.body`. During a secret rotation both secrets work: pass `[old_secret, new_secret]`. The default timestamp tolerance is 300 seconds (`tolerance=` to change it). Dedupe email and inbound events on `event["id"]`: retries carry the same id. Alert events (from the owner's alert webhook) have no id.

## Keys

`os_live_…` keys send for real; `os_test_…` (sandbox) keys go through every check and are recorded, but nothing is delivered and nothing is charged to the daily budget, which is what you want in CI. Keys created before Ownsend 0.1.35 start with `cr_live_` / `cr_test_` and keep working.

## License

MIT

## Releasing (maintainers)

Bump `__version__` in src/ownsend/_version.py, commit, then push a tag `v<version>`. The release workflow runs the tests, builds the wheel and the source archive, publishes them to PyPI through trusted publishing (no token in the repository) and makes a GitHub release. Never upload by hand.
