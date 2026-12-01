"""Bounded, non-retrying loopback probes for Web Shell acceptance phases."""

from __future__ import annotations

import base64
import binascii
import http.client
import json
import re
import socket
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from urllib.parse import urlsplit
from uuid import RFC_4122, UUID

from tools.web_shell.acceptance.web_shell_acceptance_contract import WebShellAcceptanceError
from tools.web_shell.runtime_harness.runtime import TrustedLaunch

HTTP_TIMEOUT_SECONDS = 8.0
MAX_RESPONSE_BYTES = 4 * 1024 * 1024
MAX_REQUEST_BYTES = 1024 * 1024
_HEADER_NAME = re.compile(r"[!#$%&'*+.^_`|~0-9A-Za-z-]+\Z")
_CALLER_FORBIDDEN_HEADERS = frozenset({"host", "content-length", "transfer-encoding", "connection"})


@dataclass(frozen=True, slots=True, repr=False)
class SecretText:
    _value: str = field(repr=False)

    @classmethod
    def parse(cls, value: object, *, label: str) -> SecretText:
        if (
            type(value) is not str
            or not 16 <= len(value) <= 4_096
            or value != value.strip()
            or any(ord(character) < 0x21 or ord(character) > 0x7E for character in value)
        ):
            raise WebShellAcceptanceError(f"{label} was invalid")
        return cls(value)

    def bearer(self) -> str:
        return f"Bearer {self._value}"

    def raw(self) -> str:
        return self._value

    def __repr__(self) -> str:
        return "SecretText(<redacted>)"


@dataclass(frozen=True, slots=True, repr=False)
class ResponseSecretCustody:
    """Validated response secrets retained only for bounded disclosure scans."""

    _values: tuple[SecretText, ...] = field(repr=False)

    @classmethod
    def parse(
        cls,
        values: tuple[object, ...],
        *,
        label: str,
    ) -> ResponseSecretCustody:
        if type(values) is not tuple or not values or len(values) > 8:
            raise WebShellAcceptanceError(f"{label} custody was invalid")
        parsed = tuple(SecretText.parse(value, label=f"{label} material") for value in values)
        if len({value.raw() for value in parsed}) != len(parsed):
            raise WebShellAcceptanceError(f"{label} custody was invalid")
        return cls(parsed)

    def appears_in(self, contents: bytes) -> bool:
        if type(contents) is not bytes:
            raise WebShellAcceptanceError("response secret disclosure scan was invalid")
        return any(value.raw().encode("ascii") in contents for value in self._values)

    def __repr__(self) -> str:
        return "ResponseSecretCustody(<redacted>)"


@dataclass(frozen=True, slots=True, repr=False)
class HttpObservation:
    status: int
    headers: tuple[tuple[str, str], ...]
    body: bytes = field(repr=False)

    def header(self, name: str) -> str | None:
        found = [value for key, value in self.headers if key.casefold() == name.casefold()]
        if len(found) > 1:
            raise WebShellAcceptanceError("Web Shell returned an ambiguous HTTP header")
        return found[0] if found else None

    def require_no_store(self) -> None:
        value = self.header("Cache-Control")
        directives = {item.strip().casefold() for item in (value or "").split(",")}
        if "no-store" not in directives:
            raise WebShellAcceptanceError("Web Shell returned cacheable phase material")

    def json_object(self) -> dict[str, object]:
        try:
            value = json.loads(
                self.body.decode("utf-8"),
                object_pairs_hook=_unique_object,
                parse_constant=_reject_number,
                parse_float=_reject_number,
            )
        except (RecursionError, UnicodeDecodeError, ValueError, json.JSONDecodeError) as exc:
            raise WebShellAcceptanceError("Web Shell returned invalid JSON") from exc
        if type(value) is not dict:
            raise WebShellAcceptanceError("Web Shell returned an invalid JSON object")
        return value

    def __repr__(self) -> str:
        return f"HttpObservation(status={self.status}, headers=<bounded>, body=<private>)"


