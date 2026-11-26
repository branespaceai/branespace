from __future__ import annotations

import inspect
from collections.abc import Callable
from contextlib import ExitStack
from dataclasses import dataclass, field, replace
from enum import StrEnum
from pathlib import Path

from branespace.app.services.extensions.runtime import (
    ActivatedPluginManifestDigest,
    ActiveProviderInspectionResult,
    ModelInferenceProviderAuthorityDescriptor,
    MountedPluginRuntime,
    PluginRuntimeLoadingResult,
    PluginRuntimeLoadResult,
    PluginRuntimeLoadState,
    ProviderContractSidecarResult,
    handler_ready_active_capabilities,
    load_plugin_runtime_providers,
    runtime_admission_unavailable_reason,
    runtime_inspection_from_loading_result,
)
from branespace.app.services.extensions.runtime.loading.lifetime import runtime_result_scope
from branespace.app.services.extensions.runtime.mounted.mounted_currentness import (
    _PublishedRuntimeParticipant,
    _retain_published_runtime_participant,
)
from branespace.app.services.governance.capabilities.invocations.dtos import (
    PreparedCapabilityProviderInvocation,
)
from branespace.app.services.governance.capabilities.invocations.queries import (
    _invoke_typed_model_inference_provider,
)
from branespace.app.services.governance.permissions.storage import permission_read_session
from branespace.bootstrap.home.paths import resolve_home
from branespace.kernel.domain.capabilities.provider_failures import (
    provider_failure_code_or_default,
)
from branespace.kernel.domain.governance.permissions import RiskClass
from branespace.kernel.domain.governance.scoped_permissions import (
    ScopedPermissionGrant,
    ScopedPermissionGrantRecord,
    ScopedPermissionGrantStatus,
)
from branespace.kernel.domain.models.model_inference import (
    MODEL_INFER_CAPABILITY_NAME,
    ModelInferenceResponse,
    ModelInferenceStructuredResponse,
)
from branespace.kernel.domain.models.model_inference_authority import (
    ModelInferenceAuthorityScope,
    ModelInferenceAuthorityValidationError,
)
from branespace.kernel.ports.extensions.runtime_storage import PluginRuntimeStorageProvider
from branespace.kernel.ports.substrate.secrets import SecretVault
from branespace.kernel.ports.substrate.transactions import (
    TransactionCommittedCleanupError,
    TransactionOutcomeUnknownError,
)
from branespace.kernel.services.capabilities.registry import (
    ActiveCapabilityProviderDescriptor,
)

from . import invocation_events as model_invocation_events
from ._bound_contracts import (
    _BOUND_INFERENCE_AUTHORITY_DENIED_REASON as _BOUND_INFERENCE_AUTHORITY_DENIED_REASON,
)
from ._bound_contracts import (
    _BOUND_INFERENCE_OUTCOME_UNKNOWN_REASON as _BOUND_INFERENCE_OUTCOME_UNKNOWN_REASON,
)
from ._bound_contracts import (
    _BOUND_INFERENCE_PROVIDER_FAILED_REASON as _BOUND_INFERENCE_PROVIDER_FAILED_REASON,
)
from ._bound_contracts import (
    _BOUND_INFERENCE_REQUEST_INVALID_REASON as _BOUND_INFERENCE_REQUEST_INVALID_REASON,
)
from ._bound_contracts import (
    _BOUND_INFERENCE_RESPONSE_INVALID_REASON as _BOUND_INFERENCE_RESPONSE_INVALID_REASON,
)
from ._bound_contracts import (
    _BOUND_INFERENCE_SUCCEEDED_REASON as _BOUND_INFERENCE_SUCCEEDED_REASON,
)
from ._bound_contracts import (
    _BOUND_INFERENCE_UNAVAILABLE_REASON,
    _BOUND_RESULT_REASONS,
    _BoundInferenceRejected,
    _BoundModelInferenceInvocationResult,
    _child_invocation_id,
    _event_context,
    _host_authored_request,
    _prepared_child_invocation,
    _request_schema_id,
    _terminal_metadata,
    _validate_child_evidence,
    _validated_provider_response,
)
from ._local_invocation_values import _attempt_generic_trace
from .authority_queries import read_exact_model_inference_grant
from .bindings import (
    ModelInferenceProviderBindingContext,
    model_inference_provider_binding_context_from_plan,
    plan_model_inference_provider_bindings,
)

