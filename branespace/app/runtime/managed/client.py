"""Explicitly pinned, memory-only client for the managed metadata profile."""

from __future__ import annotations

import asyncio
import json
import math
import re
import ssl
import threading
import time
import webbrowser
from collections.abc import Callable
from contextlib import suppress
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Annotated, Literal
from urllib.parse import urlsplit
from uuid import UUID

import httpx2
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from branespace.app.runtime.desktop.tls import client_ca_file
from branespace.app.runtime.managed.issuer_transport import BoundedHttpsTransport
from branespace.app.runtime.managed.login import NativeManagedLogin
from branespace.app.runtime.managed.material import (
    CONTENT_TYPE,
    MAX_ARTIFACT_CONTENT_BYTES,
    ArtifactImported,
    ArtifactImportInspection,
    import_envelope,
)
from branespace.app.services.governance.identity.settlement import await_owned
from branespace.app.services.governance.managed_access.config import OidcClientConfiguration
from branespace.app.services.governance.managed_access.identity import CompletedOidcLogin
from branespace.kernel.domain.agents.presets.composition_presets import (
    MAX_DISPLAY_NAME_BYTES,
    validate_preset_id,
    validate_preset_revision,
)
from branespace.kernel.domain.agents.sessions.session_turns import validate_session_title
from branespace.kernel.domain.governance.command_idempotency import validate_idempotency_key
from branespace.kernel.ports.governance.managed_access import MANAGED_ARTIFACT_CONTRACT

# Wire compatibility is checked against the server contract in conformance tests.
MANAGED_CONVERSATION_CONTRACT = "managed-conversations.v1"
MAX_RESPONSE_BYTES = 131_072
_ERROR_STATUSES = {
    "authentication_required": 401,
    "membership_required": 403,
    "upgrade_required": 426,
    "not_found": 404,
    "invalid_request": 422,
    "conflict": 409,
    "workspace_changed": 409,
    "outcome_unknown": 409,
    "unavailable": 503,
}


class ManagedClientError(RuntimeError):
    """Closed public error. Never retain a response, request, bearer or private row."""

    def __init__(self, code: str) -> None:
        if code not in _ERROR_STATUSES:
            raise ValueError("Unsupported managed client error.")
        self.code = code
        super().__init__(code)


def _uuid(value: str) -> str:
    if not isinstance(value, str) or str(UUID(value)) != value:
        raise ValueError("Expected a canonical UUID.")
    return value


async def _owned_node_authorization(supplier, *, deadline):
    """Retain a started local vault read; seal queued reads before cancellation."""
    lock = threading.Lock()
    started, sealed = False, False

    def resolve():
        nonlocal started
        with lock:
            if sealed:
                return None
            started = True
        try:
            value = supplier()
            if type(value) is not str or len(value) != 91 or not value.startswith("Bearer "):
                return None
            return value
        except Exception:
            return None

    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise ManagedClientError("unavailable")
    task = asyncio.create_task(asyncio.to_thread(resolve))

    async def settle():
        nonlocal sealed
        with lock:
            sealed = True
            cancel_queued = not started
        if cancel_queued:
            task.cancel()
        with suppress(asyncio.CancelledError):
            await await_owned(task)

    try:
        value = await asyncio.wait_for(asyncio.shield(task), timeout=remaining)
    except asyncio.CancelledError as cancellation:
        await settle()
        raise cancellation
    except TimeoutError:
        await settle()
        raise ManagedClientError("unavailable") from None
    if value is None:
        raise ManagedClientError("authentication_required")
    return value


@dataclass(frozen=True)
class ManagedServiceConfiguration:
    service_origin: str
    store_id: str
    history_id: str
    oidc: OidcClientConfiguration
    tls_ca_file: str | None = None
    request_timeout_seconds: float = 10.0

    def __post_init__(self) -> None:
        try:
            parsed = urlsplit(self.service_origin)
            if (
                parsed.scheme != "https"
                or not parsed.hostname
                or parsed.port == 0
                or parsed.username
                or parsed.password
                or parsed.path
                or parsed.query
                or parsed.fragment
                or any(char.isspace() for char in self.service_origin)
                or not isinstance(self.oidc, OidcClientConfiguration)
                or self.oidc.resource is None
            ):
                raise ValueError
            _uuid(self.store_id)
            _uuid(self.history_id)
            if self.tls_ca_file is not None and (
                not isinstance(self.tls_ca_file, str) or not Path(self.tls_ca_file).is_absolute()
            ):
                raise ValueError
            if (
                type(self.request_timeout_seconds) not in (int, float)
                or not math.isfinite(self.request_timeout_seconds)
                or not 0 < self.request_timeout_seconds <= 30
            ):
                raise ValueError
        except ValueError, TypeError, AttributeError:
            raise ManagedClientError("invalid_request") from None


