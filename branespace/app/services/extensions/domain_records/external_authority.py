from __future__ import annotations

from collections.abc import Iterable
from contextlib import nullcontext, suppress
from pathlib import Path
from threading import Lock, get_ident
from typing import Any, Literal

from branespace.app.services.extensions.runtime import MountedPluginRuntime
from branespace.app.services.governance.capabilities.invocations.results import (
    _close_escaped_provider_return,
    _is_escaped_provider_return,
    provider_payload_contains_revealed_secret,
)
from branespace.kernel.domain.domain_records.external_authority import (
    DomainRecordExternalAuthorityRequest,
    DomainRecordExternalAuthorityResponse,
    validate_domain_record_external_authority_response_for_request,
)
from branespace.kernel.domain.domain_records.external_authority_provider_context import (
    DomainRecordExternalAuthorityProviderContextUnavailableError,
    seal_domain_record_external_authority_provider_context,
)
from branespace.kernel.domain.substrate.secrets import SecretRef
from branespace.kernel.ports.substrate.secrets import SecretVault

from .external_authority_admission import (
    _authority_coordinate,
    _bind_invocation_grant,
    _current_invocation_state,
    _external_record_storage,
    _matches_expected_inspection_scope,
    _preseal_external_domain_record_route,
    _provider_record_declarations,
    _required_secrets_present,
    _revalidate_preseal,
    _scope_from_preseal,
    _selected_external_domain_record_authority,
    _structural_inputs,
    resolve_external_domain_record_scope,
)
from .external_authority_responses import (
    _request_for_provider,
    _response_for_host,
    _tombstone_pre_read_request,
    _validate_inbound_cursor_revision,
    _validate_mutation_response_correlation,
    _validate_provider_trace,
    _validate_request_against_preseal,
    _validated_response_projections,
    _validated_tombstone_pre_read,
)
from .external_authority_values import (
    _DENIED_REASON,
    _MUTATION_OPERATIONS,
    _OUTCOME_UNKNOWN_REASON,
    _READ_ONLY_OPERATIONS,
    _READY_REASON,
    _REQUEST_INVALID_REASON,
    _SUCCEEDED_REASON,
    _UNAVAILABLE_REASON,
    ExternalDomainRecordDeclarationCoordinate,
    ExternalDomainRecordInvocationResult,
    ExternalDomainRecordInvocationState,
    ExternalDomainRecordProjection,
    ExternalDomainRecordRouteBlocker,
    ExternalDomainRecordRouteInspection,
    ExternalDomainRecordScopeInputs,
    ExternalDomainRecordScopeResolver,
    _AuthoritySelectionDenied,
    _RouteInspectionFailure,
    _TombstonePreReadEvidence,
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
    storage_session=None,
    _record_storage=None,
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
                storage_session=storage_session,
                record_storage=_record_storage,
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
    if (
        operation not in {"inspect_action", "query", "read", "create", "replace", "tombstone"}
        and expected_authority_scope_digest is not None
    ):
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
    storage_session=None,
    record_storage=None,
) -> ExternalDomainRecordRouteInspection:
    storage = (
        record_storage
        if record_storage is not None
        else _external_record_storage(
            app_home=app_home,
            plugin_source_roots=plugin_source_roots,
            mounted_runtime=mounted_runtime,
        )
    )
    with (
        nullcontext(storage_session)
        if storage_session is not None
        else nullcontext(None)
        if storage is None
        else storage.snapshot()
    ) as session:
        preseal = _preseal_external_domain_record_route(
            app_home=app_home,
            plugin_source_roots=plugin_source_roots,
            mounted_runtime=mounted_runtime,
            declaring_plugin_id=declaring_plugin_id,
            authority_mode_id=authority_mode_id,
            record_storage=storage,
            storage_session=session,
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
        storage = _external_record_storage(
            app_home=app_home,
            plugin_source_roots=plugin_source_roots,
            mounted_runtime=mounted_runtime,
        )
        with nullcontext(None) if storage is None else storage.snapshot() as session:
            selected, activated_catalog = _selected_external_domain_record_authority(
                app_home=app_home,
                plugin_source_roots=plugin_source_roots,
                declaring_plugin_id=declaring_plugin_id,
                authority_mode_id=authority_mode_id,
                storage_session=session,
            )
            preseal = _preseal_external_domain_record_route(
                app_home=app_home,
                plugin_source_roots=plugin_source_roots,
                mounted_runtime=mounted_runtime,
                declaring_plugin_id=declaring_plugin_id,
                authority_mode_id=authority_mode_id,
                activated_catalog=activated_catalog,
                record_storage=storage,
                storage_session=session,
            )
    except _AuthoritySelectionDenied:
        return _invocation_result("authority_denied")
    except Exception:
        return _invocation_result("unavailable")
    try:
        scope = _scope_from_preseal(
            preseal,
            settings_revision=selected.settings_revision,
            scope_resolver=scope_resolver,
        )
        preseal = _bind_invocation_grant(preseal, scope=scope)
    except Exception:
        return _invocation_result("unavailable")
    if (
        request.operation != "inspect_action"
        and expected_authority_scope_digest is not None
        and not _matches_expected_inspection_scope(expected_authority_scope_digest, scope=scope)
    ):
        return _invocation_result("authority_conflict")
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
                and (
                    request.operation == "inspect_action"
                    or expected_authority_scope_digest is not None
                )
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
        "authority_conflict": "Domain-record authority changed. Reopen the record.",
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