__all__: tuple[str, ...] = ()


class _CurrentInferenceChildState(StrEnum):
    READY = "ready"
    DENIED = "denied"
    UNAVAILABLE = "unavailable"


@dataclass(frozen=True, slots=True, repr=False)
class _PresealedModelInferenceChild:
    """Exact content-free primary-only inference evidence for one parent operation."""

    caller_activation: ActivatedPluginManifestDigest = field(repr=False)
    provider: ActiveCapabilityProviderDescriptor = field(repr=False)
    provider_activation: ActivatedPluginManifestDigest = field(repr=False)
    provider_contract: ProviderContractSidecarResult = field(repr=False)
    authority_scope: ModelInferenceAuthorityScope = field(repr=False)
    binding_context: ModelInferenceProviderBindingContext = field(repr=False)
    _runtime_snapshot: PluginRuntimeLoadingResult | None = field(
        default=None, repr=False, compare=False
    )
    _publication: _PublishedRuntimeParticipant | None = field(
        default=None, repr=False, compare=False
    )
    _storage_provider: PluginRuntimeStorageProvider | None = field(
        default=None, repr=False, compare=False
    )

    def __post_init__(self) -> None:
        try:
            _validate_child_evidence(self)
            if (self._publication is None) != (self._runtime_snapshot is None):
                raise ValueError
            if self._publication is not None and (
                type(self._publication) is not _PublishedRuntimeParticipant
                or type(self._runtime_snapshot) is not PluginRuntimeLoadingResult
                or self._storage_provider is None
                or self._publication._selected
                != tuple(
                    dict.fromkeys(
                        (self.caller_activation.plugin_id, self.provider.provider_plugin_id)
                    )
                )
            ):
                raise ValueError
        except Exception:
            raise ValueError(_BOUND_INFERENCE_UNAVAILABLE_REASON) from None


def _preseal_model_inference_child(
    *,
    caller_activation: ActivatedPluginManifestDigest,
    provider: ActiveCapabilityProviderDescriptor,
    provider_activation: ActivatedPluginManifestDigest,
    provider_contract: ProviderContractSidecarResult,
    authority_scope: ModelInferenceAuthorityScope,
    loading_result: PluginRuntimeLoadingResult,
    app_home: Path,
    plugin_source_roots: tuple[Path, ...],
    mounted_runtime: MountedPluginRuntime,
    storage_provider: PluginRuntimeStorageProvider,
) -> _PresealedModelInferenceChild:
    """Bind inert child metadata; invocation owns fresh runtime/grant admission."""

    plan = plan_model_inference_provider_bindings(
        active_capabilities=handler_ready_active_capabilities(
            loading_result,
            capability_name=MODEL_INFER_CAPABILITY_NAME,
        ),
        primary_provider_id=provider.provider_id,
        downstream_provider_id=None,
        downstream_requirements=loading_result.model_inference_downstream_requirements,
    )
    binding_context = model_inference_provider_binding_context_from_plan(plan)
    if binding_context is None:
        raise ValueError
    publication = _retain_published_runtime_participant(
        home=app_home,
        plugin_source_roots=plugin_source_roots,
        runtime_snapshot=loading_result,
        mounted_runtime=mounted_runtime,
        selected_plugin_ids=(caller_activation.plugin_id, provider.provider_plugin_id),
    )
    return _PresealedModelInferenceChild(
        caller_activation=caller_activation,
        provider=provider,
        provider_activation=provider_activation,
        provider_contract=provider_contract,
        authority_scope=authority_scope,
        binding_context=binding_context,
        _runtime_snapshot=loading_result if publication is not None else None,
        _publication=publication,
        _storage_provider=storage_provider,
    )


@dataclass(frozen=True, slots=True, repr=False)
class _CurrentInferenceChild:
    state: _CurrentInferenceChildState
    runtime: PluginRuntimeLoadingResult | None = field(default=None, repr=False)
    _publication: _PublishedRuntimeParticipant | None = field(default=None, repr=False)
    _child: object | None = field(default=None, repr=False)

    def __post_init__(self) -> None:
        if (
            type(self.state) is not _CurrentInferenceChildState
            or (
                self.state is _CurrentInferenceChildState.READY
                and type(self.runtime) is not PluginRuntimeLoadingResult
            )
            or (self.state is not _CurrentInferenceChildState.READY and self.runtime is not None)
        ):
            raise ValueError(_BOUND_INFERENCE_UNAVAILABLE_REASON)


