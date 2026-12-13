from __future__ import annotations

import json
from collections.abc import Callable
from typing import Any

import httpx
import pytest

from ownsend import AsyncOwnsend, Ownsend

KEY = "os_test_0123abcd_" + "k" * 43
BASE = "https://mail.example.com"

Answer = httpx.Response | Exception | Callable[[httpx.Request], httpx.Response]


def reply(status: int, body: Any, headers: dict[str, str] | None = None) -> httpx.Response:
    return httpx.Response(
        status,
        content=json.dumps(body).encode(),
        headers={"Content-Type": "application/json", "X-Ownsend-Request-Id": "req_123", **(headers or {})},
    )


class Fake:
    """Stands in for the server: records every request and answers from a queue."""

    def __init__(self) -> None:
        self.seen: list[httpx.Request] = []
        self.answers: list[Answer] = []

    def push(self, *answers: Answer) -> None:
        self.answers.extend(answers)

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.seen.append(request)
        if not self.answers:
            raise AssertionError("no answer queued")
        a = self.answers.pop(0)
        if isinstance(a, Exception):
            raise a
        return a(request) if callable(a) else a

    async def aio(self, request: httpx.Request) -> httpx.Response:
        return self(request)

    def body(self, i: int = 0) -> Any:
        return json.loads(self.seen[i].content.decode("utf-8"))

    def calls(self) -> list[tuple[str, str]]:
        return [(r.method, str(r.url)) for r in self.seen]


@pytest.fixture
def fake() -> Fake:
    return Fake()


@pytest.fixture
def client(fake: Fake) -> Ownsend:
    return Ownsend(KEY, base_url=BASE, http_client=httpx.Client(transport=httpx.MockTransport(fake)))


@pytest.fixture
def aclient(fake: Fake) -> AsyncOwnsend:
    return AsyncOwnsend(KEY, base_url=BASE, http_client=httpx.AsyncClient(transport=httpx.MockTransport(fake.aio)))
