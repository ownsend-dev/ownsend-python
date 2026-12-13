from __future__ import annotations

from datetime import datetime, timedelta, timezone

import httpx
import pytest

import ownsend
from ownsend import ErrorNames, Ownsend, OwnsendConfigError, OwnsendError, SendEmailParams, normalize_base_url

from .conftest import BASE, KEY, Fake, reply


@pytest.mark.parametrize(
    ("given", "out"),
    [
        ("https://mail.example.com", "https://mail.example.com/api"),
        ("https://mail.example.com/", "https://mail.example.com/api"),
        ("https://mail.example.com/api", "https://mail.example.com/api"),
        ("https://mail.example.com/api/", "https://mail.example.com/api"),
        ("https://mail.example.com:8443", "https://mail.example.com:8443/api"),
        ("https://mail.example.com:443/", "https://mail.example.com/api"),
        ("https://MAIL.example.com/Mail/api//", "https://mail.example.com/Mail/api"),
        (" https://mail.example.com ", "https://mail.example.com/api"),
        ("https://user:secret@mail.example.com", "https://mail.example.com/api"),
        ("http://localhost:8787", "http://localhost:8787/api"),
        ("http://127.0.0.1:8787/api", "http://127.0.0.1:8787/api"),
        ("http://[::1]:8787", "http://[::1]:8787/api"),
        ("http://app.localhost:80", "http://app.localhost/api"),
        ("https://mail.example.com/sub/..", "https://mail.example.com/api"),
        ("https://mail.example.com/a/./b/../api/", "https://mail.example.com/a/api"),
        ("https://mail.example.com/../..", "https://mail.example.com/api"),
    ],
)
def test_normalises_the_base_url(given: str, out: str) -> None:
    assert normalize_base_url(given) == out


@pytest.mark.parametrize(
    "given",
    [
        "http://mail.example.com",
        "http://localhost.example.com",
        "ftp://x.example.com",
        "not a url",
        "mail.example.com",
        "https://",
        "https://x.example.com/api?x=1",
        "https://x.example.com/#f",
        "https://x.example.com:port",
        "",
    ],
)
def test_refuses_a_base_url(given: str) -> None:
    with pytest.raises(OwnsendConfigError):
        normalize_base_url(given)


def test_needs_a_key_and_a_base_url_from_arguments_or_the_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("OWNSEND_API_KEY", raising=False)
    monkeypatch.delenv("OWNSEND_BASE_URL", raising=False)
    with pytest.raises(OwnsendConfigError, match="OWNSEND_API_KEY"):
        Ownsend(base_url="https://a.example.com")
    with pytest.raises(OwnsendConfigError, match="self-hosted"):
        Ownsend(KEY)
    monkeypatch.setenv("OWNSEND_API_KEY", "")
    with pytest.raises(OwnsendConfigError, match="OWNSEND_API_KEY"):
        Ownsend(base_url="https://a.example.com")
    monkeypatch.setenv("OWNSEND_API_KEY", KEY)
    monkeypatch.setenv("OWNSEND_BASE_URL", "https://env.example.com")
    with Ownsend() as c:
        assert c.base_url == "https://env.example.com/api"
    with Ownsend(base_url="https://arg.example.com/") as c:
        assert c.base_url == "https://arg.example.com/api"


def test_the_key_is_not_in_the_repr(client: Ownsend) -> None:
    assert KEY not in repr(client) and "mail.example.com" in repr(client)


def test_a_key_copied_with_a_line_break_is_trimmed_and_one_that_cannot_be_a_key_is_refused_without_quoting_it(fake: Fake) -> None:
    c = Ownsend(f"  {KEY}\r\n", base_url=BASE, http_client=httpx.Client(transport=httpx.MockTransport(fake)))
    fake.push(reply(200, {"object": "email", "id": "em_1"}))
    c.emails.get("em_1")
    assert fake.seen[0].headers["authorization"] == f"Bearer {KEY}"
    for bad in (f"{KEY[:20]}\n{KEY[20:]}", f"{KEY[:20]} {KEY[20:]}", f"{KEY}é", f"{KEY}\x00"):
        with pytest.raises(OwnsendConfigError) as e:
            Ownsend(bad, base_url=BASE)
        assert KEY[:20] not in str(e.value) and "copied" in str(e.value)
    with pytest.raises(OwnsendConfigError, match="Missing API key"):
        Ownsend(" \n", base_url=BASE)


