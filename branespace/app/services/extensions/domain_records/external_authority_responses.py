from __future__ import annotations

import base64
import hashlib
import hmac
import json
import secrets
from collections import OrderedDict
from collections.abc import Mapping
from contextlib import suppress
from dataclasses import dataclass, field
from pathlib import Path
from threading import Lock
from typing import Any

from branespace.app.services.governance.capabilities.invocations.results import (
    _close_escaped_provider_return,
    _is_escaped_provider_return,
    provider_payload_contains_revealed_secret,
)
from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes
from branespace.kernel.domain.domain_records.external_authority import (
    DOMAIN_RECORD_EXTERNAL_AUTHORITY_REQUEST_SCHEMA_ID,
    DOMAIN_RECORD_EXTERNAL_AUTHORITY_RESPONSE_SCHEMA_ID,
    DomainRecordExternalAuthorityRequest,
    DomainRecordExternalAuthorityResponse,
    DomainRecordExternalAuthorityScope,
    validate_domain_record_external_authority_response_for_request,
)
from branespace.kernel.domain.extensions.domain_records import (
    DomainRecordTypeDeclaration,
    project_domain_record_text,
    validate_domain_record_document,
)

from .external_authority_values import (
    _MUTATION_OPERATIONS,
    _UNAVAILABLE_REASON,
    ExternalDomainRecordProjection,
    _ExternalDomainRecordRoutePreseal,
    _TombstonePreReadEvidence,
)

_CURSOR_PROTOCOL = "domain.records.external_authority.core_cursor.v1"


_MAX_CORE_CURSOR_ENTRIES = 4_096


_CORE_CURSOR_KEY = secrets.token_bytes(32)


_CORE_CURSOR_LOCK = Lock()


@dataclass(frozen=True, slots=True, repr=False)
class _CoreCursorEnvelope:
    protocol: str
    app_home: Path = field(repr=False)
    authority_scope_digest: str
    record_type_id: str
    declaration_digest: str
    provider_corpus_revision: int
    provider_cursor: str = field(repr=False)


_CORE_CURSOR_ENTRIES: OrderedDict[str, _CoreCursorEnvelope] = OrderedDict()


def _validate_request_against_preseal(
    *,
    request: DomainRecordExternalAuthorityRequest,
    preseal: _ExternalDomainRecordRoutePreseal,
) -> None:
    if type(request) is not DomainRecordExternalAuthorityRequest:
        raise TypeError
    payload = request.payload
    if request.operation in {"query", "read", *_MUTATION_OPERATIONS}:
        declaration = preseal.catalog.declarations_by_identity.get(
            (payload["record_type_id"], payload["declaration_digest"])
        )
        if declaration is None:
            raise ValueError
        if request.operation in {"create", "replace"}:
            document = json.loads(payload["document_json"])
            validate_domain_record_document(declaration, document)
            project_domain_record_text(declaration, document)


def _request_for_provider(
    request: DomainRecordExternalAuthorityRequest,
    *,
    app_home: Path,
    scope: DomainRecordExternalAuthorityScope,
) -> tuple[
    DomainRecordExternalAuthorityRequest,
    _CoreCursorEnvelope | None,
]:
    if request.operation != "query" or "cursor" not in request.payload:
        return DomainRecordExternalAuthorityRequest.from_payload(request.payload), None
    envelope = _unseal_core_cursor(
        request.payload["cursor"],
        app_home=app_home,
        authority_scope_digest=scope.digest,
        record_type_id=request.payload["record_type_id"],
        declaration_digest=request.payload["declaration_digest"],
    )
    payload = dict(request.payload)
    payload["cursor"] = envelope.provider_cursor
    return DomainRecordExternalAuthorityRequest.from_payload(payload), envelope


def _tombstone_pre_read_request(
    request: DomainRecordExternalAuthorityRequest,
) -> DomainRecordExternalAuthorityRequest:
    if request.operation != "tombstone":
        raise ValueError
    return DomainRecordExternalAuthorityRequest.from_payload(
        {
            "schema_version": 1,
            "operation": "read",
            "record_type_id": request.payload["record_type_id"],
            "declaration_digest": request.payload["declaration_digest"],
            "record_id": request.payload["record_id"],
        }
    )