@dataclass(frozen=True, slots=True, repr=False)
class ReattachmentProof:
    """One browser-signed proof whose representation never exposes its material."""

    _payload: dict[str, object] = field(repr=False)

    @classmethod
    def parse(cls, value: object, *, expected_origin: str) -> ReattachmentProof:
        if type(value) is not dict or set(value) != {
            "schema_id",
            "schema_version",
            "reattachment_id",
            "shell_origin",
            "nonce",
            "issued_at",
            "expires_at",
            "mac",
        }:
            raise WebShellAcceptanceError("browser reattachment proof was invalid")
        issued = _timestamp(value.get("issued_at"), label="proof issued timestamp")
        expires = _timestamp(value.get("expires_at"), label="proof expiry timestamp")
        if (
            value.get("schema_id") != "shell.session_reattachment_proof.v1"
            or value.get("schema_version") != 1
            or value.get("shell_origin") != expected_origin
            or not _canonical_base64url_32(value.get("nonce"))
            or not _hmac_sha256(value.get("mac"))
            or expires - issued != timedelta(seconds=30)
        ):
            raise WebShellAcceptanceError("browser reattachment proof was invalid")
        _uuid(value.get("reattachment_id"), label="reattachment")
        return cls(dict(value))

    def body(self) -> bytes:
        return _json_bytes(self._payload)

    def appears_in(self, contents: bytes) -> bool:
        if type(contents) is not bytes:
            raise WebShellAcceptanceError("reattachment disclosure scan was invalid")
        return any(
            value.encode("ascii") in contents
            for value in self._payload.values()
            if type(value) is str
        )

    def __repr__(self) -> str:
        return "ReattachmentProof(<redacted>)"


def request(
    origin: str,
    method: str,
    target: str,
    *,
    body: bytes = b"",
    headers: dict[str, str] | None = None,
    maximum_response_bytes: int = MAX_RESPONSE_BYTES,
) -> HttpObservation:
    host, port = _origin(origin)
    if (
        type(method) is not str
        or not method
        or not method.isascii()
        or not method.isupper()
        or type(target) is not str
        or not target.startswith("/")
        or not target.isascii()
        or len(target) > 8_192
        or "#" in target
        or any(ord(character) < 0x20 or ord(character) == 0x7F for character in target)
        or type(body) is not bytes
        or len(body) > MAX_REQUEST_BYTES
        or type(maximum_response_bytes) is not int
        or not 0 < maximum_response_bytes <= MAX_RESPONSE_BYTES
    ):
        raise WebShellAcceptanceError("Web Shell HTTP probe configuration was invalid")
    outbound = {"Host": f"{host}:{port}", **_validated_headers(headers)}
    connection = http.client.HTTPConnection(host, port, timeout=HTTP_TIMEOUT_SECONDS)
    try:
        connection.request(method, target, body=body, headers=outbound)
        response = connection.getresponse()
        contents = response.read(maximum_response_bytes + 1)
        if len(contents) > maximum_response_bytes:
            raise WebShellAcceptanceError("Web Shell HTTP response exceeded its bound")
        return HttpObservation(
            status=response.status,
            headers=tuple(response.getheaders()),
            body=contents,
        )
    except WebShellAcceptanceError:
        raise
    except (ConnectionError, OSError, TimeoutError, http.client.HTTPException) as exc:
        raise WebShellAcceptanceError("Web Shell HTTP probe failed") from exc
    finally:
        connection.close()


def raw_exchange(origin: str, contents: bytes, *, maximum_bytes: int = 64 * 1024) -> bytes:
    host, port = _origin(origin)
    if (
        type(contents) is not bytes
        or not contents
        or len(contents) > 128 * 1024
        or type(maximum_bytes) is not int
        or not 0 < maximum_bytes <= 1024 * 1024
    ):
        raise WebShellAcceptanceError("Web Shell raw probe configuration was invalid")
    received = bytearray()
    try:
        with socket.create_connection((host, port), timeout=HTTP_TIMEOUT_SECONDS) as connection:
            connection.settimeout(HTTP_TIMEOUT_SECONDS)
            connection.sendall(contents)
            connection.shutdown(socket.SHUT_WR)
            while len(received) <= maximum_bytes:
                chunk = connection.recv(min(4096, maximum_bytes + 1 - len(received)))
                if not chunk:
                    break
                received.extend(chunk)
    except (ConnectionError, OSError, TimeoutError) as exc:
        raise WebShellAcceptanceError("Web Shell raw HTTP probe failed") from exc
    if len(received) > maximum_bytes:
        raise WebShellAcceptanceError("Web Shell raw HTTP response exceeded its bound")
    return bytes(received)


