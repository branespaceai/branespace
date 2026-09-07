"""Bounded remote-tool setup projections; no grants, handlers or private custody."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol


class RemoteToolEndpointUnavailable(RuntimeError):
    pass


class RemoteToolEndpointConflict(RuntimeError):
    pass


class RemoteToolEndpointOutcomeUnknown(RuntimeError):
    pass


@dataclass(frozen=True, slots=True)
class RemoteClientOptionProjection:
    option_id: str
    client_id: str
    public_name: str
    provider_plugin_id: str


@dataclass(frozen=True, slots=True)
class RemoteClientOptionsProjection:
    schema_id: str
    remote_client_options_snapshot_id: str
    source_id: str
    connection_id: str
    source_public_name: str
    authentication_class: str
    options: tuple[RemoteClientOptionProjection, ...]
    selection_revision: int
    expires_in_seconds: int


@dataclass(frozen=True, slots=True)
class RemoteClientChoiceProjection:
    source_id: str
    connection_id: str
    selection_id: str | None
    revision: int
    state: str
    client_id: str | None
    provider_plugin_id: str | None


@dataclass(frozen=True, slots=True)
class RemoteClientChoiceMutationProjection:
    selection: RemoteClientChoiceProjection
    duplicate: bool


class RemoteToolEndpoint(Protocol):
    def client_options(
        self, *, source_id: str, connection_id: str
    ) -> RemoteClientOptionsProjection: ...

    def read_client_selection(
        self, *, source_id: str, connection_id: str
    ) -> RemoteClientChoiceProjection: ...

    def save_client_selection(
        self,
        *,
        source_id: str,
        connection_id: str,
        remote_client_options_snapshot_id: str,
        option_id: str,
        expected_revision: int,
        idempotency_key: str,
    ) -> RemoteClientChoiceMutationProjection: ...

    def clear_client_selection(
        self,
        *,
        source_id: str,
        connection_id: str,
        expected_revision: int,
        idempotency_key: str,
    ) -> RemoteClientChoiceMutationProjection: ...