def _invoke_presealed_model_inference(
    *,
    app_home: Path,
    plugin_source_roots: tuple[Path, ...],
    child: _PresealedModelInferenceChild,
    text_inputs: tuple[str, ...],
    artifact_inputs: tuple[object, ...] = (),
    max_output_tokens: int | None,
    command_origin: str,
    vault: SecretVault | None,
    pre_provider_revalidation: Callable[[], str | None],
) -> _BoundModelInferenceInvocationResult:
    """Invoke an unchanged ordinary or contextual child model contract."""

    return _invoke_presealed_child(
        app_home=app_home,
        plugin_source_roots=plugin_source_roots,
        child=child,
        text_inputs=text_inputs,
        artifact_inputs=artifact_inputs,
        max_output_tokens=max_output_tokens,
        command_origin=command_origin,
        vault=vault,
        pre_provider_revalidation=pre_provider_revalidation,
        structured_result=None,
    )


def _invoke_presealed_structured_model_inference(
    *,
    app_home: Path,
    plugin_source_roots: tuple[Path, ...],
    child: _PresealedModelInferenceChild,
    text_inputs: tuple[str, ...],
    result_schema_canonical_json: str,
    max_result_bytes: int,
    max_output_tokens: int | None,
    command_origin: str,
    vault: SecretVault | None,
    pre_provider_revalidation: Callable[[], str | None],
    invocation_id: str | None = None,
    prepare_context=None,
    on_provider_entry=None,
    pre_provider_read_revalidation=None,
) -> _BoundModelInferenceInvocationResult:
    """Invoke an exact structured child and release only a complete validated result."""

    return _invoke_presealed_child(
        app_home=app_home,
        plugin_source_roots=plugin_source_roots,
        child=child,
        text_inputs=text_inputs,
        artifact_inputs=(),
        max_output_tokens=max_output_tokens,
        command_origin=command_origin,
        vault=vault,
        pre_provider_revalidation=pre_provider_revalidation,
        structured_result=(result_schema_canonical_json, max_result_bytes),
        invocation_id=invocation_id,
        prepare_context=prepare_context,
        on_provider_entry=on_provider_entry,
        pre_provider_read_revalidation=pre_provider_read_revalidation,
    )


def _invoke_presealed_child(
    *,
    app_home: Path,
    plugin_source_roots: tuple[Path, ...],
    child: _PresealedModelInferenceChild,
    text_inputs: tuple[str, ...],
    artifact_inputs: tuple[object, ...],
    structured_result: tuple[str, int] | None,
    max_output_tokens: int | None,
    command_origin: str,
    vault: SecretVault | None,
    pre_provider_revalidation: Callable[[], str | None],
    invocation_id: str | None = None,
    prepare_context=None,
    on_provider_entry=None,
    pre_provider_read_revalidation=None,
) -> _BoundModelInferenceInvocationResult:
    result = None
    with ExitStack() as owners:

        def own(runtime):
            owners.enter_context(
                runtime_result_scope(
                    runtime,
                    owned=True,
                    preserve_result=lambda: type(result) is _BoundModelInferenceInvocationResult,
                )
            )

        result = _invoke_current_model_inference(
            app_home=app_home,
            plugin_source_roots=plugin_source_roots,
            child=child,
            text_inputs=text_inputs,
            artifact_inputs=artifact_inputs,
            structured_result=structured_result,
            max_output_tokens=max_output_tokens,
            command_origin=command_origin,
            vault=vault,
            pre_provider_revalidation=pre_provider_revalidation,
            invocation_id=invocation_id,
            prepare_context=prepare_context,
            on_provider_entry=on_provider_entry,
            pre_provider_read_revalidation=pre_provider_read_revalidation,
            _own_runtime=own,
        )
        return result


