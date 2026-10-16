from __future__ import annotations

import base64
import binascii
import json
import re
from datetime import UTC, datetime, timedelta
from typing import Annotated, NoReturn
from uuid import RFC_4122, UUID

from fastapi import APIRouter, Depends, Header, HTTPException, Request
from fastapi.responses import JSONResponse

from branespace.kernel.domain.governance.http_command_authority import (
    LocalHttpCommandAuthorityDecision,
)
from branespace.kernel.domain.substrate.json_values import (
    JsonValueValidationError,
    json_object_without_duplicate_keys,
)
from branespace.surfaces.http.application.dependencies import get_http_services
from branespace.surfaces.http.application.services import HttpServices
from branespace.surfaces.http.application.update_admission import update_continuation
from branespace.surfaces.http.features.governance.local_access.contracts import (
    ShellSessionReattachmentCommand,
    ShellSessionReattachmentMaterialProjection,
    ShellSessionReattachmentResultProjection,
    WebShellPresenterBootstrapCommand,
    WebShellPresenterSessionProjection,
)

router = APIRouter(tags=["web-shell-presenter"])

NO_STORE_HEADERS = {"Cache-Control": "no-store"}
WEB_SHELL_PRESENTER_BOOTSTRAP_SCHEMA_ID = "agent.run.web_shell_presenter_bootstrap.v1"
WEB_SHELL_PRESENTER_SESSION_SCHEMA_ID = "agent.run.web_shell_presenter_session.v1"
WEB_SHELL_PRESENTER_SCHEMA_VERSION = 1
WEB_SHELL_PRESENTER_BOOTSTRAP_MAX_BODY_BYTES = 16_384
WEB_SHELL_PRESENTER_ACTOR_ID = "local.node.operator"
WEB_SHELL_PRESENTER_SESSION_TTL_SECONDS = 28_800
SHELL_REATTACHMENT_REGISTRATION_SCHEMA_ID = "shell.session_reattachment_registration.v1"
SHELL_REATTACHMENT_MATERIAL_SCHEMA_ID = "shell.session_reattachment.v1"
SHELL_REATTACHMENT_PROOF_SCHEMA_ID = "shell.session_reattachment_proof.v1"
SHELL_REATTACHMENT_RESULT_SCHEMA_ID = "shell.session_reattachment_result.v1"
SHELL_REATTACHMENT_PROOF_TTL_SECONDS = 30
SHELL_REATTACHMENT_MAX_BODY_BYTES = 16_384

_BOOTSTRAP_FIELDS = frozenset({"schema_id", "schema_version", "handoff_code"})
_REATTACHMENT_REGISTRATION_FIELDS = frozenset(
    {"schema_id", "schema_version", "presenter_session_id"}
)
_REATTACHMENT_PROOF_FIELDS = frozenset(
    {
        "schema_id",
        "schema_version",
        "reattachment_id",
        "shell_origin",
        "nonce",
        "issued_at",
        "expires_at",
        "mac",
    }
)
_CANONICAL_BASE64URL_32 = re.compile(r"^[A-Za-z0-9_-]{43}$", re.ASCII)
_HMAC_SHA256 = re.compile(r"^hmac-sha256:[0-9a-f]{64}$", re.ASCII)


@router.post("/api/v1/shell/presenter-sessions")
@update_continuation
async def post_web_shell_presenter_session(
    request: Request,
    services: Annotated[HttpServices, Depends(get_http_services)],
    authorization: Annotated[list[str] | None, Header(alias="Authorization")] = None,
    origin: Annotated[list[str] | None, Header(alias="Origin")] = None,
) -> JSONResponse:
    authority_scope = require_authority(services, authorization)
    shell_origin = require_exact_origin(origin)
    command = require_presenter_bootstrap_command(services)
    try:
        origin_accepted = command.accepts_shell_origin(shell_origin=shell_origin)
    except Exception:
        raise_http_error(503, "Web Shell presenter bootstrap is unavailable.")
    if type(origin_accepted) is not bool:
        raise_http_error(503, "Web Shell presenter bootstrap is unavailable.")
    if not origin_accepted:
        raise_http_error(401, "Trusted Web Shell Origin is required.")

    bootstrap_payload = await parse_bounded_bootstrap_body(request)
    try:
        projection = command.redeem(
            authority_scope=authority_scope,
            shell_origin=shell_origin,
            bootstrap_payload=bootstrap_payload,
        )
    except Exception:
        raise_http_error(503, "Web Shell presenter bootstrap is unavailable.")
    if projection is None:
        raise_http_error(401, "Web Shell presenter bootstrap was rejected.")
    if type(projection) is not WebShellPresenterSessionProjection:
        raise_http_error(503, "Web Shell presenter bootstrap is unavailable.")
    if not _is_exact_session_projection(
        projection,
        shell_origin=shell_origin,
        authority_scope=authority_scope,
    ):
        raise_http_error(503, "Web Shell presenter bootstrap is unavailable.")

    return JSONResponse(
        status_code=201,
        headers=dict(NO_STORE_HEADERS),
        content={
            "schema_id": projection.schema_id,
            "schema_version": projection.schema_version,
            "presenter_session_id": projection.presenter_session_id,
            "presenter_session_key": projection.presenter_session_key,
            "shell_origin": projection.shell_origin,
            "actor_id": projection.actor_id,
            "authority_scope": projection.authority_scope,
            "issued_at": projection.issued_at,
            "expires_at": projection.expires_at,
        },
    )