class _Response(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, frozen=True, hide_input_in_errors=True)


class DeploymentDescriptor(_Response):
    store_id: str
    history_id: str
    supported_contracts: Annotated[list[str], Field(min_length=1, max_length=8)]

    _identities = field_validator("store_id", "history_id")(_uuid)

    @field_validator("supported_contracts")
    @classmethod
    def bounded_contracts(cls, value: list[str]) -> list[str]:
        if len(set(value)) != len(value) or any(not 1 <= len(item) <= 128 for item in value):
            raise ValueError("Invalid contract list.")
        return value


class ManagedProfile(_Response):
    principal_id: str
    private_space_id: str
    store_id: str
    history_id: str

    _identities = field_validator("principal_id", "private_space_id", "store_id", "history_id")(
        _uuid
    )


class ConversationMetadata(_Response):
    conversation_id: str
    created_at: Annotated[str, Field(min_length=1, max_length=64)]
    updated_at: Annotated[str, Field(min_length=1, max_length=64)]
    title: str | None
    archived: bool
    revision: Annotated[int, Field(ge=1, le=9_223_372_036_854_775_807)]

    _identity = field_validator("conversation_id")(_uuid)

    @field_validator("created_at", "updated_at")
    @classmethod
    def timestamp(cls, value: str) -> str:
        if datetime.fromisoformat(value).utcoffset() is None:
            raise ValueError("Timestamp must include its UTC offset.")
        return value

    @field_validator("title")
    @classmethod
    def bounded_title(cls, value: str | None) -> str | None:
        return None if value is None else validate_session_title(value)


class ConversationCreated(_Response):
    conversation: ConversationMetadata
    duplicate: bool


class ConversationMutated(_Response):
    conversation: ConversationMetadata
    duplicate: bool


class ConversationDeleted(_Response):
    conversation_id: str
    duplicate: bool
    content_cleanup_pending: bool
    _identity = field_validator("conversation_id")(_uuid)


class MetadataOperationInspection(_Response):
    operation_id: str
    action: Literal["create", "rename", "archive", "restore", "delete"]
    conversation_id: str | None
    state: Literal["confirmed", "unresolved"]
    _identity = field_validator("operation_id")(_uuid)

    @model_validator(mode="after")
    def subject(self):
        absent = self.action == "create" and self.state == "unresolved"
        if absent != (self.conversation_id is None):
            raise ValueError("Invalid receipt subject.")
        if self.conversation_id is not None:
            _uuid(self.conversation_id)
        return self


class _MetadataInspectionEnvelope(MetadataOperationInspection):
    contract: Literal["managed-conversations.v1"]
    store_id: str
    history_id: str
    principal_id: str
    private_space_id: str
    _identities = field_validator("store_id", "history_id", "principal_id", "private_space_id")(
        _uuid
    )


class ConversationPreset(_Response):
    preset_id: str
    revision: str
    display_name: str
    _identity = field_validator("preset_id")(validate_preset_id)
    _revision = field_validator("revision")(validate_preset_revision)

    @field_validator("display_name")
    @classmethod
    def bounded_label(cls, value):
        if (
            not value
            or value != value.strip()
            or len(value.encode("utf-8")) > MAX_DISPLAY_NAME_BYTES
            or any(ord(char) < 32 or ord(char) == 127 for char in value)
        ):
            raise ValueError("Invalid preset label.")
        return value


class ConversationPresetPage(_Response):
    presets: Annotated[list[ConversationPreset], Field(max_length=100)]
    next_after_preset_id: str | None

    @model_validator(mode="after")
    def bounded_page(self):
        identities = [preset.preset_id for preset in self.presets]
        if identities != sorted(set(identities)):
            raise ValueError("Preset page is unordered.")
        if self.next_after_preset_id is not None:
            validate_preset_id(self.next_after_preset_id)
            if identities and identities[-1] > self.next_after_preset_id:
                raise ValueError("Preset page cursor precedes its records.")
        return self


