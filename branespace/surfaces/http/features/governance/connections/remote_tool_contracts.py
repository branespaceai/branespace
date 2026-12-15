"""Bounded remote-tool setup projections; no handlers or private custody."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol


class RemoteToolEndpointUnavailable(RuntimeError):
    pass


class RemoteSourceOAuthUnavailable(RuntimeError):
    """Local source setup was refused before mutation: OAuth runtime is not current."""


class RemoteToolEndpointCatalogCallerUnavailable(RuntimeError):
    """The required catalog caller has no admitted activation in this runtime."""


class RemoteToolEndpointConflict(RuntimeError):
    pass


class RemoteToolEndpointClientSelectionRequired(RemoteToolEndpointConflict):
    """A current explicit client choice is required before catalog access review."""


class RemoteToolEndpointOAuthReauthorizationRequired(RemoteToolEndpointConflict):
    """Consumed sign-in approval does not cover the current connection/source revision."""


class RemoteToolEndpointReviewExpiredAfterRefresh(RemoteToolEndpointConflict):
    """OAuth settled successfully; catalog admission never started."""


class RemoteToolEndpointOutcomeUnknown(RuntimeError):
    pass


class RemoteToolEndpointOAuthRecoveryRequired(RemoteToolEndpointOutcomeUnknown):
    """OAuth renewal is uncertain, while catalog dispatch is known not to have started."""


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
    renewal: RemoteCatalogGrantProjection | None = None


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


@dataclass(frozen=True, slots=True)
class RemoteCatalogGrantProjection:
    authority_requirement_id: str
    source_id: str
    connection_id: str
    client_id: str
    endpoint: str
    authentication_class: str
    selection_revision: int
    grant_revision: int | None
    grant_status: str
    caller_plugin_id: str
    capability_name: str
    risk_class: str
    authority_scope_schema_id: str
    authority_scope_digest: str
    provider_id: str
    provider_plugin_id: str
    network_policy_class: str
    data_egress_class: str
    expires_in_seconds: int
    recipient_review: dict | None = None


@dataclass(frozen=True, slots=True)
class RemoteCatalogGrantMutationProjection:
    authority_requirement_id: str
    source_id: str
    connection_id: str
    action: str
    duplicate: bool


@dataclass(frozen=True, slots=True)
class RemoteCatalogOperationProjection:
    operation_id: str
    source_id: str
    connection_id: str
    status: str
    dispatch_status: str
    diagnostic_code: str | None
    expires_at_epoch_ms: int | None
    duplicate: bool
    catalog_available: bool
    accepted_count: int | None = None
    rejected_count: int | None = None


@dataclass(frozen=True, slots=True)
class RemoteCatalogLatestProjection:
    source_id: str
    connection_id: str
    operation: RemoteCatalogOperationProjection | None


@dataclass(frozen=True, slots=True)
class RemoteSourceProjection:
    source_id: str
    origin_class: str
    public_name: str
    state: str
    revision: int | None
    connection_type_id: str
    endpoint_setting_field: str
    authentication_class: str
    connection_id: str | None
    owner_plugin_id: str | None


@dataclass(frozen=True, slots=True)
class RemoteSourceListProjection:
    sources: tuple[RemoteSourceProjection, ...]
    limit: int
    returned_count: int
    next_after_source_id: str | None


@dataclass(frozen=True, slots=True)
class RemoteSourceMutationProjection:
    source: RemoteSourceProjection
    duplicate: bool


class RemoteToolEndpoint(Protocol):
    def list_sources(
        self, *, limit: int, after_source_id: str | None
    ) -> RemoteSourceListProjection: ...

    def get_source(self, *, source_id: str) -> RemoteSourceProjection | None: ...

    def create_source(
        self,
        *,
        connection_id: str,
        public_name: str,
        endpoint_setting_field: str,
        authentication_class: str,
        idempotency_key: str,
    ) -> RemoteSourceMutationProjection: ...

    def update_source(
        self,
        *,
        source_id: str,
        expected_revision: int,
        connection_id: str,
        public_name: str,
        endpoint_setting_field: str,
        authentication_class: str,
        idempotency_key: str,
    ) -> RemoteSourceMutationProjection: ...

    def disable_source(
        self,
        *,
        source_id: str,
        expected_revision: int,
        idempotency_key: str,
    ) -> RemoteSourceMutationProjection: ...

    def delete_source(
        self,
        *,
        source_id: str,
        expected_revision: int,
        idempotency_key: str,
    ) -> RemoteSourceMutationProjection: ...

    def client_options(
        self, *, source_id: str, connection_id: str, include_gateway_renewal: bool = False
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

    def catalog_grant_requirement(
        self, *, source_id: str, connection_id: str, authority_requirement_id: str | None = None
    ) -> RemoteCatalogGrantProjection: ...

    def authorize_catalog(
        self,
        *,
        source_id: str,
        connection_id: str,
        authority_requirement_id: str,
        expected_selection_revision: int,
        expected_grant_revision: int | None,
        idempotency_key: str,
        presenter_proof: dict | None = None,
    ) -> RemoteCatalogGrantMutationProjection: ...

    def revoke_catalog(
        self,
        *,
        source_id: str,
        connection_id: str,
        authority_requirement_id: str,
        expected_selection_revision: int,
        expected_grant_revision: int | None,
        idempotency_key: str,
    ) -> RemoteCatalogGrantMutationProjection: ...

    def discover_catalog(
        self,
        *,
        source_id: str,
        connection_id: str,
        authority_requirement_id: str,
        expected_selection_revision: int,
        expected_grant_revision: int,
        idempotency_key: str,
    ) -> RemoteCatalogOperationProjection: ...

    def inspect_catalog(
        self,
        *,
        source_id: str,
        connection_id: str,
        operation_id: str,
    ) -> RemoteCatalogOperationProjection: ...

    def latest_catalog(
        self, *, source_id: str, connection_id: str
    ) -> RemoteCatalogLatestProjection: ...