def post_command_handoff(launch: TrustedLaunch) -> HttpObservation:
    return request(
        launch.origin,
        "POST",
        "/api/v1/shell/authority-handoff",
        body=_json_bytes({"handoff_code": launch.command_handoff}),
        headers={"Content-Type": "application/json", "Accept": "application/json"},
    )


def redeem_command_handoff(launch: TrustedLaunch) -> SecretText:
    response = post_command_handoff(launch)
    response.require_no_store()
    value = response.json_object()
    if response.status != 200 or set(value) != {"authorization_scheme", "authority_token"}:
        raise WebShellAcceptanceError("installed command handoff redemption failed")
    if value.get("authorization_scheme") != "Bearer":
        raise WebShellAcceptanceError("installed command handoff scheme was invalid")
    return SecretText.parse(value.get("authority_token"), label="command authority")


def redeem_presenter_handoff(
    launch: TrustedLaunch,
    authority: SecretText,
    *,
    origin: str | None = None,
) -> HttpObservation:
    return request(
        launch.origin,
        "POST",
        "/api/v1/shell/presenter-sessions",
        body=_json_bytes(
            {
                "schema_id": "agent.run.web_shell_presenter_bootstrap.v1",
                "schema_version": 1,
                "handoff_code": launch.presenter_handoff,
            }
        ),
        headers={
            "Authorization": authority.bearer(),
            "Content-Type": "application/json",
            "Accept": "application/json",
            "Origin": launch.origin if origin is None else origin,
        },
    )


def require_presenter_session(
    response: HttpObservation,
    *,
    expected_origin: str,
) -> ResponseSecretCustody:
    response.require_no_store()
    value = response.json_object()
    _require_presenter_payload(value, expected_origin=expected_origin)
    if response.status != 201:
        raise WebShellAcceptanceError("installed presenter handoff redemption failed")
    return ResponseSecretCustody.parse(
        (value.get("presenter_session_key"),),
        label="presenter response",
    )


def post_reattachment_proof(
    origin: str,
    proof: ReattachmentProof,
    *,
    request_origin: str | None = None,
) -> HttpObservation:
    if type(proof) is not ReattachmentProof:
        raise WebShellAcceptanceError("reattachment proof custody was invalid")
    return request(
        origin,
        "POST",
        "/api/v1/shell/session-reattachments/proofs",
        body=proof.body(),
        headers={
            "Content-Type": "application/json",
            "Accept": "application/json",
            "Origin": origin if request_origin is None else request_origin,
        },
    )


def require_reattachment_result(
    response: HttpObservation,
    *,
    expected_origin: str,
) -> ResponseSecretCustody:
    response.require_no_store()
    value = response.json_object()
    if (
        response.status != 200
        or set(value)
        != {
            "schema_id",
            "schema_version",
            "authorization_scheme",
            "authority_token",
            "presenter_session",
            "reattachment",
        }
        or value.get("schema_id") != "shell.session_reattachment_result.v1"
        or value.get("schema_version") != 1
        or value.get("authorization_scheme") != "Bearer"
    ):
        raise WebShellAcceptanceError("installed Shell reattachment result was invalid")
    authority = SecretText.parse(
        value.get("authority_token"),
        label="reattached command authority",
    )
    presenter = value.get("presenter_session")
    material = value.get("reattachment")
    if type(presenter) is not dict or type(material) is not dict:
        raise WebShellAcceptanceError("installed Shell reattachment result was invalid")
    presenter_times = _require_presenter_payload(
        presenter,
        expected_origin=expected_origin,
    )
    material_times = _require_reattachment_material(
        material,
        expected_origin=expected_origin,
    )
    if presenter_times != material_times:
        raise WebShellAcceptanceError("installed Shell reattachment result was invalid")
    return ResponseSecretCustody.parse(
        (
            authority.raw(),
            presenter.get("presenter_session_key"),
            material.get("reattachment_key"),
        ),
        label="reattachment response",
    )


