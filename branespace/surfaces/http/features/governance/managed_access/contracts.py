from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

from branespace.kernel.domain.agents.sessions.history import PrivateConversationHistory
from branespace.kernel.ports.governance.managed_access import (
    ManagedEndpointError as ManagedEndpointError,
)

MANAGED_CONVERSATION_CONTRACT = "managed-conversations.v1"


@dataclass(frozen=True)
class ManagedDeploymentCandidate:
    store_id: str
    history_id: str
    supported_contracts: tuple[str, ...]


@dataclass(frozen=True)
class ManagedProfile:
    principal_id: str
    private_space_id: str
    store_id: str
    history_id: str


@dataclass(frozen=True)
class ManagedConversationMetadata:
    conversation_id: str
    created_at: str
    updated_at: str
    title: str | None
    archived: bool
    revision: int


@dataclass(frozen=True)
class ManagedConversationCreated:
    conversation: ManagedConversationMetadata
    duplicate: bool


@dataclass(frozen=True)
class ManagedConversationDeleted:
    conversation_id: str
    duplicate: bool
    content_cleanup_pending: bool


@dataclass(frozen=True)
class ManagedMetadataInspection:
    operation_id: str
    action: str
    conversation_id: str | None
    state: str
    contract: str
    store_id: str
    history_id: str
    principal_id: str
    private_space_id: str


@dataclass(frozen=True)
class ManagedConversationPreset:
    preset_id: str
    revision: str
    display_name: str


@dataclass(frozen=True)
class ManagedConversationPresetPage:
    presets: tuple[ManagedConversationPreset, ...]
    next_after_preset_id: str | None


class ManagedConversationEndpoint(Protocol):
    """Each call owns fresh authentication, authority and bounded disclosure.

    No cached profile/session argument permits the surface to reuse membership
    admission across calls. Callers cannot supply a principal, space or actor.
    """

    def inspect_metadata_operation(
        self,
        *,
        authorization: str,
        contract: str,
        store_id: str,
        history_id: str,
        operation_id: str,
        action: str,
        conversation_id: str | None,
    ) -> ManagedMetadataInspection: ...

    def presets(
        self,
        *,
        authorization: str,
        contract: str,
        store_id: str,
        history_id: str,
        limit: int,
        after_preset_id: str | None = None,
    ) -> ManagedConversationPresetPage: ...

    def deployment(self) -> ManagedDeploymentCandidate: ...

    def delete(
        self,
        *,
        authorization: str,
        contract: str,
        store_id: str,
        history_id: str,
        conversation_id: str,
        idempotency_key: str,
    ) -> ManagedConversationDeleted: ...

    def cleanup(
        self,
        *,
        authorization: str,
        contract: str,
        store_id: str,
        history_id: str,
        conversation_id: str,
    ) -> ManagedConversationDeleted: ...

    def profile(
        self, *, authorization: str, contract: str, store_id: str, history_id: str
    ) -> ManagedProfile: ...

    def create(
        self,
        *,
        authorization: str,
        contract: str,
        store_id: str,
        history_id: str,
        idempotency_key: str,
    ) -> ManagedConversationCreated: ...

    def list(
        self,
        *,
        authorization: str,
        contract: str,
        store_id: str,
        history_id: str,
        limit: int,
        include_archived: bool = False,
    ) -> tuple[ManagedConversationMetadata, ...]: ...

    def get(
        self,
        *,
        authorization: str,
        contract: str,
        store_id: str,
        history_id: str,
        conversation_id: str,
    ) -> ManagedConversationMetadata: ...

    def rename(
        self,
        *,
        authorization: str,
        contract: str,
        store_id: str,
        history_id: str,
        conversation_id: str,
        title: str,
        idempotency_key: str,
    ) -> ManagedConversationCreated: ...

    def history(
        self,
        *,
        authorization: str,
        contract: str,
        store_id: str,
        history_id: str,
        conversation_id: str,
        before_sequence: int | None = None,
    ) -> PrivateConversationHistory: ...

    def archive(
        self,
        *,
        authorization: str,
        contract: str,
        store_id: str,
        history_id: str,
        conversation_id: str,
        idempotency_key: str,
    ) -> ManagedConversationCreated: ...

    def restore(
        self,
        *,
        authorization: str,
        contract: str,
        store_id: str,
        history_id: str,
        conversation_id: str,
        idempotency_key: str,
    ) -> ManagedConversationCreated: ...