def test_extra_headers_in_any_case_cannot_replace_or_double_the_key(fake: Fake) -> None:
    http = httpx.Client(transport=httpx.MockTransport(fake), auth=("user", "pass"), headers={"Authorization": "Bearer from-client"})
    c = Ownsend(KEY, base_url=BASE, http_client=http, headers={"authorization": "Bearer wrong", "ACCEPT": "text/html", "X-Trace": "1"})
    fake.push(reply(200, {"object": "email", "id": "em_1"}))
    c.emails.get("em_1")
    h = fake.seen[0].headers
    assert h.get_list("authorization") == [f"Bearer {KEY}"]
    assert h.get_list("accept") == ["application/json"]
    assert h["x-trace"] == "1"
    assert h["user-agent"] == f"ownsend-python/{ownsend.__version__}"
    assert "content-type" not in h
    assert fake.seen[0].content == b""


def test_a_redirect_is_not_followed_even_when_the_callers_client_follows_them(fake: Fake) -> None:
    http = httpx.Client(transport=httpx.MockTransport(fake), follow_redirects=True)
    c = Ownsend(KEY, base_url=BASE, http_client=http)
    fake.push(httpx.Response(302, headers={"Location": "https://elsewhere.example.net/api/emails/em_1"}))
    with pytest.raises(OwnsendError) as e:
        c.emails.get("em_1")
    assert (e.value.status_code, e.value.name) == (302, ErrorNames.APPLICATION_ERROR)
    assert len(fake.seen) == 1


def test_timeout_is_30_seconds_and_the_callers_client_keeps_its_own_unless_one_is_given(fake: Fake) -> None:
    with Ownsend(KEY, base_url=BASE) as own:
        assert own._http.timeout == httpx.Timeout(30.0)
    with Ownsend(KEY, base_url=BASE, timeout=5) as own:
        assert own._http.timeout == httpx.Timeout(5)
    http = httpx.Client(transport=httpx.MockTransport(fake), timeout=7)
    fake.push(reply(200, {"object": "email", "id": "em_1"}), reply(200, {"object": "email", "id": "em_1"}))
    Ownsend(KEY, base_url=BASE, http_client=http).emails.get("em_1")
    Ownsend(KEY, base_url=BASE, http_client=http, timeout=2).emails.get("em_1")
    assert [r.extensions["timeout"]["read"] for r in fake.seen] == [7, 2]


def test_close_closes_its_own_connections_and_leaves_the_callers_client_open(fake: Fake) -> None:
    own = Ownsend(KEY, base_url=BASE)
    own.close()
    assert own._http.is_closed
    http = httpx.Client(transport=httpx.MockTransport(fake))
    with Ownsend(KEY, base_url=BASE, http_client=http):
        pass
    assert not http.is_closed


# ----------------------------------------------------------------------------------------------------------------------
# emails