@router.post("/api/v1/shell/session-reattachments")
async def post_shell_session_reattachment_registration(
    request: Request,
    services: Annotated[HttpServices, Depends(get_http_services)],
    authorization: Annotated[list[str] | None, Header(alias="Authorization")] = None,
    origin: Annotated[list[str] | None, Header(alias="Origin")] = None,
) -> JSONResponse:
    authority_scope = require_authority(services, authorization)
    shell_origin = require_exact_origin(origin)
    command = require_reattachment_command(services)
    require_accepted_reattachment_origin(command, shell_origin=shell_origin)
    body = await parse_bounded_reattachment_body(request)
    if (
        set(body) != _REATTACHMENT_REGISTRATION_FIELDS
        or body.get("schema_id") != SHELL_REATTACHMENT_REGISTRATION_SCHEMA_ID
        or type(body.get("schema_version")) is not int
        or body.get("schema_version") != WEB_SHELL_PRESENTER_SCHEMA_VERSION
        or not _is_canonical_uuid(body.get("presenter_session_id"))
    ):
        raise_http_error(422, "Shell reattachment registration fields are invalid.")
    try:
        projection = command.register(
            authority_scope=authority_scope,
            shell_origin=shell_origin,
            presenter_session_id=body["presenter_session_id"],
        )
    except Exception:
        raise_http_error(503, "Shell reattachment registration is unavailable.")
    if projection is None:
        raise_http_error(401, "Shell reattachment registration was rejected.")
    if not _is_exact_reattachment_material(projection, shell_origin=shell_origin):
        raise_http_error(503, "Shell reattachment registration is unavailable.")
    return JSONResponse(
        status_code=201,
        headers=dict(NO_STORE_HEADERS),
        content=_reattachment_material_content(projection),
    )


@router.post("/api/v1/shell/session-reattachments/proofs")
@update_continuation
async def post_shell_session_reattachment_proof(
    request: Request,
    services: Annotated[HttpServices, Depends(get_http_services)],
    origin: Annotated[list[str] | None, Header(alias="Origin")] = None,
) -> JSONResponse:
    shell_origin = require_exact_origin(origin)
    command = require_reattachment_command(services)
    require_accepted_reattachment_origin(command, shell_origin=shell_origin)
    body = await parse_bounded_reattachment_body(request)
    if not _is_exact_reattachment_proof(body, shell_origin=shell_origin):
        raise_http_error(422, "Shell reattachment proof fields are invalid.")
    try:
        projection = command.reattach(
            shell_origin=shell_origin,
            proof_payload=body,
        )
    except Exception:
        raise_http_error(503, "Shell reattachment is unavailable.")
    if projection is None:
        raise_http_error(401, "Shell reattachment was rejected.")
    if not _is_exact_reattachment_result(projection, shell_origin=shell_origin):
        raise_http_error(503, "Shell reattachment is unavailable.")
    return JSONResponse(
        status_code=200,
        headers=dict(NO_STORE_HEADERS),
        content={
            "schema_id": projection.schema_id,
            "schema_version": projection.schema_version,
            "authorization_scheme": projection.authorization_scheme,
            "authority_token": projection.authority_token,
            "presenter_session": _presenter_session_content(projection.presenter_session),
            "reattachment": _reattachment_material_content(projection.reattachment),
        },
    )