def create_agent_session(
    launch: TrustedLaunch,
    authority: SecretText,
) -> tuple[str, HttpObservation]:
    response = request(
        launch.origin,
        "POST",
        "/api/v1/agent-sessions",
        body=b"{}",
        headers={
            "Authorization": authority.bearer(),
            "Content-Type": "application/json",
            "Accept": "application/json",
            "Idempotency-Key": "00000000-0000-4000-8000-000000000001",
        },
    )
    response.require_no_store()
    value = response.json_object()
    session = value.get("session")
    identifier = session.get("session_id") if type(session) is dict else None
    if (
        response.status != 201
        or set(value) != {"session", "duplicate"}
        or value["duplicate"] is not False
        or type(session) is not dict
        or set(session)
        != {
            "session_id",
            "title",
            "created_at",
            "updated_at",
            "turn_count",
            "latest_turn_id",
            "latest_turn_state",
            "active_turn_id",
            "active_turn_state",
            "archived",
            "revision",
        }
        or type(session.get("title")) is not str
        or not 1 <= len(session["title"]) <= 160
        or session.get("turn_count") != 0
        or session.get("latest_turn_id") is not None
        or session.get("latest_turn_state") is not None
        or session.get("active_turn_id") is not None
        or session.get("active_turn_state") is not None
        or session.get("archived") is not False
        or type(session.get("revision")) is not int
        or session["revision"] < 1
    ):
        raise WebShellAcceptanceError("installed agent session creation failed")
    created = _timestamp(
        session["created_at"], label="agent session creation timestamp", milliseconds=True
    )
    updated = _timestamp(
        session["updated_at"], label="agent session update timestamp", milliseconds=True
    )
    if created != updated:
        raise WebShellAcceptanceError("installed agent session creation failed")
    return _uuid(identifier, label="agent session"), response


def _origin(value: str) -> tuple[str, int]:
    if type(value) is not str:
        raise WebShellAcceptanceError("Web Shell HTTP origin was invalid")
    try:
        parsed = urlsplit(value)
        port = parsed.port
    except ValueError as exc:
        raise WebShellAcceptanceError("Web Shell HTTP origin was invalid") from exc
    if (
        parsed.scheme != "http"
        or parsed.hostname != "127.0.0.1"
        or port is None
        or parsed.netloc != f"127.0.0.1:{port}"
        or parsed.path not in {"", "/"}
        or parsed.query
        or parsed.fragment
        or parsed.username is not None
        or parsed.password is not None
    ):
        raise WebShellAcceptanceError("Web Shell HTTP origin was invalid")
    return "127.0.0.1", port


def _json_bytes(value: object) -> bytes:
    try:
        return json.dumps(
            value,
            allow_nan=False,
            ensure_ascii=True,
            separators=(",", ":"),
            sort_keys=True,
        ).encode("ascii")
    except (RecursionError, TypeError, ValueError) as exc:
        raise WebShellAcceptanceError("Web Shell probe JSON was invalid") from exc


def _validated_headers(headers: dict[str, str] | None) -> dict[str, str]:
    if headers is None:
        return {}
    if type(headers) is not dict or len(headers) > 32:
        raise WebShellAcceptanceError("Web Shell HTTP probe headers were invalid")
    captured: dict[str, str] = {}
    size = 0
    for name, value in headers.items():
        if (
            type(name) is not str
            or _HEADER_NAME.fullmatch(name) is None
            or name.casefold() in _CALLER_FORBIDDEN_HEADERS
            or type(value) is not str
            or not value
            or value != value.strip()
            or not value.isascii()
            or any(ord(character) < 0x20 or ord(character) == 0x7F for character in value)
        ):
            raise WebShellAcceptanceError("Web Shell HTTP probe headers were invalid")
        size += len(name) + len(value) + 4
        if size > 64 * 1024:
            raise WebShellAcceptanceError("Web Shell HTTP probe headers were invalid")
        captured[name] = value
    return captured


def _uuid(value: object, *, label: str) -> str:
    if type(value) is not str:
        raise WebShellAcceptanceError(f"{label} identity was invalid")
    try:
        parsed = UUID(value)
    except ValueError as exc:
        raise WebShellAcceptanceError(f"{label} identity was invalid") from exc
    if str(parsed) != value or parsed.variant != RFC_4122:
        raise WebShellAcceptanceError(f"{label} identity was invalid")
    return value


