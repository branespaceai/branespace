from __future__ import annotations

import unittest
import urllib.error
import urllib.request
from email.message import Message
from typing import Any

from branespace.app.runtime.plugins.registry_http import (
    UrllibRegistryReadTransport,
)
from branespace.app.services.extensions.registry import (
    REGISTRY_READ_TIMEOUT_SECONDS,
    RegistryTransportError,
)


class FakeResolver:
    def __init__(self, addresses: tuple[str, ...]) -> None:
        self.addresses = addresses
        self.calls: list[tuple[str, int]] = []

    def resolve(self, host: str, port: int) -> tuple[str, ...]:
        self.calls.append((host, port))
        return self.addresses


class FakeResponse:
    def __init__(
        self,
        *,
        url: str,
        status: int = 200,
        body: bytes = b"{}",
        content_type: str = "application/json; charset=utf-8",
        content_encoding: str | None = None,
        content_length: str | None = None,
    ) -> None:
        self.url = url
        self.status = status
        self.body = body
        self.offset = 0
        self.read_timeouts: list[float] = []
        self.headers = Message()
        self.headers["Content-Type"] = content_type
        if content_encoding is not None:
            self.headers["Content-Encoding"] = content_encoding
        if content_length is not None:
            self.headers["Content-Length"] = content_length

    def __enter__(self) -> FakeResponse:
        return self

    def __exit__(self, *_args: object) -> None:
        return None

    def getcode(self) -> int:
        return self.status

    def geturl(self) -> str:
        return self.url

    def read(self, size: int) -> bytes:
        return self.read1(size)

    def read1(self, size: int) -> bytes:
        chunk = self.body[self.offset : self.offset + size]
        self.offset += len(chunk)
        return chunk

    def set_read_timeout(self, timeout_seconds: float) -> None:
        self.read_timeouts.append(timeout_seconds)


class FakeClock:
    def __init__(self) -> None:
        self.now = 0.0

    def __call__(self) -> float:
        return self.now


class SlowDripResponse(FakeResponse):
    def __init__(
        self,
        *,
        url: str,
        clock: FakeClock,
        chunks: list[tuple[float, bytes]],
    ) -> None:
        super().__init__(url=url, body=b"")
        self.clock = clock
        self.chunks = chunks

    def read1(self, size: int) -> bytes:
        if not self.chunks:
            return b""
        elapsed, chunk = self.chunks.pop(0)
        self.clock.now += elapsed
        return chunk[:size]


class FakeOpener:
    def __init__(self, outcome: FakeResponse | BaseException) -> None:
        self.outcome = outcome
        self.calls: list[tuple[urllib.request.Request, float]] = []

    def open(self, request: urllib.request.Request, *, timeout: float) -> Any:
        self.calls.append((request, timeout))
        if isinstance(self.outcome, BaseException):
            raise self.outcome
        return self.outcome


class UrllibRegistryReadTransportTests(unittest.TestCase):
    def test_one_monotonic_budget_rejects_a_slow_drip_body(self) -> None:
        url = "https://registry.example/api/registry/v1/plugins"
        clock = FakeClock()
        response = SlowDripResponse(
            url=url,
            clock=clock,
            chunks=[(2.0, b"{"), (2.0, b'"items"'), (2.0, b":[]}")],
        )
        opener = FakeOpener(response)
        transport = UrllibRegistryReadTransport(
            opener=opener,  # type: ignore[arg-type]
            resolver=FakeResolver(("10.20.30.40",)),
            clock=clock,
        )
        with self.assertRaisesRegex(RegistryTransportError, "five-second deadline"):
            transport.get(
                url,
                max_bytes=1_024,
                timeout_seconds=REGISTRY_READ_TIMEOUT_SECONDS,
            )
        self.assertEqual(len(opener.calls), 1)
        self.assertEqual(response.read_timeouts, [5.0, 3.0, 1.0])

    def test_private_and_loopback_destinations_remain_usable(self) -> None:
        for url in (
            "https://127.0.0.1/api/registry/v1/plugins",
            "https://10.1.2.3/api/registry/v1/plugins",
            "https://[::1]/api/registry/v1/plugins",
            "https://[::ffff:127.0.0.1]/api/registry/v1/plugins",
            "https://[::ffff:10.1.2.3]/api/registry/v1/plugins",
        ):
            opener = FakeOpener(FakeResponse(url=url))
            transport = UrllibRegistryReadTransport(
                opener=opener,  # type: ignore[arg-type]
                resolver=FakeResolver(()),
            )
            with self.subTest(url=url):
                transport.get(
                    url,
                    max_bytes=64,
                    timeout_seconds=REGISTRY_READ_TIMEOUT_SECONDS,
                )
                self.assertEqual(len(opener.calls), 1)

    def test_response_constraints_are_enforced_without_retry(self) -> None:
        url = "https://registry.example/path"
        cases = (
            ("status", FakeResponse(url=url, status=204), "HTTP status 200"),
            ("redirect", FakeResponse(url="https://evil.example/path"), "redirects"),
            ("type", FakeResponse(url=url, content_type="text/json"), "application/json"),
            ("encoding", FakeResponse(url=url, content_encoding="gzip"), "content encoding"),
            ("declared size", FakeResponse(url=url, content_length="65"), "body exceeds"),
            (
                "invalid length",
                FakeResponse(url=url, content_length="bad"),
                "content length is invalid",
            ),
            ("actual size", FakeResponse(url=url, body=b"a" * 65), "body exceeds"),
            ("offline", urllib.error.URLError("offline"), "GET failed"),
        )
        for label, outcome, reason in cases:
            opener = FakeOpener(outcome)
            transport = UrllibRegistryReadTransport(
                opener=opener,  # type: ignore[arg-type]
                resolver=FakeResolver(("10.0.0.2",)),
            )
            with self.subTest(case=label):
                with self.assertRaisesRegex(RegistryTransportError, reason):
                    transport.get(url, max_bytes=64, timeout_seconds=REGISTRY_READ_TIMEOUT_SECONDS)
                self.assertEqual(len(opener.calls), 1)


if __name__ == "__main__":
    unittest.main()