def require_authority(
    services: HttpServices,
    authorization: list[str] | None,
) -> str:
    verifier = services.local_http_command_authority_verifier
    if verifier is None:
        raise_http_error(503, "Local HTTP command authority verifier was not configured.")
    if type(authorization) is not list or len(authorization) != 1:
        raise_http_error(401, "Exactly one Authorization header is required.")
    authorization_header = authorization[0]
    if type(authorization_header) is not str:
        raise_http_error(401, "Exactly one Authorization header is required.")
    try:
        decision = verifier.verify(authorization_header=authorization_header)
    except Exception:
        raise_http_error(503, "Local HTTP command authority verifier is unavailable.")
    if type(decision) is not LocalHttpCommandAuthorityDecision:
        raise_http_error(503, "Local HTTP command authority verifier is unavailable.")
    if not decision.allowed:
        raise_http_error(401, "Local HTTP command authority is required.")
    if type(decision.authority_scope) is not str:
        raise_http_error(503, "Local HTTP command authority scope was not configured.")
    return decision.authority_scope


def require_exact_origin(origin: list[str] | None) -> str:
    if type(origin) is not list or len(origin) != 1 or type(origin[0]) is not str:
        raise_http_error(401, "Exactly one trusted Web Shell Origin header is required.")
    candidate = origin[0]
    if (
        not candidate
        or candidate != candidate.strip()
        or any(character.isspace() for character in candidate)
    ):
        raise_http_error(401, "Exactly one trusted Web Shell Origin header is required.")
    return candidate


def require_presenter_bootstrap_command(
    services: HttpServices,
) -> WebShellPresenterBootstrapCommand:
    command = services.web_shell_presenter_bootstrap_command
    if command is None:
        raise_http_error(503, "Web Shell presenter bootstrap was not configured.")
    return command


def require_reattachment_command(
    services: HttpServices,
) -> ShellSessionReattachmentCommand:
    command = services.shell_session_reattachment_command
    if command is None:
        raise_http_error(503, "Shell reattachment was not configured.")
    return command


def require_accepted_reattachment_origin(
    command: ShellSessionReattachmentCommand,
    *,
    shell_origin: str,
) -> None:
    try:
        accepted = command.accepts_shell_origin(shell_origin=shell_origin)
    except Exception:
        raise_http_error(503, "Shell reattachment is unavailable.")
    if type(accepted) is not bool:
        raise_http_error(503, "Shell reattachment is unavailable.")
    if not accepted:
        raise_http_error(401, "Trusted Web Shell Origin is required.")


async def parse_bounded_bootstrap_body(request: Request) -> dict[str, object]:
    body = bytearray()
    decoded: str | None = None
    try:
        try:
            async for chunk in request.stream():
                if type(chunk) is not bytes:
                    raise ValueError("request body chunk is invalid")
                if len(body) + len(chunk) > WEB_SHELL_PRESENTER_BOOTSTRAP_MAX_BODY_BYTES:
                    raise_http_error(413, "Web Shell presenter bootstrap body is too large.")
                body.extend(chunk)
        except HTTPException:
            raise
        except Exception:
            raise_http_error(400, "Malformed JSON request body.")

        if not body:
            raise_http_error(400, "Malformed JSON request body.")
        try:
            decoded = bytes(body).decode("utf-8", errors="strict")
            parsed = json.loads(
                decoded,
                object_pairs_hook=json_object_without_duplicate_keys,
                parse_float=_reject_json_number,
                parse_constant=_reject_json_number,
            )
        except JsonValueValidationError:
            raise_http_error(422, "JSON object keys must be unique.")
        except _RejectedJsonNumber:
            raise_http_error(422, "JSON numbers must be integers.")
        except UnicodeDecodeError, json.JSONDecodeError, RecursionError:
            raise_http_error(400, "Malformed JSON request body.")
        except HTTPException:
            raise
        except Exception:
            raise_http_error(400, "Malformed JSON request body.")

        if type(parsed) is not dict or any(type(key) is not str for key in parsed):
            raise_http_error(422, "Web Shell presenter bootstrap must be an exact object.")
        if set(parsed) != _BOOTSTRAP_FIELDS:
            raise_http_error(422, "Web Shell presenter bootstrap fields are invalid.")
        if parsed["schema_id"] != WEB_SHELL_PRESENTER_BOOTSTRAP_SCHEMA_ID:
            raise_http_error(422, "Web Shell presenter bootstrap schema is unsupported.")
        if (
            type(parsed["schema_version"]) is not int
            or parsed["schema_version"] != WEB_SHELL_PRESENTER_SCHEMA_VERSION
        ):
            raise_http_error(422, "Web Shell presenter bootstrap schema is unsupported.")
        if not _is_canonical_base64url_32(parsed["handoff_code"]):
            raise_http_error(422, "Web Shell presenter handoff code is invalid.")
        return parsed
    finally:
        decoded = None
        for index in range(len(body)):
            body[index] = 0
        body.clear()


