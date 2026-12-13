"""The clients: ``Ownsend`` (blocking) and ``AsyncOwnsend`` (asyncio), sharing everything but the transport."""

from __future__ import annotations

import base64
import json
import os
import re
from collections.abc import AsyncIterator, Iterator, Mapping, Sequence
from datetime import datetime, timezone
from types import TracebackType
from typing import Any, Literal, cast
from urllib.parse import quote, unquote_to_bytes, urlsplit

import httpx

from ._version import __version__
from .errors import ErrorNames, OwnsendConfigError, OwnsendError
from .types import (
    BatchEmail,
    BatchResponse,
    Download,
    Email,
    EmailRef,
    InboundEmail,
    InboundList,
    InboundSummary,
    SendEmailParams,
    SendEmailResponse,
)
from .webhooks import Webhooks, _not_json

#: Seconds, for each step of a request (connecting, sending, waiting for the answer). A send waits for Cloudflare's
#: answer; Ownsend gives up on it after 15 seconds and answers 202.
DEFAULT_TIMEOUT = 30.0

_LOCAL = {"localhost", "127.0.0.1", "::1"}


def normalize_base_url(value: str) -> str:
    """https://host, https://host/, https://host/api, https://host/api/ → https://host/api. http only for localhost."""
    try:
        u = urlsplit(value.strip())
        host = u.hostname
        port = u.port
    except ValueError:
        raise OwnsendConfigError(f"base_url is not a URL: {value}") from None
    if not u.scheme or not host:
        raise OwnsendConfigError(f"base_url is not a URL: {value}")
    local = host in _LOCAL or host.endswith(".localhost")
    if u.scheme != "https" and not (u.scheme == "http" and local):
        raise OwnsendConfigError("base_url must be https (http is allowed for localhost only).")
    if u.query or u.fragment:
        raise OwnsendConfigError("base_url must not have a query or fragment.")
    origin = f"{u.scheme}://{f'[{host}]' if ':' in host else host}"
    if port is not None and port != (443 if u.scheme == "https" else 80):
        origin += f":{port}"
    # Dot segments are resolved first, as the HTTP client would do when sending: /sub/.. is the root, so /api.
    segments: list[str] = []
    for s in u.path.split("/"):
        if s == "..":
            if segments:
                segments.pop()
        elif s not in ("", "."):
            segments.append(s)
    return origin + ("/" + "/".join(segments) if segments else "/api")


def _seg(value: str) -> str:
    return quote(str(value), safe="")