class ConversationHistoryTurn(_Response):
    turn_id: str
    accepted_event_sequence: Annotated[int, Field(ge=1, le=2**63 - 1)]
    state: Literal["completed", "failed"]
    submitted_message_id: str
    submitted_text_blocks: Annotated[
        list[Annotated[str, Field(min_length=1)]], Field(min_length=1, max_length=12_000)
    ]
    output_message_id: str | None
    output_text_blocks: Annotated[
        list[Annotated[str, Field(min_length=1)]], Field(max_length=12_000)
    ]
    _identities = field_validator("turn_id", "submitted_message_id")(_uuid)

    @model_validator(mode="after")
    def output_state(self):
        if self.state == "completed":
            _uuid(self.output_message_id)
            if not self.output_text_blocks:
                raise ValueError("Completed output is absent.")
        elif self.output_message_id is not None or self.output_text_blocks:
            raise ValueError("Failed turn cannot publish output.")
        return self


class ConversationHistory(_Response):
    conversation_id: str
    turns: Annotated[list[ConversationHistoryTurn], Field(max_length=10)]
    truncated: bool
    next_before_sequence: Annotated[int, Field(ge=1, le=2**63 - 1)] | None
    _identity = field_validator("conversation_id")(_uuid)

    @model_validator(mode="after")
    def page_bounds(self):
        sequences = [turn.accepted_event_sequence for turn in self.turns]
        ids = [turn.turn_id for turn in self.turns]
        messages = [
            identity
            for turn in self.turns
            for identity in (
                turn.submitted_message_id,
                turn.output_message_id,
            )
            if identity is not None
        ]
        if (
            sequences != sorted(set(sequences))
            or len(ids) != len(set(ids))
            or len(messages) != len(set(messages))
            or self.next_before_sequence != (sequences[0] if sequences else None)
            or (self.truncated and not self.turns)
            or sum(
                len(text)
                for turn in self.turns
                for text in (
                    *turn.submitted_text_blocks,
                    *turn.output_text_blocks,
                )
            )
            > 12_000
        ):
            raise ValueError("History bounds or cursor are inconsistent.")
        return self


class _ConversationList(_Response):
    conversations: Annotated[list[ConversationMetadata], Field(max_length=100)]


def _object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("Repeated JSON member.")
        result[key] = value
    return result


def _nonfinite(_value):
    raise ValueError("Non-finite JSON number.")


