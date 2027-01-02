from __future__ import annotations

import base64
import json
import subprocess
import sys
import threading
import time
from collections.abc import Callable
from pathlib import Path

import httpx2
from authlib.integrations.httpx_client import OAuth2Client

from branespace.app.runtime.custody.application import application_child_process
from branespace.app.runtime.desktop.tls import bundled_tls_environment, client_ca_file
from branespace.app.runtime.managed import issuer_worker
from branespace.app.services.governance.managed_access.config import (
    ManagedAuthenticationError,
    OidcClientConfiguration,
)

MAX_DOCUMENT_BYTES = issuer_worker.MAX_DOCUMENT_BYTES
ISSUER_WORKER_PATH = Path(issuer_worker.__file__).resolve()
ISSUER_REQUEST_TIMEOUT_SECONDS = 10.0
MAX_CONCURRENT_ISSUER_REQUESTS = 8
_REQUEST_SLOTS = threading.BoundedSemaphore(MAX_CONCURRENT_ISSUER_REQUESTS)


class ManagedHttpsError(RuntimeError):
    """Closed transport failure; protocol owners classify their own operation."""


class ManagedHttpsResponseLimitExceeded(ManagedHttpsError):
    """The owned worker rejected response bytes or headers at its fixed bound."""


class ManagedHttpsUpdateEncodingRejected(ManagedHttpsError):
    """The update worker received a response with an unsupported content encoding."""