def test_send_bytes_become_base64_a_datetime_becomes_utc_and_the_idempotency_key_is_a_header(client: Ownsend, fake: Fake) -> None:
    fake.push(reply(200, {"id": "em_1", "message_id": "<m@x>"}))
    at = datetime(2026, 12, 20, 10, 0, 0, tzinfo=timezone(timedelta(hours=1)))
    r = client.emails.send(
        {
            "from": "Shop <noreply@mail.example.com>",
            "to": "ann@example.org",
            "cc": ["c@example.org"],
            "reply_to": "help@example.com",
            "subject": "Reçu — café",
            "html": "<p>Hi</p>",
            "text": "Hi",
            "headers": {"X-Order": "1"},
            "tags": [{"name": "order", "value": "1"}],
            "scheduled_at": at,
            "attachments": [
                {"filename": "a.txt", "content": b"hello", "content_type": "text/plain"},
                {"filename": "logo.png", "path": "https://cdn.example.com/logo.png", "content_id": "logo"},
                {"filename": "b.bin", "content": "AAEC", "content_type": "application/octet-stream"},
                {"filename": "c.bin", "content": bytearray([255, 0, 1])},
                {"filename": "d.bin", "content": memoryview(b"\xff\x00\x01")},
                {"filename": "e.bin", "content": [255, 0, 1]},
                {"filename": "f.bin", "content": range(3)},
            ],
        },
        idempotency_key="order-1",
    )
    assert r == {"id": "em_1", "message_id": "<m@x>"}
    assert fake.calls() == [("POST", "https://mail.example.com/api/emails")]
    assert fake.seen[0].headers["content-type"] == "application/json"
    assert fake.seen[0].headers["idempotency-key"] == "order-1"
    assert "Reçu — café".encode() in fake.seen[0].content
    assert fake.body() == {
        "from": "Shop <noreply@mail.example.com>",
        "to": "ann@example.org",
        "cc": ["c@example.org"],
        "reply_to": "help@example.com",
        "subject": "Reçu — café",
        "html": "<p>Hi</p>",
        "text": "Hi",
        "headers": {"X-Order": "1"},
        "tags": [{"name": "order", "value": "1"}],
        "scheduled_at": "2026-12-20T09:00:00.000Z",
        "attachments": [
            {"filename": "a.txt", "content": "aGVsbG8=", "content_type": "text/plain"},
            {"filename": "logo.png", "path": "https://cdn.example.com/logo.png", "content_id": "logo"},
            {"filename": "b.bin", "content": "AAEC", "content_type": "application/octet-stream"},
            {"filename": "c.bin", "content": "/wAB"},
            {"filename": "d.bin", "content": "/wAB"},
            {"filename": "e.bin", "content": "/wAB"},
            {"filename": "f.bin", "content": "AAEC"},
        ],
    }


def test_send_does_not_change_the_callers_dict(client: Ownsend, fake: Fake) -> None:
    fake.push(reply(200, {"id": "em_1"}))
    at = datetime(2026, 12, 20, 9, 0, tzinfo=timezone.utc)
    email: SendEmailParams = {"to": "a@example.org", "scheduled_at": at, "attachments": [{"filename": "a.txt", "content": b"hello"}]}
    client.emails.send(email)
    assert email == {"to": "a@example.org", "scheduled_at": at, "attachments": [{"filename": "a.txt", "content": b"hello"}]}


def test_a_datetime_without_a_timezone_is_refused_before_anything_is_sent(client: Ownsend, fake: Fake) -> None:
    with pytest.raises(OwnsendConfigError, match="timezone"):
        client.emails.send({"to": "a@example.org", "scheduled_at": datetime(2026, 12, 20, 9, 0)})
    with pytest.raises(OwnsendConfigError, match="timezone"):
        client.emails.update("em_1", scheduled_at=datetime(2026, 12, 20, 9, 0))
    with pytest.raises(OwnsendConfigError, match="timezone"):
        client.batch.send([{"to": "a@example.org", "scheduled_at": datetime(2026, 12, 20, 9, 0)}])
    assert fake.seen == []


def test_send_unknown_keys_reach_the_server_so_it_can_name_them(client: Ownsend, fake: Fake) -> None:
    fake.push(reply(422, {"statusCode": 422, "name": "validation_error", "message": "attachments[0].disposition is not a field"}))
    email: dict[str, object] = {
        "to": "a@example.org",
        "colour": "red",
        "attachments": [{"filename": "a.txt", "content": "AA==", "disposition": "inline"}],
    }
    with pytest.raises(OwnsendError, match="disposition"):
        client.emails.send(email)  # type: ignore[arg-type]
    assert fake.body() == {
        "to": "a@example.org",
        "colour": "red",
        "attachments": [{"filename": "a.txt", "content": "AA==", "disposition": "inline"}],
    }


def test_send_no_idempotency_header_unless_asked_and_a_template_goes_as_is(client: Ownsend, fake: Fake) -> None:
    fake.push(reply(200, {"id": "em_2", "message_id": "<m@x>"}))
    client.emails.send(
        {"to": ["a@example.org"], "scheduled_at": "in 10 min", "template": {"id": "welcome", "variables": {"NAME": "Ann", "N": 3}}}
    )
    assert fake.body() == {
        "to": ["a@example.org"],
        "scheduled_at": "in 10 min",
        "template": {"id": "welcome", "variables": {"NAME": "Ann", "N": 3}},
    }
    assert "idempotency-key" not in fake.seen[0].headers