def _invoke_current_model_inference(
    *,
    app_home: Path,
    plugin_source_roots: tuple[Path, ...],
    child: _PresealedModelInferenceChild,
    text_inputs: tuple[str, ...],
    artifact_inputs: tuple[object, ...],
    structured_result: tuple[str, int] | None,
    max_output_tokens: int | None,
    command_origin: str,
    vault: SecretVault | None,
    pre_provider_revalidation: Callable[[], str | None],
    invocation_id: str | None = None,
    prepare_context=None,
    on_provider_entry=None,
    pre_provider_read_revalidation=None,
    _own_runtime,
) -> _BoundModelInferenceInvocationResult:
    """Invoke one exact child without accepting route or model overrides."""

    try:
        invocation_id = _child_invocation_id(invocation_id)
        if not isinstance(app_home, Path):
            raise ValueError
        resolved_home = resolve_home(app_home)
        source_roots = _require_source_roots(plugin_source_roots)
        if (
            type(child) is not _PresealedModelInferenceChild
            or type(command_origin) is not str
            or not command_origin
            or command_origin != command_origin.strip()
            or not callable(pre_provider_revalidation)
            or (
                pre_provider_read_revalidation is not None
                and not callable(pre_provider_read_revalidation)
            )
        ):
            raise ValueError
        _validate_child(child)
    except Exception:
        return _bound_result("unavailable")

    try:
        runtime = child._runtime_snapshot
        if runtime is None:
            runtime = load_plugin_runtime_providers(
                home=resolved_home,
                plugin_source_roots=source_roots,
            )
            _own_runtime(runtime)
        provider = runtime._publication_metadata.storage_provider
    except Exception:
        return _bound_result("unavailable")

    def admit(session, scope=None):
        current = _inspect_current_inference_child(
            app_home=resolved_home,
            plugin_source_roots=source_roots,
            child=child,
            _own_runtime=_own_runtime,
            _runtime=runtime,
            storage_session=session,
            transaction_scope=scope,
        )
        if current.state is not _CurrentInferenceChildState.READY:
            raise _BoundInferenceRejected(
                "authority_denied"
                if current.state is _CurrentInferenceChildState.DENIED
                else "unavailable"
            )
        return current

    def prepare(request=None):
        if request is None:
            try:
                request = _host_authored_request(
                    child=child,
                    text_inputs=text_inputs,
                    artifact_inputs=artifact_inputs,
                    max_output_tokens=max_output_tokens,
                    structured_result=structured_result,
                )
            except Exception:
                raise _BoundInferenceRejected("request_invalid") from None
        prepared = _prepared_child_invocation(
            app_home=resolved_home,
            plugin_source_roots=source_roots,
            runtime=runtime,
            child=child,
            request=request,
            command_origin=command_origin,
            vault=vault,
            invocation_id=invocation_id,
        )
        return (
            request,
            prepared,
            _event_context(request_envelope=prepared.request_envelope, child=child),
        )

    native, journal, validate_connection, prepared = None, None, None, None
    if prepare_context is not None:
        from branespace.kernel.domain.model_context.compaction import CompactionOutcomeUnknown

        try:
            # Context construction may invoke a compactor. Admit it before content
            # validation, then close storage before any caller/provider callback.
            with permission_read_session(
                resolved_home,
                provider,
                runtime_loading_result=runtime,
            ) as session:
                if (
                    pre_provider_read_revalidation is not None
                    and pre_provider_read_revalidation(session) is not None
                ):
                    raise _BoundInferenceRejected("unavailable")
                admit(session)
                request, prepared, event_context = prepare()
            native, journal, validate_connection = prepare_context(prepared)
            request, prepared, event_context = prepare(type(request)(native.payload))
        except _BoundInferenceRejected as exc:
            return _bound_result(exc.state)
        except (
            CompactionOutcomeUnknown,
            TransactionOutcomeUnknownError,
            TransactionCommittedCleanupError,
        ):
            return _bound_result("outcome_unknown")
        except Exception:
            return _bound_result("unavailable")

    try:
        with model_invocation_events._model_fact_transaction(runtime) as (session, scope):
            checkpoint = session.transactions.phase_checkpoint(scope)
            current = admit(session, scope)
            if prepared is None:
                request, prepared, event_context = prepare()
            report_failure = model_invocation_events.capture_operational_failure(
                prepared,
                event_context,
                storage_session=session,
            )
            session.transactions.require_phase_unchanged(scope, checkpoint)
            started = model_invocation_events.record_model_invocation_started_event_in_current_transaction(
                events=session.events,
                scope=scope,
                context=event_context,
            )
            checkpoint = session.transactions.phase_checkpoint(scope)
            if session.events.get_event(started.id) != started:
                raise ValueError("model started receipt is invalid")
            session.transactions.require_phase_unchanged(scope, checkpoint)
    except _BoundInferenceRejected as exc:
        return _bound_result(exc.state)
    except TransactionOutcomeUnknownError, TransactionCommittedCleanupError:
        return _bound_result("outcome_unknown")
    except Exception:
        return _bound_result("unavailable")

    if pre_provider_read_revalidation is not None:
        try:
            # This new read belongs to provider entry, after the model claim.
            # Parent and exact child checks share it; no preparation observation
            # or claim snapshot is carried across that boundary.
            with permission_read_session(
                resolved_home,
                provider,
                runtime_loading_result=runtime,
            ) as session:
                if pre_provider_read_revalidation(session) is not None:
                    raise _BoundInferenceRejected("unavailable")
                current = admit(session)
        except _BoundInferenceRejected as exc:
            return _bound_result(exc.state)
        except Exception:
            return _bound_result("unavailable")
    else:
        outer_state = _inspect_outer_revalidation(pre_provider_revalidation)
        if outer_state is not _CurrentInferenceChildState.READY:
            return _bound_result(
                "authority_denied"
                if outer_state is _CurrentInferenceChildState.DENIED
                else "unavailable"
            )
        current = _inspect_current_inference_child(
            app_home=resolved_home,
            plugin_source_roots=source_roots,
            child=child,
            _previous=current,
            _own_runtime=_own_runtime,
        )
    if current.state is not _CurrentInferenceChildState.READY:
        return _bound_result(
            "authority_denied"
            if current.state is _CurrentInferenceChildState.DENIED
            else "unavailable"
        )

    def native_current():
        if native is not None:
            native.require_dispatch(model_guard=pre_provider_revalidation)
        elif pre_provider_revalidation() is not None:
            raise ValueError("model authority changed")
        return True

    try:
        if on_provider_entry is not None:
            on_provider_entry()
        provider_result = _invoke_typed_model_inference_provider(
            _replace_runtime(prepared, runtime=current.runtime),
            expected_command_origin=command_origin,
            expected_authority_scope=child.authority_scope,
            native_model_request=None if native is None else native.native_request,
            model_reasoning_effort=None if native is None else native.reasoning_effort,
            operation_authority_guard=native_current if native is not None else None,
            connection_record_validator=(
                validate_connection
                if native is None
                else native.connection_validator(native_current, fallback=validate_connection)
            ),
        )
    except Exception:
        report_failure("outcome_unknown")
        return _bound_result("outcome_unknown")
    else:
        result_state, response, generic_trace_state = _validated_provider_response(
            result=provider_result,
            request_schema_id=_request_schema_id(child),
            request=request,
        )
        provider_failure_code = (
            provider_failure_code_or_default(provider_result.provider_error_reason)
            if result_state in {"provider_failed", "outcome_unknown"}
            else None
        )
    if result_state == "unavailable":
        return _bound_result("unavailable")
    try:
        with model_invocation_events._model_fact_transaction(runtime) as (session, scope):
            metadata = _terminal_metadata(result_state, provider_failure_code=provider_failure_code)
            published = NotImplemented
            if native is not None:
                from branespace.app.services.models.context.journal import publish_model_return

                fields = model_invocation_events.model_terminal_fields(
                    context=event_context, **metadata
                )
                published = publish_model_return(
                    journal, native, (fields,), session=session, scope=scope
                )
            if published is NotImplemented:
                terminal = model_invocation_events.record_model_invocation_terminal_event_in_current_transaction(
                    events=session.events, scope=scope, context=event_context, **metadata
                )
                if native is not None:
                    journal.record_model_use_in_session(
                        native, terminal, session=session, scope=scope
                    )
                checkpoint = session.transactions.phase_checkpoint(scope)
                if session.events.get_event(terminal.id) != terminal:
                    raise ValueError("model terminal receipt is invalid")
                session.transactions.require_phase_unchanged(scope, checkpoint)
            else:
                (terminal,) = published
    except TransactionOutcomeUnknownError, TransactionCommittedCleanupError:
        report_failure("outcome_unknown", provider_failure_code)
        return _bound_result_with_trace(
            prepared=prepared,
            state="outcome_unknown",
            trace_state=generic_trace_state,
            provider_failure_code=provider_failure_code,
        )
    except Exception:
        report_failure("outcome_unknown", provider_failure_code)
        return _bound_result_with_trace(
            prepared=prepared,
            state="outcome_unknown",
            trace_state=generic_trace_state,
            provider_failure_code=provider_failure_code,
        )
    report_failure(result_state, provider_failure_code)
    return _bound_result_with_trace(
        prepared=prepared,
        state=result_state,
        response=response,
        trace_state=generic_trace_state,
        provider_failure_code=provider_failure_code,
    )