def _require_presenter_payload(
    value: Mapping[str, object],
    *,
    expected_origin: str,
) -> tuple[datetime, datetime]:
    if set(value) != {
        "schema_id",
        "schema_version",
        "presenter_session_id",
        "presenter_session_key",
        "shell_origin",
        "actor_id",
        "authority_scope",
        "issued_at",
        "expires_at",
    }:
        raise WebShellAcceptanceError("installed presenter session was invalid")
    issued = _timestamp(value.get("issued_at"), label="presenter issued timestamp")
    expires = _timestamp(value.get("expires_at"), label="presenter expiry timestamp")
    scope = value.get("authority_scope")
    if (
        value.get("schema_id") != "agent.run.web_shell_presenter_session.v1"
        or value.get("schema_version") != 1
        or value.get("shell_origin") != expected_origin
        or value.get("actor_id") != "local.node.operator"
        or not _canonical_base64url_32(value.get("presenter_session_key"))
        or type(scope) is not str
        or not scope
        or scope != scope.strip()
        or "\0" in scope
        or not _bounded_utf8(scope, maximum=8_192)
        or expires - issued != timedelta(seconds=28_800)
    ):
        raise WebShellAcceptanceError("installed presenter session was invalid")
    _uuid(value.get("presenter_session_id"), label="presenter session")
    return issued, expires


def _require_reattachment_material(
    value: Mapping[str, object],
    *,
    expected_origin: str,
) -> tuple[datetime, datetime]:
    if set(value) != {
        "schema_id",
        "schema_version",
        "reattachment_id",
        "reattachment_key",
        "shell_origin",
        "issued_at",
        "expires_at",
    }:
        raise WebShellAcceptanceError("installed reattachment material was invalid")
    issued = _timestamp(value.get("issued_at"), label="reattachment issued timestamp")
    expires = _timestamp(value.get("expires_at"), label="reattachment expiry timestamp")
    if (
        value.get("schema_id") != "shell.session_reattachment.v1"
        or value.get("schema_version") != 1
        or value.get("shell_origin") != expected_origin
        or not _canonical_base64url_32(value.get("reattachment_key"))
        or expires <= issued
    ):
        raise WebShellAcceptanceError("installed reattachment material was invalid")
    _uuid(value.get("reattachment_id"), label="reattachment")
    return issued, expires


def _timestamp(value: object, *, label: str, milliseconds: bool = False) -> datetime:
    if type(value) is not str:
        raise WebShellAcceptanceError(f"{label} was invalid")
    precision = "%Y-%m-%dT%H:%M:%S.%fZ" if milliseconds else "%Y-%m-%dT%H:%M:%SZ"
    try:
        parsed = datetime.strptime(value, precision).replace(tzinfo=UTC)
    except ValueError as exc:
        raise WebShellAcceptanceError(f"{label} was invalid") from exc
    canonical = parsed.strftime("%Y-%m-%dT%H:%M:%S")
    if milliseconds:
        canonical += f".{parsed.microsecond // 1000:03d}"
    if canonical + "Z" != value:
        raise WebShellAcceptanceError(f"{label} was invalid")
    return parsed


def _canonical_base64url_32(value: object) -> bool:
    if type(value) is not str or len(value) != 43:
        return False
    try:
        decoded = base64.b64decode(value + "=", altchars=b"-_", validate=True)
    except binascii.Error, ValueError:
        return False
    return (
        len(decoded) == 32
        and base64.urlsafe_b64encode(decoded).rstrip(b"=").decode("ascii") == value
    )


def _bounded_utf8(value: str, *, maximum: int) -> bool:
    try:
        return len(value.encode("utf-8", errors="strict")) <= maximum
    except UnicodeEncodeError:
        return False


def _hmac_sha256(value: object) -> bool:
    return (
        type(value) is str
        and value.startswith("hmac-sha256:")
        and len(value) == 76
        and all(character in "0123456789abcdef" for character in value[12:])
    )


def _unique_object(pairs: list[tuple[str, object]]) -> dict[str, object]:
    result: dict[str, object] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate JSON key")
        result[key] = value
    return result


def _reject_number(value: str) -> object:
    raise ValueError(f"unsupported JSON number: {value}")


__all__ = (
    "HttpObservation",
    "ReattachmentProof",
    "ResponseSecretCustody",
    "SecretText",
    "create_agent_session",
    "post_command_handoff",
    "post_reattachment_proof",
    "raw_exchange",
    "redeem_command_handoff",
    "redeem_presenter_handoff",
    "require_presenter_session",
    "require_reattachment_result",
    "request",
)