class ManagedMetadataClient:
    """No local mirror, persisted tokens, implicit trust or automatic retries.

    Each HTTP operation has an overall asynchronous deadline. Cancellation after
    mutation dispatch becomes outcome_unknown; it cannot prove an abort and must
    not cause automatic replay. Cancellation before dispatch still propagates.
    """

    def __init__(
        self,
        configuration: ManagedServiceConfiguration,
        completed_login: CompletedOidcLogin | None = None,
        *,
        clock: Callable[[], float] = time.time,
    ) -> None:
        self.configuration = configuration
        self._clock = clock
        self._login = completed_login
        try:
            self._trust = ssl.create_default_context(
                cafile=client_ca_file(configuration.tls_ca_file)
            )
            self._trust.minimum_version = ssl.TLSVersion.TLSv1_2
        except Exception:
            raise ManagedClientError("unavailable") from None
        if completed_login is not None:
            self._authorization()

    def authenticate(self, opener=webbrowser.open) -> None:
        # A failed replacement must not preserve an older identity silently.
        self._login = None
        with NativeManagedLogin(self.configuration.oidc) as login:
            login.open_browser(opener)
            self._login = login.wait()
        self._authorization()

    def sign_out(self) -> None:
        """Forget this client's bearer; this does not promise issuer revocation."""
        self._login = None

    async def deployment(self) -> DeploymentDescriptor:
        value = await self._request("GET", "/deployment", DeploymentDescriptor)
        self._expected_workspace(value.store_id, value.history_id)
        if MANAGED_CONVERSATION_CONTRACT not in value.supported_contracts:
            raise ManagedClientError("upgrade_required")
        return value

    async def profile(self) -> ManagedProfile:
        value = await self._authenticated("GET", "/profile", ManagedProfile)
        self._expected_workspace(value.store_id, value.history_id)
        return value

    async def import_artifact(self, *, operation_id, content, display_name, media_type):
        try:
            _uuid(operation_id)
            envelope = import_envelope(content, display_name, media_type)
        except Exception:
            raise ManagedClientError("invalid_request") from None
        return await self._authenticated(
            "POST",
            "/artifact-imports",
            ArtifactImported,
            contract=MANAGED_ARTIFACT_CONTRACT,
            content=envelope,
            profile="material",
            extra_headers={"Idempotency-Key": operation_id, "Content-Type": CONTENT_TYPE},
        )

    async def inspect_artifact_import(self, *, operation_id):
        _uuid(operation_id)
        value = await self._authenticated(
            "POST",
            f"/artifact-imports/{operation_id}/inspect",
            ArtifactImportInspection,
            contract=MANAGED_ARTIFACT_CONTRACT,
            content=b"",
            read_only=True,
        )
        if value.operation_id != operation_id:
            raise ManagedClientError("unavailable")
        return value

    async def artifact_content(self, *, artifact_id, version_id):
        _uuid(artifact_id)
        _uuid(version_id)
        return await self._authenticated(
            "GET",
            f"/artifacts/{artifact_id}/versions/{version_id}/content",
            bytes,
            contract=MANAGED_ARTIFACT_CONTRACT,
            profile="material",
            response_limit=MAX_ARTIFACT_CONTENT_BYTES,
        )

    async def create_conversation(self, *, idempotency_key: str) -> ConversationCreated:
        try:
            key = validate_idempotency_key(idempotency_key)
            if not key.isascii() or any(ord(char) < 33 or ord(char) > 126 for char in key):
                raise ValueError
        except TypeError, ValueError:
            raise ManagedClientError("invalid_request") from None
        return await self._authenticated(
            "POST", "/conversations", ConversationCreated, extra_headers={"Idempotency-Key": key}
        )

    async def inspect_metadata_operation(self, *, operation_id, action, conversation_id):
        try:
            _uuid(operation_id)
            if action not in {"create", "rename", "archive", "restore", "delete"} or (
                action == "create"
            ) != (conversation_id is None):
                raise ValueError
            if conversation_id is not None:
                _uuid(conversation_id)
        except ValueError, TypeError, AttributeError:
            raise ManagedClientError("invalid_request") from None
        profile = await self.profile()
        value = await self._authenticated(
            "POST",
            f"/conversations/metadata-operations/{operation_id}/inspect",
            _MetadataInspectionEnvelope,
            body={"action": action, "conversation_id": conversation_id},
            read_only=True,
        )
        self._expected_workspace(value.store_id, value.history_id)
        if (
            value.operation_id != operation_id
            or value.action != action
            or (action != "create" and value.conversation_id != conversation_id)
            or (value.principal_id, value.private_space_id)
            != (profile.principal_id, profile.private_space_id)
        ):
            raise ManagedClientError("unavailable")
        return MetadataOperationInspection.model_validate(
            value.model_dump(
                include={
                    "operation_id",
                    "action",
                    "conversation_id",
                    "state",
                }
            )
        )

    async def list_conversations(
        self, *, limit: int = 50, include_archived: bool = False
    ) -> tuple[ConversationMetadata, ...]:
        if type(limit) is not int or not 1 <= limit <= 100:
            raise ManagedClientError("invalid_request")
        if type(include_archived) is not bool:
            raise ManagedClientError("invalid_request")
        suffix = "&include_archived=true" if include_archived else ""
        value = await self._authenticated(
            "GET", f"/conversations?limit={limit}{suffix}", _ConversationList
        )
        if len(value.conversations) > limit:
            raise ManagedClientError("unavailable")
        return tuple(value.conversations)

    async def get_conversation(self, conversation_id: str) -> ConversationMetadata:
        try:
            _uuid(conversation_id)
        except ValueError, TypeError, AttributeError:
            raise ManagedClientError("invalid_request") from None
        value = await self._authenticated(
            "GET", f"/conversations/{conversation_id}", ConversationMetadata
        )
        if value.conversation_id != conversation_id:
            raise ManagedClientError("unavailable")
        return value

    async def list_conversation_presets(
        self, *, limit: int = 50, after_preset_id: str | None = None
    ) -> ConversationPresetPage:
        try:
            if type(limit) is not int or not 1 <= limit <= 100:
                raise ValueError
            if after_preset_id is not None:
                validate_preset_id(after_preset_id)
        except ValueError, TypeError:
            raise ManagedClientError("invalid_request") from None
        suffix = "" if after_preset_id is None else "&after_preset_id=" + after_preset_id
        value = await self._authenticated(
            "GET", f"/conversation-presets?limit={limit}{suffix}", ConversationPresetPage
        )
        if len(value.presets) > limit or (
            after_preset_id is not None
            and (
                any(preset.preset_id <= after_preset_id for preset in value.presets)
                or (
                    value.next_after_preset_id is not None
                    and value.next_after_preset_id <= after_preset_id
                )
            )
        ):
            raise ManagedClientError("unavailable")
        return value

    async def conversation_history(
        self, conversation_id: str, *, before_sequence=None
    ) -> ConversationHistory:
        try:
            _uuid(conversation_id)
            if before_sequence is not None and (
                type(before_sequence) is not int or not 1 <= before_sequence <= 2**63 - 1
            ):
                raise ValueError
        except ValueError, TypeError, AttributeError:
            raise ManagedClientError("invalid_request") from None
        suffix = "" if before_sequence is None else f"?before_sequence={before_sequence}"
        value = await self._authenticated(
            "GET",
            f"/conversations/{conversation_id}/history{suffix}",
            ConversationHistory,
        )
        if value.conversation_id != conversation_id or (
            before_sequence is not None
            and any(turn.accepted_event_sequence >= before_sequence for turn in value.turns)
        ):
            raise ManagedClientError("unavailable")
        return value

    async def rename_conversation(self, conversation_id, *, title, idempotency_key):
        try:
            title = validate_session_title(title)
        except ValueError, TypeError:
            raise ManagedClientError("invalid_request") from None
        return await self._metadata_command(
            conversation_id,
            action="rename",
            idempotency_key=idempotency_key,
            body={"title": title},
        )

    async def archive_conversation(self, conversation_id, *, idempotency_key):
        return await self._metadata_command(
            conversation_id, action="archive", idempotency_key=idempotency_key
        )

    async def restore_conversation(self, conversation_id, *, idempotency_key):
        return await self._metadata_command(
            conversation_id, action="restore", idempotency_key=idempotency_key
        )

    async def delete_conversation(self, conversation_id, *, idempotency_key):
        return await self._metadata_command(
            conversation_id, action="delete", idempotency_key=idempotency_key
        )

    async def cleanup_conversation(self, conversation_id):
        return await self._metadata_command(conversation_id, action="cleanup", idempotency_key=None)

    async def _metadata_command(self, conversation_id, *, action, idempotency_key, body=None):
        try:
            _uuid(conversation_id)
            headers = {}
            if action != "cleanup":
                key = validate_idempotency_key(idempotency_key)
                if not key.isascii() or any(ord(char) < 33 or ord(char) > 126 for char in key):
                    raise ValueError
                headers["Idempotency-Key"] = key
        except ValueError, TypeError, AttributeError:
            raise ManagedClientError("invalid_request") from None
        deleted = action in {"delete", "cleanup"}
        value = await self._authenticated(
            "DELETE" if action == "delete" else "POST",
            f"/conversations/{conversation_id}" + ("" if action == "delete" else f"/{action}"),
            ConversationDeleted if deleted else ConversationMutated,
            extra_headers=headers,
            body={} if body is None else body,
        )
        if (
            value.conversation_id if deleted else value.conversation.conversation_id
        ) != conversation_id:
            raise ManagedClientError("outcome_unknown")
        return value

    def _expected_workspace(self, store_id: str, history_id: str) -> None:
        if (store_id, history_id) != (
            self.configuration.store_id,
            self.configuration.history_id,
        ):
            raise ManagedClientError("workspace_changed")

    def _authorization(self) -> str:
        value = self._login
        try:
            if (
                not isinstance(value, CompletedOidcLogin)
                or value.identity.issuer != self.configuration.oidc.issuer
                or value.identity.context_id != self.configuration.oidc.context_id
                or type(value.access_token_expires_at) is not int
                or value.access_token_expires_at <= self._clock()
                or not isinstance(value.access_token, str)
                or not 1 <= len(value.access_token) <= 32_768
                or not value.access_token.isascii()
                or any(ord(char) < 33 or ord(char) > 126 for char in value.access_token)
            ):
                raise ValueError
        except AttributeError, TypeError, ValueError:
            raise ManagedClientError("authentication_required") from None
        return "Bearer " + value.access_token

    async def _authenticated(
        self,
        method,
        path,
        response_type,
        *,
        extra_headers=None,
        body=None,
        read_only=False,
        contract=MANAGED_CONVERSATION_CONTRACT,
        content=None,
        profile="default",
        response_limit=MAX_RESPONSE_BYTES,
    ):
        # Preflight is public. A mistaken service destination receives no bearer.
        deadline = time.monotonic() + self.configuration.request_timeout_seconds
        deployment = await self.deployment()
        if contract not in deployment.supported_contracts:
            raise ManagedClientError("upgrade_required")
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise ManagedClientError("unavailable")
        headers = {
            "Authorization": self._authorization(),
            "Branespace-Store": self.configuration.store_id,
            "Branespace-History": self.configuration.history_id,
            "Branespace-Contract": contract,
            **(extra_headers or {}),
        }
        return await self._request(
            method,
            path,
            response_type,
            headers=headers,
            body=body,
            timeout_seconds=remaining,
            read_only=read_only,
            content=content,
            profile=profile,
            response_limit=response_limit,
        )

    async def _queue_authenticated(
        self,
        method,
        path,
        response_type,
        *,
        node_authorization=None,
        new_work_guard=None,
        body=None,
        contextual=False,
    ):
        """Closed queue transport owned by the same memory-only human client.

        The node callback releases only its independent vault credential after
        public deployment verification. No human-token accessor is introduced.
        """
        from branespace.kernel.ports.governance.managed_access import (
            MANAGED_CONTEXTUAL_INPUT_CONTRACT,
            MANAGED_INPUT_CONTRACT,
            MAX_MANAGED_CONTEXTUAL_EXCHANGE_BYTES,
        )

        contract = MANAGED_CONTEXTUAL_INPUT_CONTRACT if contextual else MANAGED_INPUT_CONTRACT

        uuid = r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}"
        if (
            method not in {"GET", "POST"}
            or re.fullmatch(
                rf"/conversations/{uuid}/inputs(?:/control|/recipient/preset_[0-9a-f]{{32}}/rev_[0-9a-f]{{32}}|/{uuid}(?:/(?:edit|reorder|remove|hold|promote))?)?",
                path,
            )
            is None
        ):
            raise ManagedClientError("invalid_request")
        deadline = time.monotonic() + self.configuration.request_timeout_seconds
        deployment = await self.deployment()
        if contract not in deployment.supported_contracts:
            raise ManagedClientError("upgrade_required")
        node_value = None
        if node_authorization is not None:
            node_value = await _owned_node_authorization(node_authorization, deadline=deadline)
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise ManagedClientError("unavailable")
        headers = {
            "Authorization": self._authorization(),
            "Branespace-Store": self.configuration.store_id,
            "Branespace-History": self.configuration.history_id,
            "Branespace-Contract": contract,
        }
        if node_value is not None:
            headers["Branespace-Node-Authorization"] = node_value
        if new_work_guard is not None:
            # The exact origin arm is checked after every awaited preflight and
            # vault read. This synchronous gate immediately precedes transport
            # handoff; later shutdown cannot recall an admitted request.
            new_work_guard()
        return await self._request(
            method,
            path,
            response_type,
            headers=headers,
            body=body,
            timeout_seconds=remaining,
            profile="contextual_execution"
            if contextual and path.endswith("/promote")
            else "execution",
            response_limit=(MAX_MANAGED_CONTEXTUAL_EXCHANGE_BYTES if contextual else 262_144)
            if path.endswith("/promote")
            else MAX_RESPONSE_BYTES,
        )

    def _endpoint(self, url):
        actual, expected = httpx2.URL(url), httpx2.URL(self.configuration.service_origin)
        if (
            (actual.scheme, actual.host, actual.port)
            != (expected.scheme, expected.host, expected.port)
            or actual.username
            or actual.password
            or actual.fragment
            or not actual.path.startswith("/api/managed/v1/")
        ):
            raise ManagedClientError("invalid_request")

    async def _request(
        self,
        method,
        path,
        response_type,
        *,
        headers=None,
        body=None,
        timeout_seconds=None,
        profile="default",
        response_limit=MAX_RESPONSE_BYTES,
        read_only=False,
        content=None,
    ):
        sends_body = method in {"POST", "DELETE"}
        mutation = sends_body and not read_only
        fallback = "outcome_unknown" if mutation else "unavailable"
        budget = (
            self.configuration.request_timeout_seconds
            if timeout_seconds is None
            else timeout_seconds
        )
        transport = BoundedHttpsTransport(
            validate_endpoint=self._endpoint,
            ca_file=self.configuration.tls_ca_file,
            timeout_seconds=budget,
            profile=profile,
        )

        def exchange():
            try:
                with httpx2.Client(
                    transport=transport,
                    follow_redirects=False,
                    trust_env=False,
                    headers={
                        "Accept": "application/octet-stream"
                        if response_type is bytes
                        else "application/json",
                        "Accept-Encoding": "identity",
                    },
                ) as client:
                    return client.request(
                        method,
                        self.configuration.service_origin + "/api/managed/v1" + path,
                        headers=headers,
                        **(
                            {"content": content}
                            if content is not None
                            else {"json": {} if body is None else body}
                            if sends_body
                            else {}
                        ),
                    )
            except Exception:
                # A cancelled observer must not make asyncio report the owned
                # worker's exception with a request-bearing traceback.
                return None

        task = asyncio.create_task(asyncio.to_thread(exchange))

        async def settle():
            # Seal before yielding: a queued executor call must never become a
            # later request merely because the observer was cancelled first.
            transport.seal()
            if not transport.started:
                task.cancel()
            with suppress(asyncio.CancelledError):
                await await_owned(task)

        try:
            response = await asyncio.wait_for(asyncio.shield(task), timeout=budget)
        except asyncio.CancelledError as cancellation:
            await settle()
            if mutation and transport.dispatched:
                raise ManagedClientError("outcome_unknown") from None
            raise cancellation
        except TimeoutError:
            await settle()
            raise ManagedClientError(fallback if transport.dispatched else "unavailable") from None
        except Exception:
            raise ManagedClientError(fallback if transport.dispatched else "unavailable") from None
        if response is None:
            raise ManagedClientError(fallback if transport.dispatched else "unavailable")
        try:
            if response.headers.get("content-encoding", "identity") != "identity":
                raise ManagedClientError(fallback)
            if response_type is bytes and response.status_code == 200:
                if (
                    response.headers.get("content-type") != "application/octet-stream"
                    or response.headers.get("cache-control") != "no-store"
                    or len(response.content) > response_limit
                ):
                    raise ManagedClientError(fallback)
                return response.content
            if response.headers.get("content-type", "").split(";", 1)[0] != "application/json":
                raise ManagedClientError(fallback)
            content = response.content
            json_limit = MAX_RESPONSE_BYTES if response_type is bytes else response_limit
            if len(content) > json_limit:
                raise ManagedClientError(fallback)
            payload = json.loads(content, object_pairs_hook=_object, parse_constant=_nonfinite)
            if response.status_code not in ({200, 201} if mutation else {200}):
                code = payload.get("detail") if isinstance(payload, dict) else None
                if (
                    isinstance(payload, dict)
                    and set(payload) == {"detail"}
                    and code in _ERROR_STATUSES
                    and _ERROR_STATUSES[code] == response.status_code
                    and not (mutation and response.status_code >= 500)
                ):
                    raise ManagedClientError(code)
                raise ManagedClientError(fallback)
            value = response_type.model_validate(payload)
            if isinstance(value, ConversationCreated | ArtifactImported) and (
                value.duplicate != (response.status_code == 200)
            ):
                raise ManagedClientError(fallback)
            if (
                isinstance(value, ConversationMutated | ConversationDeleted)
                and response.status_code != 200
            ):
                raise ManagedClientError(fallback)
            return value
        except ManagedClientError:
            raise
        except Exception:
            raise ManagedClientError(fallback) from None
