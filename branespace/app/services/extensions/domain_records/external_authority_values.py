from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal, Protocol

from branespace.app.services.extensions.runtime.facets.domain_record_facets import (
    DomainRecordExternalAuthorityDescriptor,
)
from branespace.app.services.extensions.runtime.loading.queries import (
    PluginRuntimeLoadingResult,
    _ExactProviderRuntimeRouteSeal,
)
from branespace.app.services.governance.connections.lifecycle.contract_resolution import (
    ResolvedConnectionType,
)
from branespace.kernel.domain.domain_records.external_authority import (
    DomainRecordExternalAuthorityResponse,
    DomainRecordExternalAuthorityScope,
)
from branespace.kernel.domain.extensions.domain_records import (
    DomainRecordTypeDeclaration,
)
from branespace.kernel.domain.governance.scoped_permissions import (
    validate_scope_digest,
)
from branespace.kernel.domain.substrate.connections import (
    ConnectionRecord,
)

from .catalog import ActivatedDomainRecordType

_MUTATION_OPERATIONS = frozenset({"create", "replace", "tombstone"})


_READ_ONLY_OPERATIONS = frozenset({"query", "read", "semantic_snapshot", "inspect_action"})


_READY_REASON = "ready"


_UNAVAILABLE_REASON = "External domain-record authority is unavailable."


_DENIED_REASON = "External domain-record authority is not granted."


_REQUEST_INVALID_REASON = "External domain-record request is invalid."


_OUTCOME_UNKNOWN_REASON = "External domain-record mutation outcome is unknown."


_SUCCEEDED_REASON = "External domain-record operation succeeded."


ExternalDomainRecordInvocationState = Literal[
    "succeeded",
    "authority_denied",
    "authority_conflict",
    "unavailable",
    "request_invalid",
    "outcome_unknown",
]


ExternalDomainRecordRouteBlocker = Literal[
    "activation",
    "authority_mode",
    "runtime_route",
    "runtime_descriptor",
    "connection",
    "required_secret",
    "settings_revision",
    "scope",
]


@dataclass(frozen=True, slots=True)
class ExternalDomainRecordDeclarationCoordinate:
    record_type_id: str
    declaration_digest: str


@dataclass(frozen=True, slots=True)
class ExternalDomainRecordScopeInputs:
    """Callback-free coordinates from one exact candidate external route."""

    declaring_plugin_id: str
    plugin_version: str
    manifest_digest: str
    runtime_artifact_revision: str
    mode_id: str
    provider_id: str
    provider_plugin_id: str
    data_egress_class: str
    connection_type_id: str
    connection_type_digest: str
    authority_declaration_digest: str
    record_declaration_set_digest: str
    record_declarations: tuple[ExternalDomainRecordDeclarationCoordinate, ...]


class ExternalDomainRecordScopeResolver(Protocol):
    def __call__(
        self,
        *,
        inputs: ExternalDomainRecordScopeInputs,
        settings_revision: str,
        connection: ConnectionRecord,
    ) -> DomainRecordExternalAuthorityScope: ...


@dataclass(frozen=True, slots=True, repr=False)
class ExternalDomainRecordProjection:
    """Core-derived display and semantic material for one validated provider record."""

    record_type_id: str
    declaration_digest: str
    record_id: str
    lifecycle_state: str
    revision: int
    version_brane_id: str
    content_digest: str
    created_sequence: int
    created_at: str
    changed_sequence: int
    changed_at: str
    document: Mapping[str, Any] | None = field(repr=False)
    label: str | None
    summary: str | None
    semantic_text: str | None