def test_send_a_202_is_an_answer_with_status_unknown_and_a_replay_says_so(client: Ownsend, fake: Fake) -> None:
    fake.push(reply(202, {"id": "em_3", "status": "unknown"}))
    assert client.emails.send({"to": "a@example.org"}) == {"id": "em_3", "status": "unknown"}
    fake.push(reply(200, {"id": "em_1", "message_id": "<m@x>"}, {"Idempotent-Replayed": "true"}))
    assert client.emails.send({"to": "a@example.org"}, idempotency_key="k") == {"id": "em_1", "message_id": "<m@x>", "replayed": True}
    fake.push(reply(200, {"id": "em_1"}, {"Idempotent-Replayed": "false"}))
    assert client.emails.send({"to": "a@example.org"}, idempotency_key="k") == {"id": "em_1"}


def test_get_update_and_cancel_hit_their_routes_and_ids_are_path_escaped(client: Ownsend, fake: Fake) -> None:
    ref = {"object": "email", "id": "em_1"}
    fake.push(reply(200, {**ref, "ownsend": {"recipients": []}}), reply(200, ref), reply(200, ref), reply(200, ref))
    assert client.emails.get("em_1")["id"] == "em_1"
    assert client.emails.update("em_1", scheduled_at="in 2 hours") == ref
    client.emails.update("em_1", scheduled_at=datetime(2026, 12, 20, 10, 0, tzinfo=timezone.utc))
    assert client.emails.cancel("em/../x?y#z") == ref
    assert [(r.method, str(r.url), r.content) for r in fake.seen] == [
        ("GET", "https://mail.example.com/api/emails/em_1", b""),
        ("PATCH", "https://mail.example.com/api/emails/em_1", b'{"scheduled_at":"in 2 hours"}'),
        ("PATCH", "https://mail.example.com/api/emails/em_1", b'{"scheduled_at":"2026-12-20T10:00:00.000Z"}'),
        ("POST", "https://mail.example.com/api/emails/em%2F..%2Fx%3Fy%23z/cancel", b""),
    ]


# ----------------------------------------------------------------------------------------------------------------------
# errors


def test_decodes_ownsends_error_with_the_request_id_and_retry_after(client: Ownsend, fake: Fake) -> None:
    fake.push(reply(429, {"statusCode": 429, "name": "rate_limit_exceeded", "message": "Slow down."}, {"Retry-After": "17"}))
    with pytest.raises(OwnsendError) as e:
        client.emails.send({"to": "a@example.org"})
    err = e.value
    assert (err.status_code, err.name, err.message, err.request_id, err.retry_after, err.details) == (
        429,
        ErrorNames.RATE_LIMIT_EXCEEDED,
        "Slow down.",
        "req_123",
        17,
        None,
    )
    assert str(err) == "rate_limit_exceeded: Slow down."
    assert "req_123" in repr(err)


def test_keeps_details_and_falls_back_to_the_http_status_and_the_name(client: Ownsend, fake: Fake) -> None:
    fake.push(reply(422, {"statusCode": 422, "name": "validation_error", "message": "to is required", "details": {"field": "to"}}))
    with pytest.raises(OwnsendError) as e:
        client.emails.send({"to": []})
    assert (e.value.name, e.value.details) == ("validation_error", {"field": "to"})
    fake.push(httpx.Response(404, json={"name": "not_found"}))
    with pytest.raises(OwnsendError) as e:
        client.emails.get("em_x")
    assert (e.value.status_code, e.value.name, e.value.message, e.value.request_id) == (404, "not_found", "not_found", None)


def test_an_error_that_is_not_ownsends_is_application_error_and_no_answer_is_network_error(client: Ownsend, fake: Fake) -> None:
    fake.push(httpx.Response(502, content=b"<html>Bad gateway</html>"))
    with pytest.raises(OwnsendError, match="502 Bad Gateway") as e:
        client.emails.get("em_1")
    assert (e.value.status_code, e.value.name) == (502, "application_error")
    fake.push(httpx.Response(500, json=["not", "an", "error"]), httpx.Response(500, json={"name": 5}))
    for _ in range(2):
        with pytest.raises(OwnsendError) as e:
            client.emails.get("em_1")
        assert (e.value.status_code, e.value.name) == (500, "application_error")
    for failure in (httpx.ConnectError("connection refused"), httpx.ReadTimeout("timed out")):
        fake.push(failure)
        with pytest.raises(OwnsendError) as e:
            client.emails.get("em_1")
        assert (e.value.status_code, e.value.name, e.value.message) == (None, "network_error", str(failure))
        assert e.value.__cause__ is failure


