from __future__ import annotations

import base64
import hashlib
import hmac
import json
import secrets
from collections import OrderedDict
from collections.abc import Iterable, Mapping
from contextlib import suppress
from dataclasses import dataclass, field
from pathlib import Path
from threading import Lock, get_ident
from typing import Any, Literal, Protocol

from branespace.app.services.extensions.runtime import MountedPluginRuntime
from branespace.app.services.extensions.runtime.facets.domain_record_facets import (
    DomainRecordExternalAuthorityDescriptor,
)
from branespace.app.services.extensions.runtime.loading.health import (
    runtime_admission_unavailable_reason,
)
from branespace.app.services.extensions.runtime.loading.queries import (
    PluginRuntimeLoadingResult,
    _ExactProviderRuntimeRouteSeal,
    _revalidate_exact_provider_runtime_route,
    _seal_exact_provider_runtime_route,
)
from branespace.app.services.governance.capabilities.invocations.results import (
    _close_escaped_provider_return,
    _is_escaped_provider_return,
    provider_payload_contains_revealed_secret,
)
from branespace.app.services.governance.connections import (
    ConnectionQueryError,
    resolve_global_default_connection,
)
from branespace.app.services.governance.connections.lifecycle.contract_resolution import (
    ConnectionContractResolutionError,
    ResolvedConnectionType,
    resolve_activated_connection_type,
)
from branespace.app.services.governance.connections.lifecycle.dtos import ConnectionRecordResult
from branespace.bootstrap.home.paths import resolve_home
from branespace.data_layer.sqlite.database.manager import database_path
from branespace.data_layer.sqlite.governance.permissions.scoped_store import (
    read_scoped_permission_grant_snapshot,
)
from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes
from branespace.kernel.domain.domain_records.external_authority import (
    DOMAIN_RECORD_EXTERNAL_AUTHORITY_CAPABILITY_NAME,
    DOMAIN_RECORD_EXTERNAL_AUTHORITY_CONTRACT_DIGEST,
    DOMAIN_RECORD_EXTERNAL_AUTHORITY_CONTRACT_ID,
    DOMAIN_RECORD_EXTERNAL_AUTHORITY_CONTRACT_STEWARD_PLUGIN_ID,
    DOMAIN_RECORD_EXTERNAL_AUTHORITY_DATA_EGRESS_CLASS,
    DOMAIN_RECORD_EXTERNAL_AUTHORITY_REQUEST_SCHEMA_ID,
    DOMAIN_RECORD_EXTERNAL_AUTHORITY_REQUIRED_RISK_CLASS,
    DOMAIN_RECORD_EXTERNAL_AUTHORITY_RESPONSE_SCHEMA_ID,
    DomainRecordExternalAuthorityRequest,
    DomainRecordExternalAuthorityResponse,
    DomainRecordExternalAuthorityScope,
    validate_domain_record_external_authority_response_for_request,
)
from branespace.kernel.domain.domain_records.external_authority_provider_context import (
    DomainRecordExternalAuthorityProviderContextUnavailableError,
    seal_domain_record_external_authority_provider_context,
)
from branespace.kernel.domain.extensions.domain_record_authorities import (
    DomainRecordAuthorityKind,
    domain_record_authority_declaration_digest,
    domain_record_declaration_set_digest,
)
from branespace.kernel.domain.extensions.domain_records import (
    DomainRecordTypeDeclaration,
    domain_record_declaration_digest,
    project_domain_record_text,
    validate_domain_record_document,
)
from branespace.kernel.domain.governance.scoped_permissions import (
    ScopedPermissionGrant,
    ScopedPermissionGrantRecord,
    ScopedPermissionGrantStatus,
    validate_scope_digest,
)
from branespace.kernel.domain.substrate.connections import (
    ConnectionRecord,
    ConnectionStatus,
    connection_binding_digest,
)
from branespace.kernel.domain.substrate.secrets import SecretRef
from branespace.kernel.ports.substrate.secrets import SecretVault

from .authority import ResolvedDomainRecordAuthority, resolve_domain_record_authority
from .catalog import ActivatedDomainRecordType, list_activated_domain_record_types

_MUTATION_OPERATIONS = frozenset({"create", "replace", "tombstone"})
_READ_ONLY_OPERATIONS = frozenset({"query", "read", "semantic_snapshot", "inspect_action"})

_READY_REASON = "ready"
_UNAVAILABLE_REASON = "External domain-record authority is unavailable."
_DENIED_REASON = "External domain-record authority is not granted."
_REQUEST_INVALID_REASON = "External domain-record request is invalid."
_OUTCOME_UNKNOWN_REASON = "External domain-record mutation outcome is unknown."
_SUCCEEDED_REASON = "External domain-record operation succeeded."
_CURSOR_PROTOCOL = "domain.records.external_authority.core_cursor.v1"
_MAX_CORE_CURSOR_ENTRIES = 4_096
_CORE_CURSOR_KEY = secrets.token_bytes(32)
_CORE_CURSOR_LOCK = Lock()