def _inspect_current_inference_child(
    *,
    app_home: Path,
    plugin_source_roots: tuple[Path, ...],
    child: _PresealedModelInferenceChild,
    _previous: _CurrentInferenceChild | None = None,
    _own_runtime,
    storage_session=None,
    transaction_scope=None,
    _runtime=None,
) -> _CurrentInferenceChild:
    try:
        _validate_child(child)
        if _previous is not None and _previous._child is not child:
            raise ValueError
        publication = child._publication if _previous is None else _previous._publication
        if publication is None:
            if child._storage_provider is not None:
                raise ValueError
            runtime = _runtime
            if runtime is None:
                if storage_session is not None:
                    raise ValueError
                runtime = load_plugin_runtime_providers(
                    home=app_home, plugin_source_roots=plugin_source_roots
                )
                _own_runtime(runtime)
        else:
            runtime = child._runtime_snapshot if _previous is None else _previous.runtime
        if publication is not None:
            publication._require_local_identity(
                runtime_snapshot=runtime, home=app_home, plugin_source_roots=plugin_source_roots
            )
        if (
            type(runtime) is not PluginRuntimeLoadingResult
            or runtime_admission_unavailable_reason(
                runtime,
                caller_plugin_id=child.caller_activation.plugin_id,
            )
            is not None
        ):
            return _CurrentInferenceChild(_CurrentInferenceChildState.UNAVAILABLE)
        registry = runtime.active_capabilities
        if not registry.has_plugin(
            child.caller_activation.plugin_id
        ) or not registry.plugin_requires(
            child.caller_activation.plugin_id,
            MODEL_INFER_CAPABILITY_NAME,
        ):
            return _CurrentInferenceChild(_CurrentInferenceChildState.UNAVAILABLE)
        providers = tuple(
            provider
            for provider in registry.descriptors_for(MODEL_INFER_CAPABILITY_NAME)
            if provider.provider_id == child.provider.provider_id
        )
        inspection = runtime_inspection_from_loading_result(
            runtime,
            source_roots=plugin_source_roots,
        )
        provider_inspections = tuple(
            candidate
            for candidate in inspection.active_providers
            if (
                candidate.provider_id,
                candidate.provider_plugin_id,
                candidate.capability_name,
            )
            == (
                child.provider.provider_id,
                child.provider.provider_plugin_id,
                MODEL_INFER_CAPABILITY_NAME,
            )
        )
        caller_activations = tuple(
            activation
            for activation in runtime.activated_manifest_digests
            if activation.plugin_id == child.caller_activation.plugin_id
        )
        provider_activations = tuple(
            activation
            for activation in runtime.activated_manifest_digests
            if activation.plugin_id == child.provider.provider_plugin_id
        )
        sidecars = tuple(
            sidecar
            for sidecar in runtime.provider_contract_sidecars
            if sidecar.provider_id == child.provider.provider_id
            and sidecar.provider_plugin_id == child.provider.provider_plugin_id
            and sidecar.capability_name == MODEL_INFER_CAPABILITY_NAME
            and sidecar.steward_plugin_id == child.provider_contract.steward_plugin_id
            and sidecar.contract_id == child.provider_contract.contract_id
            and sidecar.contract_digest == child.provider_contract.contract_digest
        )
        loaded_results = tuple(
            result
            for result in runtime.plugin_results
            if result.plugin_id == child.provider.provider_plugin_id
        )
        authorities = tuple(
            authority
            for authority in runtime.model_inference_authorities
            if (
                authority.provider_id,
                authority.provider_plugin_id,
            )
            == (
                child.provider.provider_id,
                child.provider.provider_plugin_id,
            )
        )
        if (
            len(providers) != 1
            or type(providers[0]) is not ActiveCapabilityProviderDescriptor
            or len(provider_inspections) != 1
            or type(provider_inspections[0]) is not ActiveProviderInspectionResult
            or provider_inspections[0].risk_class != RiskClass.HIGH.value
            or provider_inspections[0].handler_registered is not True
            or len(caller_activations) != 1
            or type(caller_activations[0]) is not ActivatedPluginManifestDigest
            or len(provider_activations) != 1
            or type(provider_activations[0]) is not ActivatedPluginManifestDigest
            or len(sidecars) != 1
            or type(sidecars[0]) is not ProviderContractSidecarResult
            or len(loaded_results) != 1
            or type(loaded_results[0]) is not PluginRuntimeLoadResult
            or len(authorities) != 1
            or type(authorities[0]) is not ModelInferenceProviderAuthorityDescriptor
        ):
            return _CurrentInferenceChild(_CurrentInferenceChildState.UNAVAILABLE)
        loaded = loaded_results[0]
        if (
            loaded.state is not PluginRuntimeLoadState.LOADED
            or type(loaded.provider_ids) is not tuple
            or type(loaded.provider_handler_ids) is not tuple
            or type(loaded.provider_contract_sidecars) is not tuple
            or loaded.provider_ids.count(child.provider.provider_id) != 1
            or loaded.provider_handler_ids.count(child.provider.provider_id) != 1
            or loaded.provider_contract_sidecars.count(sidecars[0]) != 1
        ):
            return _CurrentInferenceChild(_CurrentInferenceChildState.UNAVAILABLE)
        authority = authorities[0]
        current_scope = ModelInferenceAuthorityScope.from_parts(
            provider_id=providers[0].provider_id,
            provider_plugin_id=providers[0].provider_plugin_id,
            provider_class=authority.provider_class,
            model_id=child.authority_scope.payload["model"]["model_id"],
            data_egress_class=authority.data_egress_class,
            connection_type_id=authority.connection_type_id,
        )
        plan = plan_model_inference_provider_bindings(
            active_capabilities=handler_ready_active_capabilities(
                runtime,
                capability_name=MODEL_INFER_CAPABILITY_NAME,
            ),
            primary_provider_id=child.provider.provider_id,
            downstream_provider_id=None,
            downstream_requirements=runtime.model_inference_downstream_requirements,
        )
        current_binding = model_inference_provider_binding_context_from_plan(plan)
        if type(current_binding) is not ModelInferenceProviderBindingContext:
            return _CurrentInferenceChild(_CurrentInferenceChildState.UNAVAILABLE)
    except (
        AttributeError,
        KeyError,
        ModelInferenceAuthorityValidationError,
        OSError,
        RuntimeError,
        TypeError,
        ValueError,
    ):
        return _CurrentInferenceChild(_CurrentInferenceChildState.UNAVAILABLE)
    if (
        providers[0] != child.provider
        or caller_activations[0] != child.caller_activation
        or provider_activations[0] != child.provider_activation
        or sidecars[0] != child.provider_contract
        or current_scope != child.authority_scope
        or current_binding != child.binding_context
    ):
        return _CurrentInferenceChild(_CurrentInferenceChildState.DENIED)
    if publication is None:
        try:
            publication = _retain_published_runtime_participant(
                home=app_home,
                plugin_source_roots=plugin_source_roots,
                runtime_snapshot=runtime,
                selected_plugin_ids=(
                    child.caller_activation.plugin_id,
                    child.provider.provider_plugin_id,
                ),
            )
            if publication is None:
                raise ValueError
        except AttributeError, RuntimeError, TypeError, ValueError:
            return _CurrentInferenceChild(_CurrentInferenceChildState.UNAVAILABLE)
    grant_state = _exact_grant_state(
        app_home=app_home,
        child=child,
        runtime_snapshot=runtime,
        publication=publication,
        plugin_source_roots=plugin_source_roots,
        storage_session=storage_session,
        transaction_scope=transaction_scope,
    )
    if grant_state is not _CurrentInferenceChildState.READY:
        return _CurrentInferenceChild(grant_state)
    return _CurrentInferenceChild(
        _CurrentInferenceChildState.READY,
        runtime=runtime,
        _publication=publication,
        _child=child,
    )