def _iso(value: str | datetime) -> str:
    if isinstance(value, datetime):
        if value.tzinfo is None or value.utcoffset() is None:
            raise OwnsendConfigError("scheduled_at is a datetime without a timezone: give it one (for example tzinfo=timezone.utc).")
        return value.astimezone(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")
    return value


def _wire_attachment(a: Mapping[str, Any]) -> dict[str, Any]:
    out = dict(a)
    content = out.get("content")
    # A sequence of byte values is what Resend's Python SDK takes (list(f.read())).
    if isinstance(content, (bytes, bytearray, memoryview)) or (isinstance(content, Sequence) and not isinstance(content, str)):
        out["content"] = base64.b64encode(bytes(content)).decode("ascii")
    return out


def _wire_email(e: Mapping[str, Any]) -> dict[str, Any]:
    """The caller's dict → what goes on the wire. Keys the SDK does not know pass through: the server names them."""
    out = dict(e)
    if "scheduled_at" in out:
        out["scheduled_at"] = _iso(out["scheduled_at"])
    if out.get("attachments") is not None:
        out["attachments"] = [_wire_attachment(a) for a in out["attachments"]]
    return out


_FILENAME_STAR = re.compile(r"filename\*\s*=\s*(?:UTF-8|utf-8)''([^;]+)")
_FILENAME = re.compile(r'filename\s*=\s*"((?:[^"\\]|\\.)*)"|filename\s*=\s*([^;]+)')


def _filename(header: str | None) -> str | None:
    if not header:
        return None
    star = _FILENAME_STAR.search(header)
    if star and not re.search(r"%(?![0-9A-Fa-f]{2})", star.group(1)):
        try:
            return unquote_to_bytes(star.group(1).strip()).decode("utf-8")
        except UnicodeDecodeError:
            pass
    plain = _FILENAME.search(header)
    if not plain:
        return None
    return re.sub(r"\\(.)", r"\1", plain.group(1) if plain.group(1) is not None else plain.group(2) or "").strip() or None


class _Core:
    """What both clients share: the key, the base URL, how a request is built and how an answer is read."""

    def __init__(self, api_key: str | None, base_url: str | None, headers: Mapping[str, str] | None) -> None:
        key = api_key if api_key is not None else os.environ.get("OWNSEND_API_KEY") or None
        key = key.strip() if isinstance(key, str) else key
        if not key:
            raise OwnsendConfigError("Missing API key: pass it as Ownsend(key, base_url=…) or set OWNSEND_API_KEY.")
        # Said without the key: an HTTP library refusing it as a header value would quote it in its error.
        if not isinstance(key, str) or not re.fullmatch(r"[\x21-\x7e]+", key):
            raise OwnsendConfigError("The API key has a space, a line break or a character no key has: check how it was copied.")
        base = base_url if base_url is not None else os.environ.get("OWNSEND_BASE_URL") or None
        if not base:
            raise OwnsendConfigError(
                "Missing base URL: Ownsend is self-hosted, so pass your install's address as base_url or set OWNSEND_BASE_URL."
            )
        self._key = key
        self.base_url = normalize_base_url(base)
        self._headers = dict(headers or {})

    def build(
        self,
        method: str,
        path: str,
        *,
        body: Any = None,
        headers: Mapping[str, str] | None = None,
        params: Mapping[str, Any] | None = None,
        binary: bool = False,
    ) -> dict[str, Any]:
        # Header names are case-insensitive: the caller's extra headers go first, then the SDK's own replace any of the
        # same name.
        h = httpx.Headers(self._headers)
        for k, v in (headers or {}).items():
            h[k] = v
        h["Authorization"] = f"Bearer {self._key}"
        h["Accept"] = "*/*" if binary else "application/json"
        h["User-Agent"] = f"ownsend-python/{__version__}"
        content: bytes | None = None
        if body is not None:
            h["Content-Type"] = "application/json"
            content = json.dumps(body, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode("utf-8")
        query = {k: v for k, v in (params or {}).items() if v is not None}
        # auth=None and follow_redirects=False: a caller's own httpx client must not replace the key, nor carry it to
        # wherever a redirect points.
        return {
            "method": method,
            "url": f"{self.base_url}{path}",
            "headers": h,
            "content": content,
            "params": query or None,
            "auth": None,
            "follow_redirects": False,
        }

    @staticmethod
    def network_error(e: Exception) -> OwnsendError:
        return OwnsendError(status_code=None, name=ErrorNames.NETWORK_ERROR, message=str(e) or type(e).__name__)

    @staticmethod
    def read(res: httpx.Response, path: str, *, binary: bool = False) -> Any:
        request_id = res.headers.get("X-Ownsend-Request-Id") or None
        if not res.is_success:
            raise _decode_error(res, request_id)
        if binary:
            return Download(
                content=res.content,
                content_type=res.headers.get("Content-Type") or "application/octet-stream",
                filename=_filename(res.headers.get("Content-Disposition")),
            )
        try:
            data = json.loads(res.content.decode("utf-8"), parse_constant=_not_json)
            if not isinstance(data, dict):
                raise ValueError("not a JSON object")
            return data
        except ValueError:
            raise OwnsendError(
                status_code=res.status_code,
                name=ErrorNames.APPLICATION_ERROR,
                message=f"Expected a JSON object from {path}, got {res.headers.get('Content-Type') or 'no content type'}. "
                "Is the base URL your Ownsend install?",
                request_id=request_id,
            ) from None


def _decode_error(res: httpx.Response, request_id: str | None) -> OwnsendError:
    retry = (res.headers.get("Retry-After") or "").strip()
    retry_after = int(retry) if re.fullmatch(r"[0-9]{1,9}", retry) else None
    parsed: Any = None
    try:
        parsed = json.loads(res.content.decode("utf-8"), parse_constant=_not_json)
    except ValueError:
        pass
    if isinstance(parsed, dict) and isinstance(parsed.get("name"), str):
        code = parsed.get("statusCode")
        message = parsed.get("message")
        return OwnsendError(
            status_code=code if isinstance(code, int) and not isinstance(code, bool) else res.status_code,
            name=parsed["name"],
            message=message if isinstance(message, str) else parsed["name"],
            request_id=request_id,
            retry_after=retry_after,
            details=parsed.get("details"),
        )
    reason = f" {res.reason_phrase}" if res.reason_phrase else ""
    return OwnsendError(
        status_code=res.status_code,
        name=ErrorNames.APPLICATION_ERROR,
        message=f"HTTP {res.status_code}{reason}: the answer was not an Ownsend error. Is the base URL your Ownsend install?",
        request_id=request_id,
        retry_after=retry_after,
    )


def _idem(key: str | None) -> dict[str, str]:
    return {} if key is None else {"Idempotency-Key": key}


def _batch_headers(idempotency_key: str | None, validation: str | None) -> dict[str, str]:
    h = _idem(idempotency_key)
    if validation is not None:
        h["x-batch-validation"] = validation
    return h


def _sent(data: Any, res: httpx.Response) -> SendEmailResponse:
    out = dict(data)
    if res.headers.get("Idempotent-Replayed") == "true":
        out["replayed"] = True
    return cast(SendEmailResponse, out)


# ----------------------------------------------------------------------------------------------------------------------
# Blocking client


class Ownsend:
    """Blocking client.

    Ownsend is self-hosted, so there is no default base URL: pass your install's address, with or without ``/api``.
    Without arguments the client reads ``OWNSEND_API_KEY`` and ``OWNSEND_BASE_URL``.

    Calls return the API's answer as a dict and raise :class:`OwnsendError` when the API refuses, something else
    answers, or nothing answers.
    """

    def __init__(
        self,
        api_key: str | None = None,
        *,
        base_url: str | None = None,
        timeout: float | httpx.Timeout | None = None,
        headers: Mapping[str, str] | None = None,
        http_client: httpx.Client | None = None,
    ) -> None:
        """
        :param timeout: seconds for each step of a request (connecting, sending, waiting for the answer); 30 by
            default. With your own ``http_client``, its timeout applies unless you give one here.
        :param headers: extra headers on every request.
        :param http_client: your own ``httpx.Client`` (proxies, certificates, a transport for tests). You close it.
        """
        self._core = _Core(api_key, base_url, headers)
        self._owns_client = http_client is None
        self._http = http_client if http_client is not None else httpx.Client(timeout=DEFAULT_TIMEOUT if timeout is None else timeout)
        self._timeout = timeout
        self.emails = Emails(self)
        self.batch = Batch(self)
        self.inbound = Inbound(self)
        self.webhooks = Webhooks()

    @property
    def base_url(self) -> str:
        return self._core.base_url

    def __repr__(self) -> str:
        return f"Ownsend(base_url={self.base_url!r})"

    def close(self) -> None:
        """Closes the connections, unless the HTTP client is one you passed in."""
        if self._owns_client:
            self._http.close()

    def __enter__(self) -> Ownsend:
        return self

    def __exit__(self, exc_type: type[BaseException] | None, exc: BaseException | None, tb: TracebackType | None) -> None:
        self.close()

    def _send(self, method: str, path: str, *, binary: bool = False, **kw: Any) -> tuple[Any, httpx.Response]:
        args = self._core.build(method, path, binary=binary, **kw)
        if self._timeout is not None:
            args["timeout"] = self._timeout
        try:
            res = self._http.request(**args)
        except httpx.RequestError as e:
            raise _Core.network_error(e) from e
        return _Core.read(res, path, binary=binary), res


class Emails:
    def __init__(self, client: Ownsend) -> None:
        self._c = client

    def send(self, email: SendEmailParams, *, idempotency_key: str | None = None) -> SendEmailResponse:
        """POST /emails. A 202 (Cloudflare did not answer in time) is an answer with status "unknown", not an error.

        :param idempotency_key: 1 to 256 characters; Ownsend remembers the outcome for 24 hours. Use it whenever you
            may retry.
        """
        data, res = self._c._send("POST", "/emails", body=_wire_email(email), headers=_idem(idempotency_key))
        return _sent(data, res)

    def get(self, id: str) -> Email:
        """GET /emails/{id}."""
        return cast(Email, self._c._send("GET", f"/emails/{_seg(id)}")[0])

    def update(self, id: str, *, scheduled_at: str | datetime) -> EmailRef:
        """PATCH /emails/{id}: a scheduled email gets a new time ("now" sends it at once)."""
        return cast(EmailRef, self._c._send("PATCH", f"/emails/{_seg(id)}", body={"scheduled_at": _iso(scheduled_at)})[0])

    def cancel(self, id: str) -> EmailRef:
        """POST /emails/{id}/cancel: a scheduled email is not sent."""
        return cast(EmailRef, self._c._send("POST", f"/emails/{_seg(id)}/cancel")[0])


class Batch:
    def __init__(self, client: Ownsend) -> None:
        self._c = client

    def send(
        self,
        emails: Sequence[BatchEmail],
        *,
        idempotency_key: str | None = None,
        validation: Literal["strict", "permissive"] | None = None,
    ) -> BatchResponse:
        """POST /emails/batch: 1 to 100 emails (no attachments), ids in request order.

        :param validation: strict (the default): one refusal refuses the batch. permissive: the valid emails are
            sent, the others listed in ``errors``.
        """
        body = [_wire_email(e) for e in emails]
        return cast(
            BatchResponse, self._c._send("POST", "/emails/batch", body=body, headers=_batch_headers(idempotency_key, validation))[0]
        )


class InboundPoll:
    """Every message after a cursor, oldest first, across pages. Iterate it, then keep ``cursor`` for the next run.

    The cursor moves past a message when the loop asks for the next one, so a message whose handling raised, or after
    which you ``break``, comes again next time: at least once, never skipped.
    """

    def __init__(self, inbound: Inbound, cursor: str, limit: int) -> None:
        self._inbound = inbound
        self._cursor = cursor
        self._limit = limit

    @property
    def cursor(self) -> str:
        """Names the last message fully handled. Save it and pass it to the next ``poll``."""
        return self._cursor

    def __iter__(self) -> Iterator[InboundSummary]:
        while True:
            page = self._inbound.list(after=self._cursor, limit=self._limit)
            for item in page["data"]:
                yield item
                self._cursor = item["cursor"]
            if page.get("next_after"):
                self._cursor = cast(str, page["next_after"])
            if not page["has_more"] or not page["data"]:
                return


class Inbound:
    def __init__(self, client: Ownsend) -> None:
        self._c = client

    def list(self, *, limit: int | None = None, before: str | None = None, after: str | None = None) -> InboundList:
        """GET /inbound: newest first, or oldest first after a cursor.

        :param limit: 1 to 100, default 20.
        :param before: newest first, older than this cursor.
        :param after: oldest first, just after this cursor. "ic_0" starts from the oldest message still stored.
        """
        return cast(InboundList, self._c._send("GET", "/inbound", params={"limit": limit, "before": before, "after": after})[0])

    def get(self, id: str) -> InboundEmail:
        """GET /inbound/{id}: the whole parsed message."""
        return cast(InboundEmail, self._c._send("GET", f"/inbound/{_seg(id)}")[0])

    def raw(self, id: str) -> Download:
        """GET /inbound/{id}/raw: the original message (message/rfc822)."""
        return cast(Download, self._c._send("GET", f"/inbound/{_seg(id)}/raw", binary=True)[0])

    def attachment(self, id: str, n: int) -> Download:
        """GET /inbound/{id}/attachments/{n}."""
        return cast(Download, self._c._send("GET", f"/inbound/{_seg(id)}/attachments/{_seg(str(n))}", binary=True)[0])

    def poll(self, cursor: str = "ic_0", *, limit: int = 100) -> InboundPoll:
        """For pollers: every message after ``cursor``, oldest first. See :class:`InboundPoll`.

        poll = client.inbound.poll(saved or "ic_0")
        for message in poll:
            handle(message)
        saved = poll.cursor
        """
        return InboundPoll(self, cursor, limit)


# ----------------------------------------------------------------------------------------------------------------------
# asyncio client


class AsyncOwnsend:
    """The same client for asyncio: every call is awaited, and ``inbound.poll`` is used with ``async for``."""

    def __init__(
        self,
        api_key: str | None = None,
        *,
        base_url: str | None = None,
        timeout: float | httpx.Timeout | None = None,
        headers: Mapping[str, str] | None = None,
        http_client: httpx.AsyncClient | None = None,
    ) -> None:
        """See :class:`Ownsend`; ``http_client`` is an ``httpx.AsyncClient`` here."""
        self._core = _Core(api_key, base_url, headers)
        self._owns_client = http_client is None
        self._http = http_client if http_client is not None else httpx.AsyncClient(timeout=DEFAULT_TIMEOUT if timeout is None else timeout)
        self._timeout = timeout
        self.emails = AsyncEmails(self)
        self.batch = AsyncBatch(self)
        self.inbound = AsyncInbound(self)
        self.webhooks = Webhooks()

    @property
    def base_url(self) -> str:
        return self._core.base_url

    def __repr__(self) -> str:
        return f"AsyncOwnsend(base_url={self.base_url!r})"

    async def aclose(self) -> None:
        """Closes the connections, unless the HTTP client is one you passed in."""
        if self._owns_client:
            await self._http.aclose()

    async def __aenter__(self) -> AsyncOwnsend:
        return self

    async def __aexit__(self, exc_type: type[BaseException] | None, exc: BaseException | None, tb: TracebackType | None) -> None:
        await self.aclose()

    async def _send(self, method: str, path: str, *, binary: bool = False, **kw: Any) -> tuple[Any, httpx.Response]:
        args = self._core.build(method, path, binary=binary, **kw)
        if self._timeout is not None:
            args["timeout"] = self._timeout
        try:
            res = await self._http.request(**args)
        except httpx.RequestError as e:
            raise _Core.network_error(e) from e
        return _Core.read(res, path, binary=binary), res


class AsyncEmails:
    def __init__(self, client: AsyncOwnsend) -> None:
        self._c = client

    async def send(self, email: SendEmailParams, *, idempotency_key: str | None = None) -> SendEmailResponse:
        """POST /emails. See :meth:`Emails.send`."""
        data, res = await self._c._send("POST", "/emails", body=_wire_email(email), headers=_idem(idempotency_key))
        return _sent(data, res)

    async def get(self, id: str) -> Email:
        """GET /emails/{id}."""
        return cast(Email, (await self._c._send("GET", f"/emails/{_seg(id)}"))[0])

    async def update(self, id: str, *, scheduled_at: str | datetime) -> EmailRef:
        """PATCH /emails/{id}: a scheduled email gets a new time ("now" sends it at once)."""
        return cast(EmailRef, (await self._c._send("PATCH", f"/emails/{_seg(id)}", body={"scheduled_at": _iso(scheduled_at)}))[0])

    async def cancel(self, id: str) -> EmailRef:
        """POST /emails/{id}/cancel: a scheduled email is not sent."""
        return cast(EmailRef, (await self._c._send("POST", f"/emails/{_seg(id)}/cancel"))[0])


class AsyncBatch:
    def __init__(self, client: AsyncOwnsend) -> None:
        self._c = client

    async def send(
        self,
        emails: Sequence[BatchEmail],
        *,
        idempotency_key: str | None = None,
        validation: Literal["strict", "permissive"] | None = None,
    ) -> BatchResponse:
        """POST /emails/batch. See :meth:`Batch.send`."""
        body = [_wire_email(e) for e in emails]
        r = await self._c._send("POST", "/emails/batch", body=body, headers=_batch_headers(idempotency_key, validation))
        return cast(BatchResponse, r[0])


class AsyncInboundPoll:
    """:class:`InboundPoll` for ``async for``."""

    def __init__(self, inbound: AsyncInbound, cursor: str, limit: int) -> None:
        self._inbound = inbound
        self._cursor = cursor
        self._limit = limit

    @property
    def cursor(self) -> str:
        """Names the last message fully handled. Save it and pass it to the next ``poll``."""
        return self._cursor

    async def __aiter__(self) -> AsyncIterator[InboundSummary]:
        while True:
            page = await self._inbound.list(after=self._cursor, limit=self._limit)
            for item in page["data"]:
                yield item
                self._cursor = item["cursor"]
            if page.get("next_after"):
                self._cursor = cast(str, page["next_after"])
            if not page["has_more"] or not page["data"]:
                return


class AsyncInbound:
    def __init__(self, client: AsyncOwnsend) -> None:
        self._c = client

    async def list(self, *, limit: int | None = None, before: str | None = None, after: str | None = None) -> InboundList:
        """GET /inbound. See :meth:`Inbound.list`."""
        return cast(InboundList, (await self._c._send("GET", "/inbound", params={"limit": limit, "before": before, "after": after}))[0])

    async def get(self, id: str) -> InboundEmail:
        """GET /inbound/{id}: the whole parsed message."""
        return cast(InboundEmail, (await self._c._send("GET", f"/inbound/{_seg(id)}"))[0])

    async def raw(self, id: str) -> Download:
        """GET /inbound/{id}/raw: the original message (message/rfc822)."""
        return cast(Download, (await self._c._send("GET", f"/inbound/{_seg(id)}/raw", binary=True))[0])

    async def attachment(self, id: str, n: int) -> Download:
        """GET /inbound/{id}/attachments/{n}."""
        return cast(Download, (await self._c._send("GET", f"/inbound/{_seg(id)}/attachments/{_seg(str(n))}", binary=True))[0])

    def poll(self, cursor: str = "ic_0", *, limit: int = 100) -> AsyncInboundPoll:
        """For pollers: every message after ``cursor``, oldest first. See :class:`InboundPoll`.

        poll = client.inbound.poll(saved or "ic_0")
        async for message in poll:
            await handle(message)
        saved = poll.cursor
        """
        return AsyncInboundPoll(self, cursor, limit)