def _validate_inbound_cursor_revision(
    response: DomainRecordExternalAuthorityResponse,
    *,
    inbound_cursor: _CoreCursorEnvelope | None,
) -> None:
    if inbound_cursor is None:
        return
    if (
        response.operation != "query"
        or response.payload["corpus_revision"] != inbound_cursor.provider_corpus_revision
    ):
        raise ValueError


def _response_for_host(
    response: DomainRecordExternalAuthorityResponse,
    *,
    app_home: Path,
    scope: DomainRecordExternalAuthorityScope,
) -> DomainRecordExternalAuthorityResponse:
    if response.operation != "query" or "cursor" not in response.payload:
        return DomainRecordExternalAuthorityResponse.from_payload(response.payload)
    payload = dict(response.payload)
    payload["cursor"] = _seal_core_cursor(
        app_home=app_home,
        authority_scope_digest=scope.digest,
        record_type_id=response.payload["record_type_id"],
        declaration_digest=response.payload["declaration_digest"],
        provider_corpus_revision=response.payload["corpus_revision"],
        provider_cursor=response.payload["cursor"],
    )
    return DomainRecordExternalAuthorityResponse.from_payload(payload)


def _seal_core_cursor(
    *,
    app_home: Path,
    authority_scope_digest: str,
    record_type_id: str,
    declaration_digest: str,
    provider_corpus_revision: int,
    provider_cursor: str,
) -> str:
    envelope = _CoreCursorEnvelope(
        protocol=_CURSOR_PROTOCOL,
        app_home=app_home,
        authority_scope_digest=authority_scope_digest,
        record_type_id=record_type_id,
        declaration_digest=declaration_digest,
        provider_corpus_revision=provider_corpus_revision,
        provider_cursor=provider_cursor,
    )
    for _attempt in range(8):
        token_id = base64.urlsafe_b64encode(secrets.token_bytes(32)).rstrip(b"=").decode("ascii")
        mac = hmac.digest(_CORE_CURSOR_KEY, token_id.encode("ascii"), "sha256").hex()
        token = f"{token_id}.{mac}"
        with _CORE_CURSOR_LOCK:
            if token_id in _CORE_CURSOR_ENTRIES:
                continue
            _CORE_CURSOR_ENTRIES[token_id] = envelope
            _CORE_CURSOR_ENTRIES.move_to_end(token_id)
            while len(_CORE_CURSOR_ENTRIES) > _MAX_CORE_CURSOR_ENTRIES:
                _CORE_CURSOR_ENTRIES.popitem(last=False)
            return token
    raise RuntimeError(_UNAVAILABLE_REASON)


def _unseal_core_cursor(
    cursor: Any,
    *,
    app_home: Path,
    authority_scope_digest: str,
    record_type_id: str,
    declaration_digest: str,
) -> _CoreCursorEnvelope:
    if type(cursor) is not str or len(cursor) != 108:
        raise ValueError
    token_id, separator, supplied_mac = cursor.partition(".")
    if (
        separator != "."
        or len(token_id) != 43
        or len(supplied_mac) != 64
        or any(character not in "0123456789abcdef" for character in supplied_mac)
    ):
        raise ValueError
    try:
        padding = "=" * (-len(token_id) % 4)
        decoded = base64.b64decode(token_id + padding, altchars=b"-_", validate=True)
    except UnicodeEncodeError, ValueError:
        raise ValueError from None
    if (
        len(decoded) != 32
        or base64.urlsafe_b64encode(decoded).rstrip(b"=").decode("ascii") != token_id
    ):
        raise ValueError
    expected_mac = hmac.digest(
        _CORE_CURSOR_KEY,
        token_id.encode("ascii"),
        "sha256",
    ).hex()
    if not hmac.compare_digest(expected_mac, supplied_mac):
        raise ValueError
    with _CORE_CURSOR_LOCK:
        envelope = _CORE_CURSOR_ENTRIES.get(token_id)
        if envelope is not None:
            _CORE_CURSOR_ENTRIES.move_to_end(token_id)
    if (
        type(envelope) is not _CoreCursorEnvelope
        or envelope.protocol != _CURSOR_PROTOCOL
        or envelope.app_home != app_home
        or envelope.authority_scope_digest != authority_scope_digest
        or envelope.record_type_id != record_type_id
        or envelope.declaration_digest != declaration_digest
    ):
        raise ValueError
    return envelope