async def parse_bounded_reattachment_body(request: Request) -> dict[str, object]:
    body = bytearray()
    decoded: str | None = None
    try:
        try:
            async for chunk in request.stream():
                if type(chunk) is not bytes:
                    raise ValueError("request body chunk is invalid")
                if len(body) + len(chunk) > SHELL_REATTACHMENT_MAX_BODY_BYTES:
                    raise_http_error(413, "Shell reattachment body is too large.")
                body.extend(chunk)
        except HTTPException:
            raise
        except Exception:
            raise_http_error(400, "Malformed JSON request body.")
        if not body:
            raise_http_error(400, "Malformed JSON request body.")
        try:
            decoded = bytes(body).decode("utf-8", errors="strict")
            parsed = json.loads(
                decoded,
                object_pairs_hook=json_object_without_duplicate_keys,
                parse_float=_reject_json_number,
                parse_constant=_reject_json_number,
            )
        except JsonValueValidationError:
            raise_http_error(422, "JSON object keys must be unique.")
        except _RejectedJsonNumber:
            raise_http_error(422, "JSON numbers must be integers.")
        except UnicodeDecodeError, json.JSONDecodeError, RecursionError:
            raise_http_error(400, "Malformed JSON request body.")
        except HTTPException:
            raise
        except Exception:
            raise_http_error(400, "Malformed JSON request body.")
        if type(parsed) is not dict or any(type(key) is not str for key in parsed):
            raise_http_error(422, "Shell reattachment must be an exact object.")
        return parsed
    finally:
        decoded = None
        for index in range(len(body)):
            body[index] = 0
        body.clear()


def _is_canonical_base64url_32(value: object) -> bool:
    if type(value) is not str or _CANONICAL_BASE64URL_32.fullmatch(value) is None:
        return False
    try:
        decoded = base64.b64decode(value + "=", altchars=b"-_", validate=True)
    except binascii.Error, ValueError:
        return False
    return (
        len(decoded) == 32
        and base64.urlsafe_b64encode(decoded).rstrip(b"=").decode("ascii") == value
    )


def _is_exact_session_projection(
    projection: WebShellPresenterSessionProjection,
    *,
    shell_origin: str,
    authority_scope: str,
) -> bool:
    if (
        projection.schema_id != WEB_SHELL_PRESENTER_SESSION_SCHEMA_ID
        or type(projection.schema_version) is not int
        or projection.schema_version != WEB_SHELL_PRESENTER_SCHEMA_VERSION
        or not _is_canonical_uuid(projection.presenter_session_id)
        or not _is_canonical_base64url_32(projection.presenter_session_key)
        or type(projection.shell_origin) is not str
        or projection.shell_origin != shell_origin
        or type(projection.actor_id) is not str
        or projection.actor_id != WEB_SHELL_PRESENTER_ACTOR_ID
        or type(projection.authority_scope) is not str
        or projection.authority_scope != authority_scope
    ):
        return False
    issued_at = _parse_canonical_timestamp(projection.issued_at)
    expires_at = _parse_canonical_timestamp(projection.expires_at)
    return (
        issued_at is not None
        and expires_at is not None
        and expires_at > issued_at
        and expires_at - issued_at == timedelta(seconds=WEB_SHELL_PRESENTER_SESSION_TTL_SECONDS)
    )


def _is_exact_reattachment_material(
    projection: object,
    *,
    shell_origin: str,
) -> bool:
    if type(projection) is not ShellSessionReattachmentMaterialProjection:
        return False
    issued = _parse_canonical_timestamp(projection.issued_at)
    expires = _parse_canonical_timestamp(projection.expires_at)
    return (
        projection.schema_id == SHELL_REATTACHMENT_MATERIAL_SCHEMA_ID
        and type(projection.schema_version) is int
        and projection.schema_version == WEB_SHELL_PRESENTER_SCHEMA_VERSION
        and _is_canonical_uuid(projection.reattachment_id)
        and _is_canonical_base64url_32(projection.reattachment_key)
        and projection.shell_origin == shell_origin
        and issued is not None
        and expires is not None
        and issued < expires
    )