def _exact_grant_state(
    *,
    app_home: Path,
    child: _PresealedModelInferenceChild,
    runtime_snapshot: PluginRuntimeLoadingResult,
    publication: _PublishedRuntimeParticipant | None = None,
    plugin_source_roots: tuple[Path, ...] = (),
    storage_session=None,
    transaction_scope=None,
) -> _CurrentInferenceChildState:
    try:
        expected = ScopedPermissionGrant(
            caller_plugin_id=child.caller_activation.plugin_id,
            capability_name=MODEL_INFER_CAPABILITY_NAME,
            risk_class=RiskClass.HIGH,
            authority_scope_schema_id=child.authority_scope.schema_id,
            authority_scope_digest=child.authority_scope.digest,
        )
        records = read_exact_model_inference_grant(
            app_home=app_home,
            expected=expected,
            storage_provider=runtime_snapshot._publication_metadata.storage_provider,
            runtime_loading_result=runtime_snapshot,
            storage_session=storage_session,
            transaction_scope=transaction_scope,
        )
        if publication is not None:
            publication._require_local_identity(
                runtime_snapshot=runtime_snapshot,
                home=app_home,
                plugin_source_roots=plugin_source_roots,
            )
    except Exception:
        return _CurrentInferenceChildState.UNAVAILABLE
    if type(records) is not tuple or len(records) != 1:
        return _CurrentInferenceChildState.UNAVAILABLE
    record = records[0]
    if record is None or (
        type(record) is ScopedPermissionGrantRecord
        and record.status is ScopedPermissionGrantStatus.REVOKED
    ):
        return _CurrentInferenceChildState.DENIED
    if (
        type(record) is not ScopedPermissionGrantRecord
        or record.caller_plugin_id != expected.caller_plugin_id
        or record.capability_name != expected.capability_name
        or record.risk_class is not RiskClass.HIGH
        or record.authority_scope_schema_id != expected.authority_scope_schema_id
        or record.authority_scope_digest != expected.authority_scope_digest
        or record.authority_scope != child.authority_scope.payload
        or record.status is not ScopedPermissionGrantStatus.ACTIVE
    ):
        return _CurrentInferenceChildState.UNAVAILABLE
    return _CurrentInferenceChildState.READY