def test_a_200_that_is_not_json_is_application_error_not_a_crash(client: Ownsend, fake: Fake) -> None:
    fake.push(httpx.Response(200, content=b"<html></html>", headers={"Content-Type": "text/html", "X-Ownsend-Request-Id": "req_9"}))
    with pytest.raises(OwnsendError, match="text/html") as e:
        client.emails.get("em_1")
    assert (e.value.status_code, e.value.name, e.value.request_id) == (200, "application_error", "req_9")
    # Not UTF-8, a number JSON does not have, nothing at all, and JSON that is not an object.
    for body in (b"\xff\xfe", b'{"id":NaN}', b"", b"null", b'["em_1"]'):
        fake.push(httpx.Response(200, content=body), httpx.Response(200, content=body))
        with pytest.raises(OwnsendError) as e:
            client.emails.get("em_1")
        assert (e.value.status_code, e.value.name) == (200, "application_error")
        with pytest.raises(OwnsendError) as e:
            client.emails.send({"to": "a@example.org"})
        assert (e.value.status_code, e.value.name) == (200, "application_error")


def test_an_http_date_retry_after_is_not_mistaken_for_seconds(client: Ownsend, fake: Fake) -> None:
    fake.push(
        reply(503, {"statusCode": 503, "name": "sending_disabled", "message": "Off."}, {"Retry-After": "Wed, 21 Oct 2026 07:28:00 GMT"})
    )
    with pytest.raises(OwnsendError) as e:
        client.emails.send({"to": "a@example.org"})
    assert (e.value.name, e.value.retry_after) == ("sending_disabled", None)
    fake.push(httpx.Response(503, content=b"busy", headers={"Retry-After": " 30 "}))
    with pytest.raises(OwnsendError) as e:
        client.emails.send({"to": "a@example.org"})
    assert (e.value.name, e.value.retry_after) == ("application_error", 30)
    for odd in ("1.5", "12abc", "-3", "", "9" * 5000):
        fake.push(httpx.Response(503, content=b"busy", headers={"Retry-After": odd}))
        with pytest.raises(OwnsendError) as e:
            client.emails.send({"to": "a@example.org"})
        assert (e.value.name, e.value.retry_after) == ("application_error", None)


# ----------------------------------------------------------------------------------------------------------------------
# batch


def test_batch_posts_the_list_with_validation_mode_and_idempotency_key(client: Ownsend, fake: Fake) -> None:
    fake.push(reply(200, {"data": [{"id": "em_1"}], "errors": [{"index": 1, "message": "emails[1]: to is required"}]}))
    emails: list[ownsend.BatchEmail] = [
        {"from": "a@mail.example.com", "to": "x@example.org", "subject": "s", "text": "t", "reply_to": "r@example.com"},
        {
            "from": "a@mail.example.com",
            "to": [],
            "subject": "s",
            "text": "t",
            "scheduled_at": datetime(2026, 12, 20, 9, 0, tzinfo=timezone.utc),
        },
    ]
    r = client.batch.send(emails, validation="permissive", idempotency_key="b-1")
    assert r == {"data": [{"id": "em_1"}], "errors": [{"index": 1, "message": "emails[1]: to is required"}]}
    assert fake.calls() == [("POST", "https://mail.example.com/api/emails/batch")]
    assert fake.seen[0].headers["x-batch-validation"] == "permissive"
    assert fake.seen[0].headers["idempotency-key"] == "b-1"
    assert fake.body() == [
        {"from": "a@mail.example.com", "to": "x@example.org", "subject": "s", "text": "t", "reply_to": "r@example.com"},
        {"from": "a@mail.example.com", "to": [], "subject": "s", "text": "t", "scheduled_at": "2026-12-20T09:00:00.000Z"},
    ]
    fake.push(reply(200, {"data": []}))
    client.batch.send([])
    assert "x-batch-validation" not in fake.seen[1].headers and "idempotency-key" not in fake.seen[1].headers
    assert fake.seen[1].content == b"[]"


