"""End-to-end against a real Ownsend install. Skipped unless these are set (use a SANDBOX key, os_test_…, so nothing is
delivered): OWNSEND_E2E_BASE_URL, OWNSEND_E2E_KEY, OWNSEND_E2E_FROM (an address on a domain granted to the app),
OWNSEND_E2E_TO. Run: pytest tests/test_e2e.py"""

from __future__ import annotations

import asyncio
import os
import uuid
from collections.abc import Iterator
from datetime import datetime, timedelta, timezone

import pytest

from ownsend import AsyncOwnsend, Ownsend, OwnsendError, SendEmailParams

BASE = os.environ.get("OWNSEND_E2E_BASE_URL", "")
KEY = os.environ.get("OWNSEND_E2E_KEY", "")
FROM = os.environ.get("OWNSEND_E2E_FROM", "")
TO = os.environ.get("OWNSEND_E2E_TO", "")

pytestmark = pytest.mark.skipif(
    not (BASE and KEY and FROM and TO), reason="set OWNSEND_E2E_BASE_URL, OWNSEND_E2E_KEY, OWNSEND_E2E_FROM and OWNSEND_E2E_TO"
)


def email(subject: str = "ownsend-python e2e") -> SendEmailParams:
    return {
        "from": FROM,
        "to": TO,
        "subject": f"{subject} {datetime.now(timezone.utc).isoformat()}",
        "text": "Sent by the SDK's end-to-end test.",
    }


@pytest.fixture
def client() -> Iterator[Ownsend]:
    with Ownsend(KEY, base_url=BASE) as c:
        yield c


def test_send_get_and_an_idempotent_replay(client: Ownsend) -> None:
    key = f"e2e-{uuid.uuid4()}"
    e = email()
    e["attachments"] = [{"filename": "note.txt", "content": b"hello", "content_type": "text/plain"}]
    sent = client.emails.send(e, idempotency_key=key)
    assert sent["id"].startswith("em_") and "replayed" not in sent
    again = client.emails.send(e, idempotency_key=key)
    assert (again["id"], again.get("replayed")) == (sent["id"], True)
    got = client.emails.get(sent["id"])
    assert (got["object"], got["id"], got["from"], got["to"]) == ("email", sent["id"], FROM, [TO])
    assert got["ownsend"]["recipients"][0]["address"] == TO
    with pytest.raises(OwnsendError) as err:
        client.emails.send({**e, "subject": "another email under the same key"}, idempotency_key=key)
    assert (err.value.status_code, err.value.name) == (409, "invalid_idempotent_request")
    assert err.value.request_id


def test_schedule_reschedule_cancel(client: Ownsend) -> None:
    sent = client.emails.send({**email(), "scheduled_at": "in 1 hour"})
    assert client.emails.get(sent["id"])["last_event"] == "scheduled"
    assert client.emails.update(sent["id"], scheduled_at="in 2 hours") == {"object": "email", "id": sent["id"]}
    client.emails.update(sent["id"], scheduled_at=datetime.now(timezone.utc) + timedelta(hours=3))
    assert client.emails.cancel(sent["id"]) == {"object": "email", "id": sent["id"]}
    assert client.emails.get(sent["id"])["last_event"] == "canceled"
    with pytest.raises(OwnsendError) as err:
        client.emails.update(sent["id"], scheduled_at="in 1 hour")
    assert (err.value.status_code, err.value.name) == (422, "validation_error")


def test_batch_strict_and_permissive(client: Ownsend) -> None:
    assert len(client.batch.send([email(), email()])["data"]) == 2
    bad = email()
    bad["from"] = "nobody@invalid.example"
    with pytest.raises(OwnsendError):
        client.batch.send([email(), bad])
    result = client.batch.send([email(), bad], validation="permissive")
    assert len(result["data"]) == 1
    assert result["errors"][0]["index"] == 1


def test_inbound_list_and_poll_answer(client: Ownsend) -> None:
    page = client.inbound.list(limit=5)
    assert page["object"] == "list"
    poll = client.inbound.poll("ic_0", limit=5)
    seen = 0
    for message in poll:
        assert message["object"] == "inbound"
        seen += 1
        if seen == 7:
            break
    # Whatever the list shows, the poll from the start finds too.
    assert seen >= min(len(page["data"]), 7)
    assert poll.cursor.startswith("ic_")


def test_errors_carry_the_name_and_the_request_id(client: Ownsend) -> None:
    with pytest.raises(OwnsendError) as err:
        client.emails.get("em_does_not_exist")
    assert (err.value.status_code, err.value.name) == (404, "not_found")
    assert err.value.request_id
    with Ownsend("os_live_00000000_" + "x" * 43, base_url=BASE) as bad, pytest.raises(OwnsendError) as err:
        bad.emails.get("em_x")
    assert err.value.name == "invalid_api_key"


def test_the_asyncio_client() -> None:
    async def run() -> None:
        async with AsyncOwnsend(KEY, base_url=BASE) as c:
            sent = await c.emails.send({**email("ownsend-python e2e asyncio"), "scheduled_at": "in 1 hour"})
            assert (await c.emails.get(sent["id"]))["last_event"] == "scheduled"
            await c.emails.cancel(sent["id"])
            assert (await c.inbound.list(limit=1))["object"] == "list"
            async for message in c.inbound.poll("ic_0", limit=2):
                assert message["object"] == "inbound"
                break

    asyncio.run(run())