ExternalDomainRecordInvocationState = Literal[
    "succeeded",
    "authority_denied",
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


@dataclass(frozen=True, slots=True, repr=False)
class _CoreCursorEnvelope:
    protocol: str
    app_home: Path = field(repr=False)
    authority_scope_digest: str
    record_type_id: str
    declaration_digest: str
    provider_corpus_revision: int
    provider_cursor: str = field(repr=False)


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


_CORE_CURSOR_ENTRIES: OrderedDict[str, _CoreCursorEnvelope] = OrderedDict()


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


def resolve_external_domain_record_scope(
    *,
    inputs: ExternalDomainRecordScopeInputs,
    settings_revision: str,
    connection: ConnectionRecord,
) -> DomainRecordExternalAuthorityScope:
    """Build the exact grant scope with the shared connection-binding digest."""

    if type(inputs) is not ExternalDomainRecordScopeInputs:
        raise TypeError("external domain-record scope inputs are invalid.")
    if type(connection) is not ConnectionRecord:
        raise TypeError("external domain-record connection binding is invalid.")
    return DomainRecordExternalAuthorityScope.from_parts(
        declaring_plugin_id=inputs.declaring_plugin_id,
        plugin_version=inputs.plugin_version,
        manifest_digest=inputs.manifest_digest,
        runtime_artifact_revision=inputs.runtime_artifact_revision,
        settings_revision=settings_revision,
        mode_id=inputs.mode_id,
        provider_id=inputs.provider_id,
        provider_plugin_id=inputs.provider_plugin_id,
        connection_type_id=inputs.connection_type_id,
        connection_type_digest=inputs.connection_type_digest,
        connection_binding_digest=connection_binding_digest(connection),
        authority_declaration_digest=inputs.authority_declaration_digest,
        record_declaration_set_digest=inputs.record_declaration_set_digest,
    )


def inspect_external_domain_record_route(
    *,
    app_home: Path,
    plugin_source_roots: Iterable[Path],
    mounted_runtime: MountedPluginRuntime,
    declaring_plugin_id: str,
    authority_mode_id: str,
    vault: SecretVault,
    settings_revision: str | None = None,
    scope_resolver: ExternalDomainRecordScopeResolver = (resolve_external_domain_record_scope),
) -> ExternalDomainRecordRouteInspection:
    """Inspect one candidate mode without invoking a provider or reading a secret."""

    try:
        resolved_home, source_roots = _structural_inputs(
            app_home=app_home,
            plugin_source_roots=plugin_source_roots,
            mounted_runtime=mounted_runtime,
            declaring_plugin_id=declaring_plugin_id,
            authority_mode_id=authority_mode_id,
            vault=vault,
            scope_resolver=scope_resolver,
        )
        operation_scope = mounted_runtime.open_operation_scope()
    except Exception:
        return _inspection_unavailable("runtime_route")
    try:
        return operation_scope._run_while_active(
            lambda: _inspect_external_domain_record_route(
                app_home=resolved_home,
                plugin_source_roots=source_roots,
                mounted_runtime=mounted_runtime,
                declaring_plugin_id=declaring_plugin_id,
                authority_mode_id=authority_mode_id,
                vault=vault,
                settings_revision=settings_revision,
                scope_resolver=scope_resolver,
            )
        )
    except _RouteInspectionFailure as exc:
        return _inspection_unavailable(exc.blocker, scope_inputs=exc.scope_inputs)
    except Exception:
        return _inspection_unavailable("runtime_route")
    finally:
        with suppress(Exception):
            operation_scope.revoke()


def invoke_external_domain_record(
    *,
    app_home: Path,
    plugin_source_roots: Iterable[Path],
    mounted_runtime: MountedPluginRuntime,
    declaring_plugin_id: str,
    authority_mode_id: str,
    request: DomainRecordExternalAuthorityRequest,
    vault: SecretVault,
    expected_authority_scope_digest: str | None = None,
    scope_resolver: ExternalDomainRecordScopeResolver = (resolve_external_domain_record_scope),
) -> ExternalDomainRecordInvocationResult:
    """Invoke one exact selected external authority once through its narrow context."""

    try:
        if type(request) is not DomainRecordExternalAuthorityRequest:
            raise TypeError
        operation = request.operation
        if operation not in _MUTATION_OPERATIONS | _READ_ONLY_OPERATIONS:
            raise ValueError
    except Exception:
        return _invocation_result("request_invalid")
    if operation != "inspect_action" and expected_authority_scope_digest is not None:
        return _invocation_result("unavailable")

    try:
        resolved_home, source_roots = _structural_inputs(
            app_home=app_home,
            plugin_source_roots=plugin_source_roots,
            mounted_runtime=mounted_runtime,
            declaring_plugin_id=declaring_plugin_id,
            authority_mode_id=authority_mode_id,
            vault=vault,
            scope_resolver=scope_resolver,
        )
        operation_scope = mounted_runtime.open_operation_scope()
    except BaseException:
        return _invocation_result("unavailable")
    try:
        result = operation_scope._run_while_active(
            lambda: _invoke_external_domain_record(
                app_home=resolved_home,
                plugin_source_roots=source_roots,
                mounted_runtime=mounted_runtime,
                declaring_plugin_id=declaring_plugin_id,
                authority_mode_id=authority_mode_id,
                request=request,
                vault=vault,
                expected_authority_scope_digest=expected_authority_scope_digest,
                scope_resolver=scope_resolver,
            )
        )
        if type(result) is not ExternalDomainRecordInvocationResult:
            return _invocation_result("unavailable")
        return result
    except BaseException:
        return _invocation_result("unavailable")
    finally:
        with suppress(BaseException):
            operation_scope.revoke()


def _inspect_external_domain_record_route(
    *,
    app_home: Path,
    plugin_source_roots: tuple[Path, ...],
    mounted_runtime: MountedPluginRuntime,
    declaring_plugin_id: str,
    authority_mode_id: str,
    vault: SecretVault,
    settings_revision: str | None,
    scope_resolver: ExternalDomainRecordScopeResolver,
) -> ExternalDomainRecordRouteInspection:
    preseal = _preseal_external_domain_record_route(
        app_home=app_home,
        plugin_source_roots=plugin_source_roots,
        mounted_runtime=mounted_runtime,
        declaring_plugin_id=declaring_plugin_id,
        authority_mode_id=authority_mode_id,
    )
    if not _required_secrets_present(preseal, vault=vault):
        raise _RouteInspectionFailure(
            "required_secret",
            scope_inputs=preseal.catalog.scope_inputs,
        )
    scope = None
    if settings_revision is not None:
        if type(settings_revision) is not str or not settings_revision.strip():
            raise _RouteInspectionFailure(
                "settings_revision",
                scope_inputs=preseal.catalog.scope_inputs,
            )
        try:
            scope = _scope_from_preseal(
                preseal,
                settings_revision=settings_revision,
                scope_resolver=scope_resolver,
            )
        except Exception:
            raise _RouteInspectionFailure(
                "scope",
                scope_inputs=preseal.catalog.scope_inputs,
            ) from None
    _revalidate_preseal(
        mounted_runtime=mounted_runtime,
        preseal=preseal,
    )
    return ExternalDomainRecordRouteInspection(
        ready=True,
        reason=_READY_REASON,
        blocker_codes=(),
        scope_inputs=preseal.catalog.scope_inputs,
        scope=scope,
        _preseal=preseal,
    )


def _invoke_external_domain_record(
    *,
    app_home: Path,
    plugin_source_roots: tuple[Path, ...],
    mounted_runtime: MountedPluginRuntime,
    declaring_plugin_id: str,
    authority_mode_id: str,
    request: DomainRecordExternalAuthorityRequest,
    vault: SecretVault,
    expected_authority_scope_digest: str | None,
    scope_resolver: ExternalDomainRecordScopeResolver,
) -> ExternalDomainRecordInvocationResult:
    try:
        selected, activated_catalog = _selected_external_domain_record_authority(
            app_home=app_home,
            plugin_source_roots=plugin_source_roots,
            declaring_plugin_id=declaring_plugin_id,
            authority_mode_id=authority_mode_id,
        )
    except _AuthoritySelectionDenied:
        return _invocation_result("authority_denied")
    except Exception:
        return _invocation_result("unavailable")
    try:
        preseal = _preseal_external_domain_record_route(
            app_home=app_home,
            plugin_source_roots=plugin_source_roots,
            mounted_runtime=mounted_runtime,
            declaring_plugin_id=declaring_plugin_id,
            authority_mode_id=authority_mode_id,
            activated_catalog=activated_catalog,
        )
    except Exception:
        return _invocation_result("unavailable")
    try:
        scope = _scope_from_preseal(
            preseal,
            settings_revision=selected.settings_revision,
            scope_resolver=scope_resolver,
        )
    except Exception:
        return _invocation_result("unavailable")
    try:
        _validate_request_against_preseal(request=request, preseal=preseal)
        provider_request, inbound_cursor = _request_for_provider(
            request,
            app_home=app_home,
            scope=scope,
        )
        tombstone_read_request = (
            _tombstone_pre_read_request(request) if request.operation == "tombstone" else None
        )
    except Exception:
        return _invocation_result("request_invalid")

    current_state = _current_invocation_state(
        mounted_runtime=mounted_runtime,
        preseal=preseal,
        scope=scope,
        scope_resolver=scope_resolver,
        vault=vault,
    )
    if current_state != "ready":
        return _invocation_result(
            "authority_denied" if current_state == "denied" else "unavailable"
        )

    revealed_secret_values: set[str] = set()
    context_poisoned = False
    state_lock = Lock()
    owner_thread_id = get_ident()

    def secret_resolver(requirement_name: str) -> str:
        nonlocal context_poisoned
        try:
            if get_ident() != owner_thread_id:
                raise RuntimeError
            if requirement_name not in preseal.connection_type.allowed_secret_names:
                raise RuntimeError
            if (
                _current_invocation_state(
                    mounted_runtime=mounted_runtime,
                    preseal=preseal,
                    scope=scope,
                    scope_resolver=scope_resolver,
                    vault=vault,
                )
                != "ready"
            ):
                raise RuntimeError
            raw_ref = preseal.connection.secret_refs[requirement_name]
            secret_value = vault.read_secret(SecretRef.parse(raw_ref)).reveal()
            if type(secret_value) is not str or not secret_value:
                raise RuntimeError
            if (
                _current_invocation_state(
                    mounted_runtime=mounted_runtime,
                    preseal=preseal,
                    scope=scope,
                    scope_resolver=scope_resolver,
                    vault=vault,
                )
                != "ready"
            ):
                raise RuntimeError
            with state_lock:
                revealed_secret_values.add(secret_value)
            return secret_value
        except Exception:
            with state_lock:
                context_poisoned = True
            raise DomainRecordExternalAuthorityProviderContextUnavailableError(
                "required external domain-record connection secret is unavailable."
            ) from None

    try:
        control = seal_domain_record_external_authority_provider_context(
            authority_coordinate=_authority_coordinate(scope),
            record_declarations=_provider_record_declarations(preseal),
            connection_settings=preseal.connection.settings,
            secret_resolver=secret_resolver,
        )
    except BaseException:
        return _invocation_result("unavailable")

    handler_entered = False
    handler_failed = False
    pre_dispatch_state: Literal["ready", "denied", "unavailable"] = "unavailable"
    tombstone_pre_read: _TombstonePreReadEvidence | None = None
    raw_response: Any = None
    try:
        with control as context:
            try:
                pre_dispatch_state = _current_invocation_state(
                    mounted_runtime=mounted_runtime,
                    preseal=preseal,
                    scope=scope,
                    scope_resolver=scope_resolver,
                    vault=vault,
                )
            except BaseException:
                pre_dispatch_state = "unavailable"
            if pre_dispatch_state == "ready" and tombstone_read_request is not None:
                try:
                    raw_pre_read = preseal.route._handler_callable(
                        tombstone_read_request,
                        context,
                    )
                    with state_lock:
                        pre_read_poisoned = context_poisoned
                        pre_read_secret_snapshot = frozenset(revealed_secret_values)
                    if pre_read_poisoned:
                        raise RuntimeError
                    tombstone_pre_read = _validated_tombstone_pre_read(
                        raw_pre_read,
                        tombstone_request=request,
                        read_request=tombstone_read_request,
                        preseal=preseal,
                        revealed_secret_values=pre_read_secret_snapshot,
                    )
                except BaseException:
                    pre_dispatch_state = "unavailable"
                if tombstone_pre_read is not None:
                    try:
                        pre_dispatch_state = _current_invocation_state(
                            mounted_runtime=mounted_runtime,
                            preseal=preseal,
                            scope=scope,
                            scope_resolver=scope_resolver,
                            vault=vault,
                        )
                    except BaseException:
                        pre_dispatch_state = "unavailable"
            if (
                pre_dispatch_state == "ready"
                and request.operation == "inspect_action"
                and not _matches_expected_inspection_scope(
                    expected_authority_scope_digest,
                    scope=scope,
                )
            ):
                pre_dispatch_state = "unavailable"
            if pre_dispatch_state == "ready":
                handler_entered = True
                try:
                    raw_response = preseal.route._handler_callable(provider_request, context)
                except BaseException:
                    handler_failed = True
    except BaseException:
        if handler_entered:
            handler_failed = True
        else:
            pre_dispatch_state = "unavailable"

    if not handler_entered:
        return _invocation_result(
            "authority_denied" if pre_dispatch_state == "denied" else "unavailable"
        )
    if handler_failed:
        return _post_dispatch_failure(
            request.operation,
            authority_scope_digest=scope.digest,
        )
    try:
        escaped_return = _is_escaped_provider_return(raw_response)
        if escaped_return:
            with suppress(BaseException):
                _close_escaped_provider_return(raw_response)
            return _post_dispatch_failure(
                request.operation,
                authority_scope_digest=scope.digest,
            )

        with state_lock:
            poisoned = context_poisoned
            secret_snapshot = frozenset(revealed_secret_values)
        if poisoned:
            return _post_dispatch_failure(
                request.operation,
                authority_scope_digest=scope.digest,
            )
        response = (
            DomainRecordExternalAuthorityResponse.from_payload(raw_response.payload)
            if type(raw_response) is DomainRecordExternalAuthorityResponse
            else DomainRecordExternalAuthorityResponse.from_payload(raw_response)
        )
        validate_domain_record_external_authority_response_for_request(
            provider_request,
            response,
        )
        _validate_provider_trace(response, preseal=preseal)
        _validate_mutation_response_correlation(
            request=request,
            response=response,
            tombstone_pre_read=tombstone_pre_read,
        )
        if provider_payload_contains_revealed_secret(
            response.payload,
            revealed_secret_values=secret_snapshot,
        ):
            raise ValueError
        projections = _validated_response_projections(response, preseal=preseal)
        _validate_inbound_cursor_revision(
            response,
            inbound_cursor=inbound_cursor,
        )
        if (
            _current_invocation_state(
                mounted_runtime=mounted_runtime,
                preseal=preseal,
                scope=scope,
                scope_resolver=scope_resolver,
                vault=vault,
            )
            != "ready"
        ):
            return _post_dispatch_failure(
                request.operation,
                authority_scope_digest=scope.digest,
            )
        response = _response_for_host(
            response,
            app_home=app_home,
            scope=scope,
        )
        validate_domain_record_external_authority_response_for_request(request, response)
        return _invocation_result(
            "succeeded",
            response=response,
            projections=projections,
            authority_scope_digest=scope.digest,
        )
    except BaseException:
        return _post_dispatch_failure(
            request.operation,
            authority_scope_digest=scope.digest,
        )


class _AuthoritySelectionDenied(RuntimeError):
    pass


def _selected_external_domain_record_authority(
    *,
    app_home: Path,
    plugin_source_roots: tuple[Path, ...],
    declaring_plugin_id: str,
    authority_mode_id: str,
) -> tuple[ResolvedDomainRecordAuthority, tuple[ActivatedDomainRecordType, ...]]:
    catalog = list_activated_domain_record_types(
        app_home=app_home,
        plugin_source_roots=plugin_source_roots,
    )
    records = tuple(item for item in catalog if item.declaring_plugin_id == declaring_plugin_id)
    if not records:
        raise ValueError
    selected = resolve_domain_record_authority(
        app_home=app_home,
        activated=records[0],
    )
    if (
        not selected.is_external
        or selected.mode.id != authority_mode_id
        or selected.settings_revision is None
    ):
        raise _AuthoritySelectionDenied
    return selected, catalog


def _structural_inputs(
    *,
    app_home: Path,
    plugin_source_roots: Iterable[Path],
    mounted_runtime: MountedPluginRuntime,
    declaring_plugin_id: str,
    authority_mode_id: str,
    vault: SecretVault,
    scope_resolver: ExternalDomainRecordScopeResolver,
) -> tuple[Path, tuple[Path, ...]]:
    if (
        type(mounted_runtime) is not MountedPluginRuntime
        or type(declaring_plugin_id) is not str
        or not declaring_plugin_id
        or type(authority_mode_id) is not str
        or not authority_mode_id
        or vault is None
        or not callable(scope_resolver)
        or isinstance(plugin_source_roots, str | bytes | Path)
    ):
        raise ValueError
    source_roots = tuple(Path(root) for root in plugin_source_roots)
    if not source_roots:
        raise ValueError
    return resolve_home(app_home), source_roots


def _preseal_external_domain_record_route(
    *,
    app_home: Path,
    plugin_source_roots: tuple[Path, ...],
    mounted_runtime: MountedPluginRuntime,
    declaring_plugin_id: str,
    authority_mode_id: str,
    activated_catalog: tuple[ActivatedDomainRecordType, ...] | None = None,
) -> _ExternalDomainRecordRoutePreseal:
    try:
        catalog = _catalog_evidence(
            app_home=app_home,
            plugin_source_roots=plugin_source_roots,
            declaring_plugin_id=declaring_plugin_id,
            authority_mode_id=authority_mode_id,
            activated_catalog=activated_catalog,
        )
    except _AuthorityModeEvidenceFailure:
        raise _RouteInspectionFailure("authority_mode") from None
    except _ConnectionTypeEvidenceFailure:
        raise _RouteInspectionFailure("connection") from None
    except Exception:
        raise _RouteInspectionFailure("activation") from None
    runtime_snapshot = mounted_runtime.loading_result_for_host(
        app_home=app_home,
        source_roots=plugin_source_roots,
    )
    if (
        type(runtime_snapshot) is not PluginRuntimeLoadingResult
        or runtime_admission_unavailable_reason(
            runtime_snapshot,
            caller_plugin_id=declaring_plugin_id,
        )
        is not None
    ):
        raise _RouteInspectionFailure(
            "runtime_route",
            scope_inputs=catalog.scope_inputs,
        )
    try:
        route = _seal_exact_provider_runtime_route(
            runtime_snapshot=runtime_snapshot,
            provider_id=catalog.mode.provider_id,
            provider_plugin_id=declaring_plugin_id,
            capability_name=DOMAIN_RECORD_EXTERNAL_AUTHORITY_CAPABILITY_NAME,
            risk_class=DOMAIN_RECORD_EXTERNAL_AUTHORITY_REQUIRED_RISK_CLASS,
            contract_steward_plugin_id=(
                DOMAIN_RECORD_EXTERNAL_AUTHORITY_CONTRACT_STEWARD_PLUGIN_ID
            ),
            contract_id=DOMAIN_RECORD_EXTERNAL_AUTHORITY_CONTRACT_ID,
            contract_digest=DOMAIN_RECORD_EXTERNAL_AUTHORITY_CONTRACT_DIGEST,
            require_context=True,
        )
        activation = route._activation
        if (
            activation.plugin_id != declaring_plugin_id
            or activation.manifest_digest != catalog.scope_inputs.manifest_digest
            or activation.runtime_artifact_revision
            != catalog.scope_inputs.runtime_artifact_revision
        ):
            raise ValueError
    except Exception:
        raise _RouteInspectionFailure(
            "runtime_route",
            scope_inputs=catalog.scope_inputs,
        ) from None
    try:
        descriptor = _runtime_descriptor_evidence(
            runtime_snapshot=runtime_snapshot,
            route=route,
            catalog=catalog,
        )
    except Exception:
        raise _RouteInspectionFailure(
            "runtime_descriptor",
            scope_inputs=catalog.scope_inputs,
        ) from None
    try:
        connection_type = resolve_activated_connection_type(
            app_home,
            plugin_source_roots,
            catalog.scope_inputs.connection_type_id,
        )
        if (
            type(connection_type) is not ResolvedConnectionType
            or connection_type.plugin_id != declaring_plugin_id
            or connection_type.connection_type_id != catalog.scope_inputs.connection_type_id
            or connection_type.digest != catalog.scope_inputs.connection_type_digest
        ):
            raise ValueError
        default = resolve_global_default_connection(
            home=app_home,
            plugin_source_roots=plugin_source_roots,
            connection_type_id=connection_type.connection_type_id,
        )
        if not default.available or default.connection is None:
            raise ValueError
        connection = _connection_record(default.connection)
        if (
            connection.status is not ConnectionStatus.ACTIVE
            or connection.declaring_plugin_id != declaring_plugin_id
            or connection.connection_type_id != connection_type.connection_type_id
            or connection.connection_type_digest != connection_type.digest
        ):
            raise ValueError
    except ConnectionContractResolutionError, ConnectionQueryError, ValueError, TypeError:
        raise _RouteInspectionFailure(
            "connection",
            scope_inputs=catalog.scope_inputs,
        ) from None
    return _ExternalDomainRecordRoutePreseal(
        app_home=app_home,
        plugin_source_roots=plugin_source_roots,
        runtime_snapshot=runtime_snapshot,
        route=route,
        descriptor=descriptor,
        catalog=catalog,
        connection_type=connection_type,
        connection=connection,
    )


def _catalog_evidence(
    *,
    app_home: Path,
    plugin_source_roots: tuple[Path, ...],
    declaring_plugin_id: str,
    authority_mode_id: str,
    activated_catalog: tuple[ActivatedDomainRecordType, ...] | None = None,
) -> _ExternalDomainRecordCatalogEvidence:
    catalog = (
        list_activated_domain_record_types(
            app_home=app_home,
            plugin_source_roots=plugin_source_roots,
        )
        if activated_catalog is None
        else activated_catalog
    )
    records = tuple(item for item in catalog if item.declaring_plugin_id == declaring_plugin_id)
    if not records:
        raise ValueError
    ordered_records = tuple(sorted(records, key=lambda item: item.declaration.record_type_id))
    first = ordered_records[0]
    authority = first.authority
    if (
        authority is None
        or first.plugin_version is None
        or first.manifest_digest is None
        or first.runtime_artifact_revision is None
        or first.authority_digest is None
    ):
        raise ValueError
    for item in ordered_records:
        if (
            item.plugin_version != first.plugin_version
            or item.manifest_digest != first.manifest_digest
            or item.runtime_artifact_revision != first.runtime_artifact_revision
            or item.authority != authority
            or item.authority_digest != first.authority_digest
            or item.declaration_digest
            != domain_record_declaration_digest(
                declaring_plugin_id,
                item.declaration,
            )
        ):
            raise ValueError
    declarations = tuple(item.declaration for item in ordered_records)
    record_set_digest = domain_record_declaration_set_digest(
        declaring_plugin_id,
        declarations,
    )
    authority_digest = domain_record_authority_declaration_digest(
        declaring_plugin_id,
        authority,
        declarations,
    )
    if authority_digest != first.authority_digest:
        raise ValueError
    mode = authority.mode(authority_mode_id)
    if (
        mode is None
        or mode.kind is not DomainRecordAuthorityKind.EXTERNAL_PROVIDER
        or mode.provider_id is None
        or mode.connection_type_id is None
    ):
        raise _AuthorityModeEvidenceFailure
    coordinates = tuple(
        ExternalDomainRecordDeclarationCoordinate(
            record_type_id=item.declaration.record_type_id,
            declaration_digest=item.declaration_digest,
        )
        for item in ordered_records
    )
    scope_inputs = ExternalDomainRecordScopeInputs(
        declaring_plugin_id=declaring_plugin_id,
        plugin_version=first.plugin_version,
        manifest_digest=first.manifest_digest,
        runtime_artifact_revision=first.runtime_artifact_revision,
        mode_id=mode.id,
        provider_id=mode.provider_id,
        provider_plugin_id=declaring_plugin_id,
        data_egress_class=DOMAIN_RECORD_EXTERNAL_AUTHORITY_DATA_EGRESS_CLASS,
        connection_type_id=mode.connection_type_id,
        connection_type_digest=_connection_type_digest(
            app_home=app_home,
            plugin_source_roots=plugin_source_roots,
            declaring_plugin_id=declaring_plugin_id,
            connection_type_id=mode.connection_type_id,
        ),
        authority_declaration_digest=authority_digest,
        record_declaration_set_digest=record_set_digest,
        record_declarations=coordinates,
    )
    declarations_by_identity = {
        (coordinate.record_type_id, coordinate.declaration_digest): declaration
        for coordinate, declaration in zip(coordinates, declarations, strict=True)
    }
    return _ExternalDomainRecordCatalogEvidence(
        records=ordered_records,
        declarations=declarations,
        declarations_by_identity=declarations_by_identity,
        authority=authority,
        mode=mode,
        scope_inputs=scope_inputs,
    )


def _connection_type_digest(
    *,
    app_home: Path,
    plugin_source_roots: tuple[Path, ...],
    declaring_plugin_id: str,
    connection_type_id: str,
) -> str:
    try:
        resolved = resolve_activated_connection_type(
            app_home,
            plugin_source_roots,
            connection_type_id,
        )
        if (
            type(resolved) is not ResolvedConnectionType
            or resolved.plugin_id != declaring_plugin_id
            or resolved.connection_type_id != connection_type_id
        ):
            raise ValueError
        return resolved.digest
    except Exception:
        raise _ConnectionTypeEvidenceFailure from None


def _runtime_descriptor_evidence(
    *,
    runtime_snapshot: PluginRuntimeLoadingResult,
    route: _ExactProviderRuntimeRouteSeal,
    catalog: _ExternalDomainRecordCatalogEvidence,
) -> _ExternalDomainRecordRuntimeDescriptorEvidence:
    runtime_authorities = object.__getattribute__(
        runtime_snapshot,
        "domain_record_external_authorities",
    )
    load_authorities = object.__getattribute__(
        route._load_result,
        "_domain_record_external_authorities",
    )
    if type(runtime_authorities) is not tuple or type(load_authorities) is not tuple:
        raise ValueError
    expected = (
        catalog.scope_inputs.mode_id,
        catalog.scope_inputs.provider_id,
        catalog.scope_inputs.provider_plugin_id,
        catalog.scope_inputs.data_egress_class,
        catalog.scope_inputs.connection_type_id,
    )
    matching = tuple(
        (index, item)
        for index, item in enumerate(runtime_authorities)
        if type(item) is DomainRecordExternalAuthorityDescriptor
        and (item.mode_id, item.provider_id) == expected[:2]
    )
    if len(matching) != 1:
        raise ValueError
    runtime_index, descriptor = matching[0]
    snapshot = _descriptor_snapshot(descriptor)
    if snapshot != expected:
        raise ValueError
    load_matches = tuple(
        (index, item)
        for index, item in enumerate(load_authorities)
        if type(item) is DomainRecordExternalAuthorityDescriptor
        and (item.mode_id, item.provider_id) == expected[:2]
    )
    if len(load_matches) != 1 or load_matches[0][1] is not descriptor:
        raise ValueError
    return _ExternalDomainRecordRuntimeDescriptorEvidence(
        descriptor=descriptor,
        descriptor_snapshot=snapshot,
        runtime_authorities=runtime_authorities,
        runtime_index=runtime_index,
        load_authorities=load_authorities,
        load_index=load_matches[0][0],
    )


def _descriptor_snapshot(
    descriptor: DomainRecordExternalAuthorityDescriptor,
) -> tuple[str, str, str, str, str]:
    return (
        descriptor.mode_id,
        descriptor.provider_id,
        descriptor.provider_plugin_id,
        descriptor.data_egress_class,
        descriptor.connection_type_id,
    )


def _connection_record(result: ConnectionRecordResult) -> ConnectionRecord:
    if type(result) is not ConnectionRecordResult:
        raise TypeError
    return ConnectionRecord(
        connection_id=result.connection_id,
        display_name=result.display_name,
        connection_type_id=result.connection_type_id,
        declaring_plugin_id=result.declaring_plugin_id,
        connection_type_digest=result.connection_type_digest,
        status=ConnectionStatus(result.status),
        settings=result.settings,
        secret_refs=result.secret_refs,
        created_at=result.created_at,
        updated_at=result.updated_at,
        disabled_at=result.disabled_at,
        deleted_at=result.deleted_at,
    )


def _scope_from_preseal(
    preseal: _ExternalDomainRecordRoutePreseal,
    *,
    settings_revision: str,
    scope_resolver: ExternalDomainRecordScopeResolver,
) -> DomainRecordExternalAuthorityScope:
    expected = resolve_external_domain_record_scope(
        inputs=preseal.catalog.scope_inputs,
        settings_revision=settings_revision,
        connection=preseal.connection,
    )
    resolved = scope_resolver(
        inputs=preseal.catalog.scope_inputs,
        settings_revision=settings_revision,
        connection=preseal.connection,
    )
    if type(resolved) is not DomainRecordExternalAuthorityScope or resolved != expected:
        raise ValueError
    return resolved


def _authority_coordinate(
    scope: DomainRecordExternalAuthorityScope,
) -> Mapping[str, Any]:
    return {
        key: value
        for key, value in scope.payload.items()
        if key not in {"schema_version", "operations"}
    }


def _matches_expected_inspection_scope(
    expected_authority_scope_digest: Any,
    *,
    scope: DomainRecordExternalAuthorityScope,
) -> bool:
    if type(expected_authority_scope_digest) is not str:
        return False
    try:
        expected = validate_scope_digest(expected_authority_scope_digest)
    except Exception:
        return False
    return hmac.compare_digest(expected, scope.digest)


def _provider_record_declarations(
    preseal: _ExternalDomainRecordRoutePreseal,
) -> tuple[Mapping[str, str], ...]:
    return tuple(
        {
            "record_type_id": item.record_type_id,
            "declaration_digest": item.declaration_digest,
        }
        for item in preseal.catalog.scope_inputs.record_declarations
    )


def _required_secrets_present(
    preseal: _ExternalDomainRecordRoutePreseal,
    *,
    vault: SecretVault,
) -> bool:
    try:
        for requirement_name in sorted(preseal.connection_type.required_secret_names):
            raw_ref = preseal.connection.secret_refs[requirement_name]
            if not vault.has_secret(SecretRef.parse(raw_ref)):
                return False
        return True
    except Exception:
        return False


def _revalidate_preseal(
    *,
    mounted_runtime: MountedPluginRuntime,
    preseal: _ExternalDomainRecordRoutePreseal,
) -> None:
    runtime_snapshot = mounted_runtime.loading_result_for_host(
        app_home=preseal.app_home,
        source_roots=preseal.plugin_source_roots,
    )
    descriptor = preseal.descriptor
    if (
        runtime_snapshot is not preseal.runtime_snapshot
        or runtime_admission_unavailable_reason(
            preseal.runtime_snapshot,
            caller_plugin_id=preseal.catalog.scope_inputs.declaring_plugin_id,
        )
        is not None
        or object.__getattribute__(
            preseal.runtime_snapshot,
            "domain_record_external_authorities",
        )
        is not descriptor.runtime_authorities
        or descriptor.runtime_authorities[descriptor.runtime_index] is not descriptor.descriptor
        or object.__getattribute__(
            preseal.route._load_result,
            "_domain_record_external_authorities",
        )
        is not descriptor.load_authorities
        or descriptor.load_authorities[descriptor.load_index] is not descriptor.descriptor
        or _descriptor_snapshot(descriptor.descriptor) != descriptor.descriptor_snapshot
    ):
        raise RuntimeError(_UNAVAILABLE_REASON)
    _revalidate_exact_provider_runtime_route(
        runtime_snapshot=preseal.runtime_snapshot,
        seal=preseal.route,
    )


def _current_invocation_state(
    *,
    mounted_runtime: MountedPluginRuntime,
    preseal: _ExternalDomainRecordRoutePreseal,
    scope: DomainRecordExternalAuthorityScope,
    scope_resolver: ExternalDomainRecordScopeResolver,
    vault: SecretVault,
) -> Literal["ready", "denied", "unavailable"]:
    try:
        _revalidate_preseal(mounted_runtime=mounted_runtime, preseal=preseal)
        current_catalog = _catalog_evidence(
            app_home=preseal.app_home,
            plugin_source_roots=preseal.plugin_source_roots,
            declaring_plugin_id=preseal.catalog.scope_inputs.declaring_plugin_id,
            authority_mode_id=preseal.catalog.scope_inputs.mode_id,
        )
        if (
            current_catalog.scope_inputs != preseal.catalog.scope_inputs
            or current_catalog.records != preseal.catalog.records
            or current_catalog.declarations != preseal.catalog.declarations
        ):
            return "denied"
        selected = resolve_domain_record_authority(
            app_home=preseal.app_home,
            activated=current_catalog.records[0],
        )
        if (
            not selected.is_external
            or selected.mode.id != preseal.catalog.scope_inputs.mode_id
            or selected.settings_revision is None
        ):
            return "denied"
        resolved_type = resolve_activated_connection_type(
            preseal.app_home,
            preseal.plugin_source_roots,
            preseal.connection_type.connection_type_id,
        )
        default = resolve_global_default_connection(
            home=preseal.app_home,
            plugin_source_roots=preseal.plugin_source_roots,
            connection_type_id=preseal.connection_type.connection_type_id,
        )
        if not default.available or default.connection is None:
            return "denied"
        current_connection = _connection_record(default.connection)
        if resolved_type != preseal.connection_type or current_connection != preseal.connection:
            return "denied"
        current_scope = _scope_from_preseal(
            preseal,
            settings_revision=selected.settings_revision,
            scope_resolver=scope_resolver,
        )
        if current_scope != scope or not _required_secrets_present(preseal, vault=vault):
            return "denied"
    except Exception:
        return "unavailable"
    return _exact_grant_state(app_home=preseal.app_home, preseal=preseal, scope=scope)


def _exact_grant_state(
    *,
    app_home: Path,
    preseal: _ExternalDomainRecordRoutePreseal,
    scope: DomainRecordExternalAuthorityScope,
) -> Literal["ready", "denied", "unavailable"]:
    try:
        expected = ScopedPermissionGrant(
            caller_plugin_id=preseal.catalog.scope_inputs.declaring_plugin_id,
            capability_name=DOMAIN_RECORD_EXTERNAL_AUTHORITY_CAPABILITY_NAME,
            risk_class=DOMAIN_RECORD_EXTERNAL_AUTHORITY_REQUIRED_RISK_CLASS,
            authority_scope_schema_id=scope.schema_id,
            authority_scope_digest=scope.digest,
        )
        records = read_scoped_permission_grant_snapshot(
            database_path(app_home),
            grants=(expected,),
        )
    except Exception:
        return "unavailable"
    if type(records) is not tuple or len(records) != 1:
        return "unavailable"
    record = records[0]
    if record is None or (
        type(record) is ScopedPermissionGrantRecord
        and record.status is ScopedPermissionGrantStatus.REVOKED
    ):
        return "denied"
    if (
        type(record) is not ScopedPermissionGrantRecord
        or record.caller_plugin_id != expected.caller_plugin_id
        or record.capability_name != expected.capability_name
        or record.risk_class is not DOMAIN_RECORD_EXTERNAL_AUTHORITY_REQUIRED_RISK_CLASS
        or record.authority_scope_schema_id != expected.authority_scope_schema_id
        or record.authority_scope_digest != expected.authority_scope_digest
        or record.authority_scope != scope.payload
        or record.status is not ScopedPermissionGrantStatus.ACTIVE
    ):
        return "unavailable"
    return "ready"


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


def _inspection_unavailable(
    blocker: ExternalDomainRecordRouteBlocker,
    *,
    scope_inputs: ExternalDomainRecordScopeInputs | None = None,
) -> ExternalDomainRecordRouteInspection:
    return ExternalDomainRecordRouteInspection(
        ready=False,
        reason="unavailable",
        blocker_codes=(blocker,),
        scope_inputs=scope_inputs,
        scope=None,
        _preseal=None,
    )


def _post_dispatch_failure(
    operation: str,
    *,
    authority_scope_digest: str,
) -> ExternalDomainRecordInvocationResult:
    if operation in _MUTATION_OPERATIONS:
        return _invocation_result(
            "outcome_unknown",
            authority_scope_digest=authority_scope_digest,
        )
    return _invocation_result("unavailable")


def _invocation_result(
    state: ExternalDomainRecordInvocationState,
    *,
    response: DomainRecordExternalAuthorityResponse | None = None,
    projections: tuple[ExternalDomainRecordProjection, ...] = (),
    authority_scope_digest: str | None = None,
) -> ExternalDomainRecordInvocationResult:
    reasons = {
        "succeeded": _SUCCEEDED_REASON,
        "authority_denied": _DENIED_REASON,
        "unavailable": _UNAVAILABLE_REASON,
        "request_invalid": _REQUEST_INVALID_REASON,
        "outcome_unknown": _OUTCOME_UNKNOWN_REASON,
    }
    return ExternalDomainRecordInvocationResult(
        invocation_state=state,
        invocation_reason=reasons[state],
        response=response,
        authority_scope_digest=authority_scope_digest,
        projections=projections if state == "succeeded" else (),
    )


__all__ = (
    "ExternalDomainRecordDeclarationCoordinate",
    "ExternalDomainRecordInvocationResult",
    "ExternalDomainRecordInvocationState",
    "ExternalDomainRecordProjection",
    "ExternalDomainRecordRouteBlocker",
    "ExternalDomainRecordRouteInspection",
    "ExternalDomainRecordScopeInputs",
    "ExternalDomainRecordScopeResolver",
    "inspect_external_domain_record_route",
    "invoke_external_domain_record",
    "resolve_external_domain_record_scope",
)