def _replace_runtime(
    prepared: PreparedCapabilityProviderInvocation,
    *,
    runtime: PluginRuntimeLoadingResult | None,
) -> PreparedCapabilityProviderInvocation:
    return replace(prepared, runtime_loading_result=runtime)


def _inspect_outer_revalidation(
    callback: Callable[[], str | None],
) -> _CurrentInferenceChildState:
    try:
        state = callback()
    except Exception:
        return _CurrentInferenceChildState.UNAVAILABLE
    try:
        if inspect.isawaitable(state) or inspect.isgenerator(state) or inspect.isasyncgen(state):
            _close_escaped_callable_result(state)
            return _CurrentInferenceChildState.UNAVAILABLE
    except Exception:
        return _CurrentInferenceChildState.UNAVAILABLE
    if state is None:
        return _CurrentInferenceChildState.READY
    if type(state) is str and state == "authority_denied":
        return _CurrentInferenceChildState.DENIED
    return _CurrentInferenceChildState.UNAVAILABLE


def _close_escaped_callable_result(result: object) -> None:
    if inspect.isasyncgen(result):
        closer = getattr(result, "aclose", None)
        if callable(closer):
            pending_close = closer()
            close = getattr(pending_close, "close", None)
            if callable(close):
                close()
        return
    if not (inspect.isawaitable(result) or inspect.isgenerator(result)):
        return
    close = getattr(result, "close", None)
    if callable(close):
        close()


