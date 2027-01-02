"""Private, single-request managed HTTPS worker; protocol data uses pipes only.

Run as an isolated Python script, without importing the application. The owning
transport enforces an absolute deadline and reaps this process, including when
the platform resolver blocks. This is a lifetime boundary, not a sandbox.
"""

from __future__ import annotations

import base64
import json
import ssl
import sys
from typing import NamedTuple

import httpx2

MAX_DOCUMENT_BYTES = 131_072
MAX_REQUEST_BYTES = 65_536
MAX_HEADER_BYTES = 16_384
MAX_ENVELOPE_BYTES = 262_144
UPDATE_ENCODING_REJECTED = b'{"error":"unsupported_update_encoding"}'


class HttpsLimits(NamedTuple):
    request_body: int
    request_envelope: int
    response_body: int
    response_envelope: int


PROFILES = {
    "application_updates": HttpsLimits(0, 16_384, 65_536, 131_072),
    "default": HttpsLimits(
        MAX_REQUEST_BYTES, MAX_REQUEST_BYTES, MAX_DOCUMENT_BYTES, MAX_ENVELOPE_BYTES
    ),
    "execution": HttpsLimits(262_144, 524_288, 262_144, 524_288),
    # Negotiated contextual execution: 16 MiB base64 material plus bounded control data.
    "contextual_execution": HttpsLimits(
        24 * 1024 * 1024, 34 * 1024 * 1024, 24 * 1024 * 1024, 34 * 1024 * 1024
    ),
    # A 16 MiB explicit artifact plus bounded metadata/header and base64 framing.
    "material": HttpsLimits(16_781_316, 22_400_000, 16_777_216, 22_400_000),
}


class _ResponseLimitExceeded(ValueError):
    pass


def exchange(payload: bytes) -> bytes:
    request = json.loads(payload)
    limits = PROFILES[request["profile"]]
    if len(payload) > limits.request_envelope:
        raise ValueError("request envelope exceeds its profile")
    trust = ssl.create_default_context(cafile=request["ca_file"])
    trust.minimum_version = ssl.TLSVersion.TLSv1_2
    body = base64.b64decode(request["body"], validate=True)
    headers = [
        (name.encode("latin-1"), value.encode("latin-1")) for name, value in request["headers"]
    ]
    if len(body) > limits.request_body:
        raise ValueError("request body exceeds its profile")
    if sum(len(name) + len(value) for name, value in headers) > MAX_HEADER_BYTES:
        raise ValueError("request headers exceed their limit")
    with (
        httpx2.Client(
            transport=httpx2.HTTPTransport(verify=trust, trust_env=False, retries=0),
            trust_env=False,
            follow_redirects=False,
            timeout=request["timeout"],
        ) as client,
        client.stream(request["method"], request["url"], headers=headers, content=body) as response,
    ):
        if response.headers.get("content-encoding", "identity") != "identity":
            if request["profile"] == "application_updates":
                # Report only the rejection, without reading the body or forwarding headers.
                return UPDATE_ENCODING_REJECTED
            raise ValueError("unsupported encoding")
        if sum(len(name) + len(value) for name, value in response.headers.raw) > MAX_HEADER_BYTES:
            raise _ResponseLimitExceeded
        content = bytearray()
        for chunk in response.iter_raw():
            if len(content) + len(chunk) > limits.response_body:
                raise _ResponseLimitExceeded
            content.extend(chunk)
        result = {
            "status": response.status_code,
            "headers": [
                (name.decode("latin-1"), value.decode("latin-1"))
                for name, value in response.headers.raw
            ],
            "body": base64.b64encode(content).decode("ascii"),
        }
    encoded = json.dumps(result, separators=(",", ":")).encode("utf-8")
    if len(encoded) > limits.response_envelope:
        raise _ResponseLimitExceeded
    return encoded


def main() -> int:
    try:
        maximum = max(item.request_envelope for item in PROFILES.values())
        payload = sys.stdin.buffer.read(maximum + 1)
        if not payload or len(payload) > maximum:
            return 1
        output = exchange(payload)
        sys.stdout.buffer.write(output)
        sys.stdout.buffer.flush()
        return 0
    except _ResponseLimitExceeded:
        return 2
    except Exception:
        # No upstream exceptions, bodies, URLs or credentials reach diagnostics.
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
