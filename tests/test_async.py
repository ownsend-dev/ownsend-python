from __future__ import annotations

import asyncio
from datetime import datetime, timezone

import httpx
import pytest

import ownsend
from ownsend import AsyncOwnsend, OwnsendConfigError, OwnsendError

from .conftest import BASE, KEY, Fake, reply
from .test_client import item


def test_async_send_get_update_cancel(aclient: AsyncOwnsend, fake: Fake) -> None:
    ref = {"object": "email", "id": "em_1"}
    fake.push(
        reply(200, {"id": "em_1", "message_id": "<m@x>"}, {"Idempotent-Replayed": "true"}),
        reply(200, {**ref, "ownsend": {"recipients": []}}),
        reply(200, ref),
        reply(200, ref),
    )

    async def run() -> None:
        at = datetime(2026, 12, 20, 9, 0, tzinfo=timezone.utc)
        sent = await aclient.emails.send(
            {
                "from": "a@mail.example.com",
                "to": "b@example.org",
                "scheduled_at": at,
                "attachments": [{"filename": "a.txt", "content": b"hello"}],
            },
            idempotency_key="k",
        )
        assert sent == {"id": "em_1", "message_id": "<m@x>", "replayed": True}
        assert (await aclient.emails.get("em_1"))["id"] == "em_1"
        assert await aclient.emails.update("em/1", scheduled_at="now") == ref
        assert await aclient.emails.cancel("em_1") == ref

    asyncio.run(run())
    assert fake.body() == {
        "from": "a@mail.example.com",
        "to": "b@example.org",
        "scheduled_at": "2026-12-20T09:00:00.000Z",
        "attachments": [{"filename": "a.txt", "content": "aGVsbG8="}],
    }
    h = fake.seen[0].headers
    assert (h["authorization"], h["idempotency-key"], h["user-agent"]) == (f"Bearer {KEY}", "k", f"ownsend-python/{ownsend.__version__}")
    assert [(r.method, str(r.url), r.content) for r in fake.seen[1:]] == [
        ("GET", "https://mail.example.com/api/emails/em_1", b""),
        ("PATCH", "https://mail.example.com/api/emails/em%2F1", b'{"scheduled_at":"now"}'),
        ("POST", "https://mail.example.com/api/emails/em_1/cancel", b""),
    ]


def test_async_errors(aclient: AsyncOwnsend, fake: Fake) -> None:
    failure = httpx.ConnectError("connection refused")
    fake.push(
        reply(429, {"statusCode": 429, "name": "rate_limit_exceeded", "message": "Slow down."}, {"Retry-After": "17"}),
        failure,
        httpx.Response(200, content=b"<html>"),
    )

    async def run() -> None:
        with pytest.raises(OwnsendError) as e:
            await aclient.emails.send({"to": "a@example.org"})
        assert (e.value.status_code, e.value.name, e.value.request_id, e.value.retry_after) == (429, "rate_limit_exceeded", "req_123", 17)
        with pytest.raises(OwnsendError) as e:
            await aclient.emails.get("em_1")
        assert (e.value.status_code, e.value.name) == (None, "network_error")
        assert e.value.__cause__ is failure
        with pytest.raises(OwnsendError) as e:
            await aclient.emails.get("em_1")
        assert (e.value.status_code, e.value.name) == (200, "application_error")
        with pytest.raises(OwnsendConfigError):
            await aclient.emails.update("em_1", scheduled_at=datetime(2026, 12, 20, 9, 0))

    asyncio.run(run())
    assert len(fake.seen) == 3


def test_async_batch_and_inbound(aclient: AsyncOwnsend, fake: Fake) -> None:
    fake.push(
        reply(200, {"data": [{"id": "em_1"}], "errors": []}),
        reply(200, {"object": "list", "has_more": False, "data": []}),
        reply(200, {"object": "inbound", "id": "in_1"}),
        httpx.Response(
            200, content=b"raw", headers={"Content-Type": "message/rfc822", "Content-Disposition": 'attachment; filename="in_1.eml"'}
        ),
        httpx.Response(200, content=b"pdf", headers={"Content-Type": "application/pdf"}),
    )

    async def run() -> None:
        assert await aclient.batch.send([{"to": "a@example.org"}], validation="permissive", idempotency_key="b") == {
            "data": [{"id": "em_1"}],
            "errors": [],
        }
        assert (await aclient.inbound.list(limit=5, before="ic_9"))["object"] == "list"
        assert (await aclient.inbound.get("in_1"))["id"] == "in_1"
        raw = await aclient.inbound.raw("in_1")
        assert (raw.content, raw.content_type, raw.filename) == (b"raw", "message/rfc822", "in_1.eml")
        att = await aclient.inbound.attachment("in_1", 2)
        assert (att.content, att.content_type, att.filename) == (b"pdf", "application/pdf", None)

    asyncio.run(run())
    assert (fake.seen[0].headers["x-batch-validation"], fake.seen[0].headers["idempotency-key"], fake.seen[0].content) == (
        "permissive",
        "b",
        b'[{"to":"a@example.org"}]',
    )
    assert fake.calls() == [
        ("POST", "https://mail.example.com/api/emails/batch"),
        ("GET", "https://mail.example.com/api/inbound?limit=5&before=ic_9"),
        ("GET", "https://mail.example.com/api/inbound/in_1"),
        ("GET", "https://mail.example.com/api/inbound/in_1/raw"),
        ("GET", "https://mail.example.com/api/inbound/in_1/attachments/2"),
    ]
    assert [r.headers["accept"] for r in fake.seen[2:]] == ["application/json", "*/*", "*/*"]