def _validate_child(child: _PresealedModelInferenceChild) -> None:
    if type(child) is not _PresealedModelInferenceChild:
        raise ValueError
    child.__post_init__()


def _require_source_roots(plugin_source_roots: tuple[Path, ...]) -> tuple[Path, ...]:
    if type(plugin_source_roots) is not tuple or any(
        not isinstance(root, Path) for root in plugin_source_roots
    ):
        raise ValueError
    return tuple(Path(root) for root in plugin_source_roots)


def _bound_result_with_trace(
    *,
    prepared: PreparedCapabilityProviderInvocation,
    state: str,
    response: ModelInferenceResponse | ModelInferenceStructuredResponse | None = None,
    trace_state: str | None = None,
    provider_failure_code: str | None = None,
) -> _BoundModelInferenceInvocationResult:
    _attempt_generic_trace(
        prepared=prepared,
        state=state if trace_state is None else trace_state,
        provider_failure_code=provider_failure_code,
    )
    return _bound_result(state, response=response)


def _bound_result(
    state: str,
    *,
    response: ModelInferenceResponse | ModelInferenceStructuredResponse | None = None,
) -> _BoundModelInferenceInvocationResult:
    return _BoundModelInferenceInvocationResult(
        invocation_state=state,
        invocation_reason=_BOUND_RESULT_REASONS[state],
        response=response,
    )