def _is_exact_reattachment_proof(
    payload: dict[str, object],
    *,
    shell_origin: str,
) -> bool:
    if set(payload) != _REATTACHMENT_PROOF_FIELDS:
        return False
    issued = _parse_canonical_timestamp(payload.get("issued_at"))
    expires = _parse_canonical_timestamp(payload.get("expires_at"))
    return (
        payload.get("schema_id") == SHELL_REATTACHMENT_PROOF_SCHEMA_ID
        and type(payload.get("schema_version")) is int
        and payload.get("schema_version") == WEB_SHELL_PRESENTER_SCHEMA_VERSION
        and _is_canonical_uuid(payload.get("reattachment_id"))
        and payload.get("shell_origin") == shell_origin
        and _is_canonical_base64url_32(payload.get("nonce"))
        and issued is not None
        and expires is not None
        and expires - issued == timedelta(seconds=SHELL_REATTACHMENT_PROOF_TTL_SECONDS)
        and type(payload.get("mac")) is str
        and _HMAC_SHA256.fullmatch(payload["mac"]) is not None
    )


def _is_exact_reattachment_result(
    projection: object,
    *,
    shell_origin: str,
) -> bool:
    return (
        type(projection) is ShellSessionReattachmentResultProjection
        and projection.schema_id == SHELL_REATTACHMENT_RESULT_SCHEMA_ID
        and type(projection.schema_version) is int
        and projection.schema_version == WEB_SHELL_PRESENTER_SCHEMA_VERSION
        and projection.authorization_scheme == "Bearer"
        and type(projection.authority_token) is str
        and bool(projection.authority_token)
        and projection.authority_token == projection.authority_token.strip()
        and not any(character.isspace() for character in projection.authority_token)
        and _is_exact_session_projection(
            projection.presenter_session,
            shell_origin=shell_origin,
            authority_scope=projection.presenter_session.authority_scope,
        )
        and _is_exact_reattachment_material(
            projection.reattachment,
            shell_origin=shell_origin,
        )
        and projection.presenter_session.issued_at == projection.reattachment.issued_at
        and projection.presenter_session.expires_at == projection.reattachment.expires_at
    )


def _presenter_session_content(
    projection: WebShellPresenterSessionProjection,
) -> dict[str, object]:
    return {
        "schema_id": projection.schema_id,
        "schema_version": projection.schema_version,
        "presenter_session_id": projection.presenter_session_id,
        "presenter_session_key": projection.presenter_session_key,
        "shell_origin": projection.shell_origin,
        "actor_id": projection.actor_id,
        "authority_scope": projection.authority_scope,
        "issued_at": projection.issued_at,
        "expires_at": projection.expires_at,
    }


def _reattachment_material_content(
    projection: ShellSessionReattachmentMaterialProjection,
) -> dict[str, object]:
    return {
        "schema_id": projection.schema_id,
        "schema_version": projection.schema_version,
        "reattachment_id": projection.reattachment_id,
        "reattachment_key": projection.reattachment_key,
        "shell_origin": projection.shell_origin,
        "issued_at": projection.issued_at,
        "expires_at": projection.expires_at,
    }


def _is_canonical_uuid(value: object) -> bool:
    if type(value) is not str or len(value) != 36:
        return False
    try:
        parsed = UUID(value)
    except AttributeError, ValueError:
        return False
    return str(parsed) == value and parsed.variant == RFC_4122


def _parse_canonical_timestamp(value: object) -> datetime | None:
    if type(value) is not str:
        return None
    try:
        parsed = datetime.strptime(value, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=UTC)
    except ValueError:
        return None
    if parsed.strftime("%Y-%m-%dT%H:%M:%SZ") != value:
        return None
    return parsed


class _RejectedJsonNumber(ValueError):
    pass


def _reject_json_number(_value: str) -> NoReturn:
    raise _RejectedJsonNumber


def raise_http_error(status_code: int, detail: str) -> NoReturn:
    raise HTTPException(
        status_code=status_code,
        detail=detail,
        headers=dict(NO_STORE_HEADERS),
    )


__all__ = ("router",)