def _validate_provider_trace(
    response: DomainRecordExternalAuthorityResponse,
    *,
    preseal: _ExternalDomainRecordRoutePreseal,
) -> None:
    trace = response.payload["provider_trace"]
    if (
        trace["provider_id"] != preseal.catalog.scope_inputs.provider_id
        or trace["provider_plugin_id"] != preseal.catalog.scope_inputs.provider_plugin_id
        or trace["request_schema"] != DOMAIN_RECORD_EXTERNAL_AUTHORITY_REQUEST_SCHEMA_ID
        or trace["response_schema"] != DOMAIN_RECORD_EXTERNAL_AUTHORITY_RESPONSE_SCHEMA_ID
    ):
        raise ValueError


def _validated_response_projections(
    response: DomainRecordExternalAuthorityResponse,
    *,
    preseal: _ExternalDomainRecordRoutePreseal,
) -> tuple[ExternalDomainRecordProjection, ...]:
    records = _response_records(response)
    stable_ids = tuple(record["record_id"] for record in records)
    version_ids = tuple(record["version_brane_id"] for record in records)
    if (
        len(set(stable_ids)) != len(stable_ids)
        or len(set(version_ids)) != len(version_ids)
        or not set(stable_ids).isdisjoint(version_ids)
    ):
        raise ValueError
    projections: list[ExternalDomainRecordProjection] = []
    for record in records:
        identity = (record["record_type_id"], record["declaration_digest"])
        declaration = preseal.catalog.declarations_by_identity.get(identity)
        if declaration is None:
            raise ValueError
        document = None
        label = summary = semantic_text = None
        content_digest = record["content_digest"]
        if "document_json" in record:
            decoded = json.loads(record["document_json"])
            document = validate_domain_record_document(declaration, decoded)
            content_digest = _canonical_record_content_digest(
                declaration,
                document,
            )
            if record["content_digest"] != content_digest:
                raise ValueError
            label, summary, semantic_text = project_domain_record_text(
                declaration,
                document,
            )
        projections.append(
            ExternalDomainRecordProjection(
                record_type_id=record["record_type_id"],
                declaration_digest=record["declaration_digest"],
                record_id=record["record_id"],
                lifecycle_state=record["lifecycle_state"],
                revision=record["revision"],
                version_brane_id=record["version_brane_id"],
                content_digest=content_digest,
                created_sequence=record["created_sequence"],
                created_at=record["created_at"],
                changed_sequence=record["changed_sequence"],
                changed_at=record["changed_at"],
                document=document,
                label=label,
                summary=summary,
                semantic_text=semantic_text,
            )
        )
    return tuple(projections)