@dataclass(frozen=True, slots=True, repr=False)
class ExternalDomainRecordInvocationResult:
    invocation_state: ExternalDomainRecordInvocationState
    invocation_reason: str
    response: DomainRecordExternalAuthorityResponse | None = field(
        default=None,
        repr=False,
    )
    authority_scope_digest: str | None = None
    projections: tuple[ExternalDomainRecordProjection, ...] = field(
        default=(),
        repr=False,
    )

    def __post_init__(self) -> None:
        succeeded = self.invocation_state == "succeeded"
        outcome_unknown = self.invocation_state == "outcome_unknown"
        if succeeded:
            if self.response is None or self.authority_scope_digest is None:
                raise ValueError("successful external invocation result is incomplete.")
        elif outcome_unknown:
            if self.response is not None or self.projections or self.authority_scope_digest is None:
                raise ValueError("unknown external mutation result is inconsistent.")
        elif (
            self.response is not None or self.projections or self.authority_scope_digest is not None
        ):
            raise ValueError("failed external invocation result exposes dispatched state.")
        if self.authority_scope_digest is not None:
            validate_scope_digest(self.authority_scope_digest)


@dataclass(frozen=True, slots=True, repr=False)
class ExternalDomainRecordRouteInspection:
    ready: bool
    reason: Literal["ready", "unavailable"]
    blocker_codes: tuple[ExternalDomainRecordRouteBlocker, ...]
    scope_inputs: ExternalDomainRecordScopeInputs | None = None
    scope: DomainRecordExternalAuthorityScope | None = field(default=None, repr=False)
    _preseal: _ExternalDomainRecordRoutePreseal | None = field(
        default=None,
        repr=False,
        compare=False,
    )


@dataclass(frozen=True, slots=True, repr=False, eq=False)
class _ExternalDomainRecordCatalogEvidence:
    records: tuple[ActivatedDomainRecordType, ...] = field(repr=False)
    declarations: tuple[DomainRecordTypeDeclaration, ...] = field(repr=False)
    declarations_by_identity: Mapping[tuple[str, str], DomainRecordTypeDeclaration] = field(
        repr=False,
    )
    authority: Any = field(repr=False)
    mode: Any = field(repr=False)
    scope_inputs: ExternalDomainRecordScopeInputs


@dataclass(frozen=True, slots=True, repr=False, eq=False)
class _ExternalDomainRecordRuntimeDescriptorEvidence:
    descriptor: DomainRecordExternalAuthorityDescriptor = field(repr=False)
    descriptor_snapshot: tuple[str, str, str, str, str]
    runtime_authorities: tuple[Any, ...] = field(repr=False)
    runtime_index: int
    load_authorities: tuple[Any, ...] = field(repr=False)
    load_index: int


@dataclass(frozen=True, slots=True, repr=False, eq=False)
class _ExternalDomainRecordRoutePreseal:
    app_home: Path
    plugin_source_roots: tuple[Path, ...]
    runtime_snapshot: PluginRuntimeLoadingResult = field(repr=False)
    route: _ExactProviderRuntimeRouteSeal = field(repr=False)
    descriptor: _ExternalDomainRecordRuntimeDescriptorEvidence = field(repr=False)
    catalog: _ExternalDomainRecordCatalogEvidence = field(repr=False)
    connection_type: ResolvedConnectionType = field(repr=False)
    connection: ConnectionRecord = field(repr=False)

    record_storage: Any = field(default=None, repr=False)
    grant_revision: int | None = None


@dataclass(frozen=True, slots=True, repr=False)
class _TombstonePreReadEvidence:
    record_id: str
    revision: int
    version_brane_id: str
    content_digest: str
    lifecycle_state: str
    created_sequence: int
    created_at: str
    changed_sequence: int
    changed_at: str


class _RouteInspectionFailure(RuntimeError):
    def __init__(
        self,
        blocker: ExternalDomainRecordRouteBlocker,
        *,
        scope_inputs: ExternalDomainRecordScopeInputs | None = None,
    ) -> None:
        super().__init__(_UNAVAILABLE_REASON)
        self.blocker = blocker
        self.scope_inputs = scope_inputs


class _AuthorityModeEvidenceFailure(ValueError):
    pass


class _ConnectionTypeEvidenceFailure(ValueError):
    pass


class _AuthoritySelectionDenied(RuntimeError):
    pass