def test_async_poll_walks_pages_keeps_the_cursor_and_repeats_a_message_whose_handling_stopped(aclient: AsyncOwnsend, fake: Fake) -> None:
    fake.push(
        reply(200, {"object": "list", "has_more": True, "next_after": "ic_2", "data": [item(1), item(2)]}),
        reply(200, {"object": "list", "has_more": False, "next_after": "ic_7", "data": [item(3)]}),
        reply(200, {"object": "list", "has_more": False, "next_after": "ic_9", "data": [item(8), item(9)]}),
        reply(200, {"object": "list", "has_more": True, "next_after": "ic_11", "data": [item(10), item(11)]}),
        reply(500, {"statusCode": 500, "name": "internal_error", "message": "boom"}),
        reply(200, {"object": "list", "has_more": True, "data": []}),
    )

    async def run() -> None:
        poll = aclient.inbound.poll("ic_0", limit=2)
        assert [m["id"] async for m in poll] == ["in_1", "in_2", "in_3"]
        assert poll.cursor == "ic_7"
        stopped = aclient.inbound.poll(poll.cursor)
        async for m in stopped:
            if m["id"] == "in_9":
                break
        assert stopped.cursor == "ic_8"
        failing = aclient.inbound.poll("ic_9")
        ids = []
        with pytest.raises(OwnsendError, match="boom"):
            async for m in failing:
                ids.append(m["id"])
        assert (ids, failing.cursor) == (["in_10", "in_11"], "ic_11")
        assert [m async for m in aclient.inbound.poll("ic_11")] == []

    asyncio.run(run())
    assert [dict(r.url.params) for r in fake.seen] == [
        {"limit": "2", "after": "ic_0"},
        {"limit": "2", "after": "ic_2"},
        {"limit": "100", "after": "ic_7"},
        {"limit": "100", "after": "ic_9"},
        {"limit": "100", "after": "ic_11"},
        {"limit": "100", "after": "ic_11"},
    ]


def test_async_client_closes_its_own_connections_keeps_the_callers_and_guards_the_key(fake: Fake) -> None:
    http = httpx.AsyncClient(transport=httpx.MockTransport(fake.aio), auth=("user", "pass"), follow_redirects=True, timeout=7)
    fake.push(
        reply(200, {"object": "email", "id": "em_1"}),
        httpx.Response(302, headers={"Location": "https://elsewhere.example.net/"}),
        reply(200, {"object": "email", "id": "em_1"}),
    )

    async def run() -> None:
        own = AsyncOwnsend(KEY, base_url=BASE)
        assert own._http.timeout == httpx.Timeout(30.0)
        assert KEY not in repr(own)
        await own.aclose()
        assert own._http.is_closed
        async with AsyncOwnsend(KEY, base_url=BASE, http_client=http, headers={"AUTHORIZATION": "Bearer wrong"}) as c:
            await c.emails.get("em_1")
            with pytest.raises(OwnsendError) as e:
                await c.emails.get("em_1")
            assert e.value.status_code == 302
        assert not http.is_closed
        await AsyncOwnsend(KEY, base_url=BASE, http_client=http, timeout=2).emails.get("em_1")
        await http.aclose()

    asyncio.run(run())
    assert fake.seen[0].headers.get_list("authorization") == [f"Bearer {KEY}"]
    assert len(fake.seen) == 3
    assert [r.extensions["timeout"]["read"] for r in fake.seen] == [7, 7, 2]


def test_async_needs_a_key_and_a_base_url(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("OWNSEND_API_KEY", raising=False)
    monkeypatch.delenv("OWNSEND_BASE_URL", raising=False)
    with pytest.raises(OwnsendConfigError, match="OWNSEND_API_KEY"):
        AsyncOwnsend(base_url=BASE)
    with pytest.raises(OwnsendConfigError, match="self-hosted"):
        AsyncOwnsend(KEY)
    with pytest.raises(OwnsendConfigError, match="https"):
        AsyncOwnsend(KEY, base_url="http://mail.example.com")