def _validated_tombstone_pre_read(
    raw_response: Any,
    *,
    tombstone_request: DomainRecordExternalAuthorityRequest,
    read_request: DomainRecordExternalAuthorityRequest,
    preseal: _ExternalDomainRecordRoutePreseal,
    revealed_secret_values: frozenset[str],
) -> _TombstonePreReadEvidence:
    if tombstone_request.operation != "tombstone" or read_request.operation != "read":
        raise ValueError
    if _is_escaped_provider_return(raw_response):
        with suppress(BaseException):
            _close_escaped_provider_return(raw_response)
        raise ValueError
    response = (
        DomainRecordExternalAuthorityResponse.from_payload(raw_response.payload)
        if type(raw_response) is DomainRecordExternalAuthorityResponse
        else DomainRecordExternalAuthorityResponse.from_payload(raw_response)
    )
    validate_domain_record_external_authority_response_for_request(
        read_request,
        response,
    )
    _validate_provider_trace(response, preseal=preseal)
    if provider_payload_contains_revealed_secret(
        response.payload,
        revealed_secret_values=revealed_secret_values,
    ):
        raise ValueError
    projections = _validated_response_projections(response, preseal=preseal)
    if not response.payload["found"] or len(projections) != 1:
        raise ValueError
    record = response.payload["record"]
    if record["revision"] != tombstone_request.payload["expected_revision"]:
        raise ValueError
    return _TombstonePreReadEvidence(
        record_id=record["record_id"],
        revision=record["revision"],
        version_brane_id=record["version_brane_id"],
        content_digest=record["content_digest"],
        lifecycle_state=record["lifecycle_state"],
        created_sequence=record["created_sequence"],
        created_at=record["created_at"],
        changed_sequence=record["changed_sequence"],
        changed_at=record["changed_at"],
    )


def _validate_mutation_response_correlation(
    *,
    request: DomainRecordExternalAuthorityRequest,
    response: DomainRecordExternalAuthorityResponse,
    tombstone_pre_read: _TombstonePreReadEvidence | None,
) -> None:
    operation = request.operation
    if operation not in _MUTATION_OPERATIONS:
        return
    if operation == "tombstone" and tombstone_pre_read is None:
        raise ValueError
    if "record" not in response.payload:
        return
    record = response.payload["record"]
    if record["record_id"] == record["version_brane_id"]:
        raise ValueError
    if operation == "create":
        if (
            record["revision"] != 1
            or record["document_json"] != request.payload["document_json"]
            or record["created_sequence"] != record["changed_sequence"]
            or record["created_at"] != record["changed_at"]
        ):
            raise ValueError
        return
    if operation == "replace":
        if (
            record["revision"] != request.payload["expected_revision"] + 1
            or record["document_json"] != request.payload["document_json"]
            or record["changed_sequence"] <= record["created_sequence"]
        ):
            raise ValueError
        return
    if tombstone_pre_read is None:
        raise ValueError
    preserved = (
        record["record_id"],
        record["revision"],
        record["version_brane_id"],
        record["content_digest"],
        record["created_sequence"],
        record["created_at"],
    )
    expected_preserved = (
        tombstone_pre_read.record_id,
        request.payload["expected_revision"],
        tombstone_pre_read.version_brane_id,
        tombstone_pre_read.content_digest,
        tombstone_pre_read.created_sequence,
        tombstone_pre_read.created_at,
    )
    if "document_json" in record or preserved != expected_preserved:
        raise ValueError
    if response.payload["replayed"]:
        if (
            tombstone_pre_read.lifecycle_state != "tombstoned"
            or record["changed_sequence"] != tombstone_pre_read.changed_sequence
            or record["changed_at"] != tombstone_pre_read.changed_at
        ):
            raise ValueError
        return
    if (
        tombstone_pre_read.lifecycle_state != "active"
        or record["changed_sequence"] <= tombstone_pre_read.changed_sequence
    ):
        raise ValueError


def _canonical_record_content_digest(
    declaration: DomainRecordTypeDeclaration,
    document: Mapping[str, Any],
) -> str:
    envelope = {
        "record_schema_id": declaration.record_schema_id,
        "value": document,
    }
    return "sha256:" + hashlib.sha256(canonical_json_bytes(envelope)).hexdigest()


def _response_records(
    response: DomainRecordExternalAuthorityResponse,
) -> tuple[Mapping[str, Any], ...]:
    payload = response.payload
    operation = response.operation
    if operation in {"query", "semantic_snapshot"}:
        return tuple(payload["records"])
    if operation == "read":
        return (payload["record"],) if payload["found"] else ()
    if operation in _MUTATION_OPERATIONS:
        return (payload["record"],) if "record" in payload else ()
    return (payload["record"],) if "record" in payload else ()