# ----------------------------------------------------------------------------------------------------------------------
# inbound


def test_inbound_lists_with_the_query_it_was_given_and_reads_a_message_its_raw_form_and_an_attachment(client: Ownsend, fake: Fake) -> None:
    empty = {"object": "list", "has_more": False, "data": []}
    fake.push(
        reply(200, empty),
        reply(200, empty),
        reply(200, empty),
        reply(200, {"object": "inbound", "id": "in_1"}),
        httpx.Response(
            200,
            content=bytes([1, 2, 3]),
            headers={"Content-Type": "message/rfc822", "Content-Disposition": 'attachment; filename="in_1.eml"'},
        ),
        httpx.Response(
            200,
            content=bytes([9]),
            headers={
                "Content-Type": "application/pdf",
                "Content-Disposition": "attachment; filename=\"x.pdf\"; filename*=UTF-8''r%C3%A9sum%C3%A9.pdf",
            },
        ),
    )
    client.inbound.list()
    client.inbound.list(limit=50, after="ic_0")
    client.inbound.list(before="ic_9")
    assert client.inbound.get("in_1")["id"] == "in_1"
    raw = client.inbound.raw("in_1")
    assert (raw.content, raw.content_type, raw.filename) == (bytes([1, 2, 3]), "message/rfc822", "in_1.eml")
    att = client.inbound.attachment("in_1", 0)
    assert (att.content, att.content_type, att.filename) == (bytes([9]), "application/pdf", "résumé.pdf")
    assert fake.calls() == [
        ("GET", "https://mail.example.com/api/inbound"),
        ("GET", "https://mail.example.com/api/inbound?limit=50&after=ic_0"),
        ("GET", "https://mail.example.com/api/inbound?before=ic_9"),
        ("GET", "https://mail.example.com/api/inbound/in_1"),
        ("GET", "https://mail.example.com/api/inbound/in_1/raw"),
        ("GET", "https://mail.example.com/api/inbound/in_1/attachments/0"),
    ]
    assert [r.headers["accept"] for r in fake.seen[3:]] == ["application/json", "*/*", "*/*"]


@pytest.mark.parametrize(
    ("header", "name"),
    [
        (None, None),
        ("attachment", None),
        ("attachment; filename=plain.txt", "plain.txt"),
        ('attachment; filename="a \\"quoted\\" name.txt"', 'a "quoted" name.txt'),
        ("attachment; filename=\"fallback.txt\"; filename*=UTF-8''bad%FFbytes.txt", "fallback.txt"),
        ('attachment; filename=""', None),
        ("attachment; filename=good.txt; filename*=UTF-8''bad%ZZ.txt", "good.txt"),
        ("attachment; filename=good.txt; filename*=UTF-8''cut%4", "good.txt"),
        ("attachment; filename*=utf-8''na%C3%AFve%20file.txt", "naïve file.txt"),
    ],
)
def test_the_filename_of_a_download(client: Ownsend, fake: Fake, header: str | None, name: str | None) -> None:
    fake.push(httpx.Response(200, content=b"x", headers={"Content-Disposition": header} if header else {}))
    d = client.inbound.raw("in_1")
    assert (d.filename, d.content_type) == (name, "application/octet-stream")


def test_a_download_that_fails_is_an_error(client: Ownsend, fake: Fake) -> None:
    fake.push(reply(404, {"statusCode": 404, "name": "not_found", "message": "No such attachment."}))
    with pytest.raises(OwnsendError) as e:
        client.inbound.attachment("in_1", 7)
    assert (e.value.status_code, e.value.name) == (404, "not_found")


def item(n: int) -> dict[str, str]:
    return {"object": "inbound", "id": f"in_{n}", "cursor": f"ic_{n}"}