class BoundedHttpsTransport(httpx2.BaseTransport):
    """One bounded child per request, including blocking platform DNS resolution.

    A joined async thread cannot bound DNS: asyncio shuts down its resolver
    executor after cancellation. The private worker retains mature HTTP/TLS
    behavior while its owner can stop and reap all request work. No protocol
    secrets enter argv, environment, files or diagnostics. This is a process
    lifetime bound, subject to OS spawn/reaping scheduling, not a sandbox or a
    hard real-time guarantee. Saturation fails at subprocess request admission;
    asynchronous callers separately own their scheduling deadline and cancellation.
    """

    def __init__(
        self,
        *,
        validate_endpoint: Callable[[str], None],
        ca_file: str | None,
        timeout_seconds: float,
        profile: str = "default",
    ) -> None:
        if type(profile) is not str or profile not in issuer_worker.PROFILES:
            raise ManagedHttpsError("Managed HTTPS profile is unavailable.")
        self._validate_endpoint = validate_endpoint
        self._ca_file = ca_file
        self._timeout = timeout_seconds
        self._profile = profile
        self._limits = issuer_worker.PROFILES[profile]
        self._dispatched = False
        self._started = False
        self._lock = threading.Lock()
        self._closed = False
        self._process: subprocess.Popen[bytes] | None = None

    def handle_request(self, request: httpx2.Request) -> httpx2.Response:
        with self._lock:
            if self._closed:
                raise ManagedHttpsError("Managed HTTPS transport is closed.")
            self._started = True
        self._validate_endpoint(str(request.url))
        if not _REQUEST_SLOTS.acquire(blocking=False):
            raise ManagedHttpsError("Managed HTTPS request capacity is unavailable.")
        process = None
        deadline = time.monotonic() + self._timeout
        try:
            payload = self._encode_request(request)
            with self._lock:
                if self._closed or self._process is not None:
                    raise ManagedHttpsError("Managed HTTPS transport is unavailable.")
                with application_child_process(bundled_tls_environment()) as custody:
                    process = subprocess.Popen(
                        [sys.executable, "-I", "-B", str(ISSUER_WORKER_PATH)],
                        stdin=subprocess.PIPE,
                        stdout=subprocess.PIPE,
                        stderr=subprocess.DEVNULL,
                        **custody,
                        close_fds=True,
                    )
                    self._process = process
            with self._lock:
                self._dispatched = True
            output, _ = process.communicate(
                input=payload, timeout=max(0.0, deadline - time.monotonic())
            )
            if process.returncode == 2:
                raise ManagedHttpsResponseLimitExceeded(
                    "Managed HTTPS response exceeds the admitted size."
                )
            if process.returncode != 0 or time.monotonic() >= deadline:
                raise ManagedHttpsError("Managed HTTPS request did not complete.")
            if (
                self._profile == "application_updates"
                and output == issuer_worker.UPDATE_ENCODING_REJECTED
            ):
                raise ManagedHttpsUpdateEncodingRejected("Unsupported update response encoding.")
            if not output or len(output) > self._limits.response_envelope:
                raise ManagedHttpsError("Managed HTTPS response is invalid.")
            response = self._decode_response(output)
            with self._lock:
                if self._closed:
                    raise ManagedHttpsError("Managed HTTPS transport is closed.")
            return response
        except ManagedHttpsError:
            raise
        except Exception:
            # Timeout is an uncertain exchange outcome, never an automatic retry.
            raise ManagedHttpsError("Managed HTTPS request did not complete.") from None
        finally:
            if process is not None:
                self._reap(process)
                with self._lock:
                    if self._process is process:
                        self._process = None
            _REQUEST_SLOTS.release()

    def _encode_request(self, request: httpx2.Request) -> bytes:
        content = bytearray()
        for chunk in request.stream:
            if len(content) + len(chunk) > self._limits.request_body:
                raise ManagedHttpsError("Managed HTTPS request exceeds its limit.")
            content.extend(chunk)
        payload = json.dumps(
            {
                "method": request.method,
                "url": str(request.url),
                "headers": [
                    (name.decode("latin-1"), value.decode("latin-1"))
                    for name, value in request.headers.raw
                ],
                "body": base64.b64encode(content).decode("ascii"),
                "ca_file": client_ca_file(self._ca_file),
                "timeout": self._timeout,
                "profile": self._profile,
            },
            separators=(",", ":"),
        ).encode("utf-8")
        if len(payload) > self._limits.request_envelope:
            raise ManagedHttpsError("Managed HTTPS request exceeds its limit.")
        return payload

    def _decode_response(self, output: bytes) -> httpx2.Response:
        value = json.loads(output)
        status = value["status"]
        body = base64.b64decode(value["body"], validate=True)
        headers = [
            (name.encode("latin-1"), item.encode("latin-1")) for name, item in value["headers"]
        ]
        if (
            type(status) is not int
            or not 100 <= status <= 599
            or len(body) > self._limits.response_body
            or sum(len(name) + len(item) for name, item in headers) > issuer_worker.MAX_HEADER_BYTES
        ):
            raise ManagedHttpsError("Managed HTTPS response is invalid.")
        return httpx2.Response(status, headers=headers, content=body)

    @staticmethod
    def _reap(process: subprocess.Popen[bytes]) -> None:
        if process.poll() is None:
            process.kill()
        # The exact child is always reaped before capacity is returned. This
        # process owns no descendants; no detached resolver or network thread
        # survives cancellation. OS kill/reap is not a hard real-time primitive.
        process.wait()
        for stream in (process.stdin, process.stdout):
            if stream is not None:
                stream.close()

    @property
    def dispatched(self) -> bool:
        with self._lock:
            return self._dispatched

    @property
    def started(self) -> bool:
        with self._lock:
            return self._started

    def seal(self) -> None:
        """Deny future dispatch and stop active IO without waiting on a worker."""
        with self._lock:
            self._closed = True
            process = self._process
            if process is not None and process.poll() is None:
                process.kill()

    def close(self) -> None:
        self.seal()
        with self._lock:
            process = self._process
        if process is not None:
            process.wait()


def issuer_client(configuration: OidcClientConfiguration) -> OAuth2Client:
    return OAuth2Client(
        configuration.client_id,
        token_endpoint_auth_method="none",
        redirect_uri=configuration.redirect_uri,
        scope="openid branespace:connect" if configuration.resource else "openid",
        code_challenge_method="S256",
        headers={"Accept-Encoding": "identity"},
        transport=BoundedHttpsTransport(
            validate_endpoint=configuration.validate_endpoint,
            ca_file=configuration.tls_ca_file,
            timeout_seconds=ISSUER_REQUEST_TIMEOUT_SECONDS,
        ),
        follow_redirects=False,
        trust_env=False,
        timeout=ISSUER_REQUEST_TIMEOUT_SECONDS,
    )


def issuer_document(client: OAuth2Client, url: str) -> dict:
    try:
        with client.stream("GET", url, withhold_token=True) as response:
            response.raise_for_status()
            content = response.read()
    except ManagedHttpsError:
        raise ManagedAuthenticationError("Managed HTTPS request did not complete.") from None
    value = json.loads(content)
    if not isinstance(value, dict):
        raise ManagedAuthenticationError("Issuer metadata must be an object.")
    return value