def test_poll_walks_every_page_after_the_cursor_and_keeps_the_last_cursor(client: Ownsend, fake: Fake) -> None:
    fake.push(
        reply(200, {"object": "list", "has_more": True, "next_after": "ic_2", "data": [item(1), item(2)]}),
        reply(200, {"object": "list", "has_more": True, "next_after": "ic_4", "data": [item(3), item(4)]}),
        reply(200, {"object": "list", "has_more": False, "next_after": "ic_5", "data": [item(5)]}),
    )
    poll = client.inbound.poll("ic_0", limit=2)
    assert [m["id"] for m in poll] == ["in_1", "in_2", "in_3", "in_4", "in_5"]
    assert poll.cursor == "ic_5"
    assert [r.url.params["after"] for r in fake.seen] == ["ic_0", "ic_2", "ic_4"]
    assert fake.seen[0].url.params["limit"] == "2"


def test_poll_starts_at_the_oldest_message_asks_for_100_and_keeps_the_servers_next_after(client: Ownsend, fake: Fake) -> None:
    fake.push(reply(200, {"object": "list", "has_more": False, "next_after": "ic_7", "data": [item(1)]}))
    poll = client.inbound.poll()
    assert poll.cursor == "ic_0"
    for _ in poll:
        pass
    assert poll.cursor == "ic_7"
    assert dict(fake.seen[0].url.params) == {"limit": "100", "after": "ic_0"}


def test_poll_a_message_whose_handling_stopped_comes_again(client: Ownsend, fake: Fake) -> None:
    page = {"object": "list", "has_more": False, "next_after": "ic_3", "data": [item(1), item(2), item(3)]}
    fake.push(reply(200, page))
    poll = client.inbound.poll("ic_0")
    handled = []
    for m in poll:
        if m["id"] == "in_2":
            break
        handled.append(m["id"])
    assert (handled, poll.cursor) == (["in_1"], "ic_1")
    fake.push(reply(200, {**page, "data": [item(2), item(3)]}))
    again = client.inbound.poll(poll.cursor)
    with pytest.raises(RuntimeError):
        for _ in again:
            raise RuntimeError("handler failed")
    assert again.cursor == "ic_1"
    assert fake.seen[1].url.params["after"] == "ic_1"


def test_poll_with_nothing_new_keeps_the_cursor_and_a_failing_page_raises_with_the_cursor_at_the_last_message(
    client: Ownsend, fake: Fake
) -> None:
    fake.push(reply(200, {"object": "list", "has_more": False, "next_after": "ic_9", "data": []}))
    quiet = client.inbound.poll("ic_9")
    assert list(quiet) == []
    assert quiet.cursor == "ic_9"
    # has_more with an empty page would loop for ever: it ends the poll.
    fake.push(reply(200, {"object": "list", "has_more": True, "data": []}))
    stuck = client.inbound.poll("ic_9")
    assert list(stuck) == [] and len(fake.seen) == 2

    fake.push(
        reply(200, {"object": "list", "has_more": True, "next_after": "ic_2", "data": [item(1), item(2)]}),
        reply(500, {"statusCode": 500, "name": "internal_error", "message": "boom"}),
    )
    poll = client.inbound.poll("ic_0")
    ids = []
    with pytest.raises(OwnsendError, match="boom"):
        for m in poll:
            ids.append(m["id"])
    assert (ids, poll.cursor) == (["in_1", "in_2"], "ic_2")


# ----------------------------------------------------------------------------------------------------------------------
# Type-level: checked by mypy, not run.


def _typing(client: Ownsend) -> list[str]:
    params: SendEmailParams = {"from": "a@mail.example.com", "to": ("b@example.org", "c@example.org"), "subject": "s", "text": "t"}
    sent = client.emails.send(params)
    email = client.emails.get(sent["id"])
    sender: str = email["from"]
    statuses = [r["status"] for r in email["ownsend"]["recipients"]]
    message = client.inbound.get("in_1")
    subject: str | None = message["subject"]
    return [sent["id"], sender, subject or "", *statuses, *(a["filename"] for a in message["attachments"])]


def _event_typing(event: ownsend.WebhookEvent) -> str:
    # Comparing the type narrows the union: each branch reads fields only its event has.
    if event["type"] == "inbound.received":
        return event["data"]["inbound"]["id"]
    if event["type"] == "alert.opened" or event["type"] == "alert.resolved" or event["type"] == "alert.test":
        return event["data"]["kind"]
    return event["data"]["recipient"]["address"]
