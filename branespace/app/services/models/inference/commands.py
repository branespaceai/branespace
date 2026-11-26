from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping, Sequence
from contextlib import ExitStack, nullcontext
from dataclasses import replace
from pathlib import Path
from typing import Any

from branespace.app.services.extensions.runtime import (
    ModelInferenceProviderAuthorityDescriptor,
    PluginRuntimeLoadingResult,
    handler_ready_active_capabilities,
    load_plugin_runtime_providers,
)
from branespace.app.services.extensions.runtime.loading.lifetime import (
    runtime_result_handoff,
    runtime_result_scope,
)
from branespace.app.services.governance.capabilities.invocation_envelopes.queries import (
    request_envelope_from_preflight,
)
from branespace.app.services.governance.capabilities.invocation_traces import (
    CapabilityProviderTracedInvocationResult,
    trace_capability_provider_invocation_result,
)
from branespace.app.services.governance.capabilities.invocations import (
    CapabilityProviderInvocationResult,
    PreparedCapabilityProviderInvocation,
)
from branespace.app.services.governance.capabilities.invocations.queries import (
    _invoke_untyped_prepared_capability_provider,
    _prepare_untyped_capability_provider_invocation,
)
from branespace.app.services.models.inference.bindings import (
    CALLER_SUPPLIED_DOWNSTREAM_REQUIREMENT_REASON,
    ModelInferenceDownstreamProviderRequirementDeclaration,
    ModelInferenceProviderBindingContext,
    model_inference_provider_binding_context_from_plan,
    plan_model_inference_provider_bindings,
)
from branespace.app.services.models.inference.invocation_events import (
    MODEL_INVOCATION_RECORD_FAILED_REASON,
    ModelInvocationEventContext,
    _model_fact_transaction,
    capture_operational_failure,
    model_invocation_context_from_prepared,
    record_model_invocation_started_event_in_current_transaction,
    record_terminal_event_best_effort,
)
from branespace.kernel.domain.capabilities.capability_invocations import (
    CapabilityInvocationRequestEnvelope,
)
from branespace.kernel.domain.models.model_inference import (
    MODEL_INFER_CAPABILITY_NAME,
    MODEL_INFER_CONTRACT_STEWARD_PLUGIN_ID,
    ModelInferenceContractValidationError,
    ModelInferenceRequest,
    ModelInferenceResponse,
    selected_model_id,
)
from branespace.kernel.domain.models.model_inference_contextual import (
    MODEL_INFER_CONTEXTUAL_CONTRACT_DIGEST,
    MODEL_INFER_CONTEXTUAL_CONTRACT_ID,
    ContextualModelInferenceContractValidationError,
    ContextualModelInferenceRequest,
)
from branespace.kernel.domain.substrate.storage import CoreHistoryAdmission
from branespace.kernel.ports.governance.permissions import PermissionGrantReadError
from branespace.kernel.ports.substrate.secrets import SecretVault

from ._local_invocation_values import (
    LOCAL_MODEL_INPUT_BLOCKS_EMPTY_REASON as LOCAL_MODEL_INPUT_BLOCKS_EMPTY_REASON,
)
from ._local_invocation_values import (
    LOCAL_MODEL_INPUT_EMPTY_REASON as LOCAL_MODEL_INPUT_EMPTY_REASON,
)
from ._local_invocation_values import (
    local_model_inference_request_payload as local_model_inference_request_payload,
)
from ._local_invocation_values import (
    local_model_inference_request_payload_from_text_blocks as local_model_inference_request_payload_from_text_blocks,
)
from ._local_invocation_values import (
    local_model_inference_result_from_trace as local_model_inference_result_from_trace,
)
from ._local_invocation_values import (
    selected_metadata_from_invocation as selected_metadata_from_invocation,
)
from ._local_invocation_values import (
    text_outputs_from_invocation as text_outputs_from_invocation,
)
from .authority_queries import (
    MODEL_AUTHORITY_SCOPE_UNAVAILABLE_REASON as MODEL_AUTHORITY_SCOPE_UNAVAILABLE_REASON,
)
from .authority_queries import (
    SCOPED_MODEL_AUTHORITY_REQUIRED_REASON as SCOPED_MODEL_AUTHORITY_REQUIRED_REASON,
)
from .authority_queries import (
    SELECTED_MODEL_ID_REQUIRED_REASON as SELECTED_MODEL_ID_REQUIRED_REASON,
)
from .authority_queries import ModelAdmissionRead
from .authority_queries import (
    ModelInferenceAuthorityDecision as ModelInferenceAuthorityDecision,
)
from .authority_queries import (
    decide_model_inference_authority as decide_model_inference_authority,
)
from .delegation_runtime import (
    CompositeModelDelegationController,
    finalize_composite_model_delegation,
)
from .dtos import BoundModelInferenceInvocationResult, LocalModelInferenceInvocationResult

MODEL_CONTEXTUAL_CONTRACT_REQUIRED_REASON = (
    "selected provider does not implement contextual model inference."
)
GENERIC_HIGH_RISK_GRANT_REQUIRED_REASON = "risk class high requires an explicit grant."
MODEL_BINDING_CONTEXT_UNDELIVERABLE_REASON = (
    "selected provider handler cannot receive model inference binding context."
)
MODEL_REVALIDATION_DRIFT_REASON = (
    "prepared model invocation no longer matches current capability admission."
)


def invoke_local_model_inference(
    *,
    home: Path | None,
    caller_plugin_id: str,
    provider_id: str,
    model_id: str,
    input_text: str,
    command_origin: str,
    plugin_source_roots: Iterable[Path] = (),
    vault: SecretVault | None = None,
    storage_provider=None,
    native_stats_repository=None,
) -> LocalModelInferenceInvocationResult:
    payload = local_model_inference_request_payload(
        input_text=input_text,
        model_id=model_id,
    )
    traced = invoke_model_inference_with_trace(
        native_stats_repository=native_stats_repository,
        storage_provider=storage_provider,
        home=home,
        caller_plugin_id=caller_plugin_id,
        command_origin=command_origin,
        payload=payload,
        provider_id=provider_id,
        plugin_source_roots=plugin_source_roots,
        vault=vault,
    )
    return local_model_inference_result_from_trace(
        traced=traced,
        selected_model_id=model_id,
    )


def invoke_model_inference_with_trace(
    *,
    home: Path | None,
    caller_plugin_id: str,
    command_origin: str,
    payload: Any,
    provider_id: str | None = None,
    downstream_provider_id: str | None = None,
    downstream_requirement_declarations: Iterable[
        ModelInferenceDownstreamProviderRequirementDeclaration
    ] = (),
    plugin_source_roots: Iterable[Path] = (),
    vault: SecretVault | None = None,
    runtime_loading_result: PluginRuntimeLoadingResult | None = None,
    storage_provider=None,
    native_stats_repository=None,
) -> CapabilityProviderTracedInvocationResult:
    with ExitStack() as owners:
        invocation_result = invoke_model_inference(
            _runtime_owners=owners,
            native_stats_repository=native_stats_repository,
            storage_provider=storage_provider,
            home=home,
            caller_plugin_id=caller_plugin_id,
            command_origin=command_origin,
            payload=payload,
            provider_id=provider_id,
            downstream_provider_id=downstream_provider_id,
            downstream_requirement_declarations=downstream_requirement_declarations,
            plugin_source_roots=plugin_source_roots,
            vault=vault,
            runtime_loading_result=runtime_loading_result,
        )
        traced = trace_capability_provider_invocation_result(invocation_result)
        if traced.invocation_result._open_trace_storage is not None:
            traced = replace(
                traced, invocation_result=replace(traced.invocation_result, _storage_provider=None)
            )
        return traced


def invoke_model_inference(
    *,
    home: Path | None,
    caller_plugin_id: str,
    command_origin: str,
    payload: Any,
    provider_id: str | None = None,
    downstream_provider_id: str | None = None,
    downstream_requirement_declarations: Iterable[
        ModelInferenceDownstreamProviderRequirementDeclaration
    ] = (),
    plugin_source_roots: Iterable[Path] = (),
    vault: SecretVault | None = None,
    runtime_loading_result: PluginRuntimeLoadingResult | None = None,
    storage_provider=None,
    native_stats_repository=None,
    _runtime_owners: ExitStack | None = None,
) -> CapabilityProviderInvocationResult:
    with ExitStack() if _runtime_owners is None else nullcontext(_runtime_owners) as owners:
        prepared = prepare_model_inference_provider_invocation(
            native_stats_repository=native_stats_repository,
            storage_provider=storage_provider,
            home=home,
            caller_plugin_id=caller_plugin_id,
            command_origin=command_origin,
            payload=payload,
            provider_id=provider_id,
            downstream_provider_id=downstream_provider_id,
            downstream_requirement_declarations=downstream_requirement_declarations,
            plugin_source_roots=plugin_source_roots,
            vault=vault,
            runtime_loading_result=runtime_loading_result,
        )

        runtime = prepared.runtime_loading_result
        result = None
        owners.enter_context(
            runtime_result_scope(
                runtime,
                owned=runtime_loading_result is None,
                preserve_result=lambda: result is not None,
            )
        )
        result = invoke_prepared_model_inference_provider(prepared)
        selection = (
            runtime._owned_storage
            if runtime_loading_result is None and runtime is not None
            else None
        )
        if selection is not None:
            # A separately requested trace can verify this exact binding and history later.
            preparation = result.preparation
            if preparation is not None and preparation.preflight is not None:
                preparation = replace(
                    preparation,
                    preflight=replace(preparation.preflight, runtime_loading_result=None),
                )
            result = replace(
                result,
                preparation=preparation,
                _open_trace_storage=selection.deferred_trace_storage(),
                _storage_provider=result._storage_provider if _runtime_owners is not None else None,
            )
        return result


def invoke_prepared_model_inference_provider(
    prepared: PreparedCapabilityProviderInvocation,
) -> CapabilityProviderInvocationResult:
    from branespace.app.services.governance.capabilities.invocations.queries import (
        with_prepared_storage,
    )

    return with_prepared_storage(prepared, _invoke_prepared_model_inference_provider(prepared))


def _invoke_prepared_model_inference_provider(
    prepared: PreparedCapabilityProviderInvocation,
) -> CapabilityProviderInvocationResult:
    if prepared.preparation.preparation_state != "ready":
        return _invoke_untyped_prepared_capability_provider(prepared, revalidate=False)
    model_event_context = model_invocation_context_from_prepared(prepared)
    try:
        with _model_fact_transaction(prepared.runtime_loading_result) as (session, scope):
            current_prepared = revalidate_prepared_model_inference_provider(
                prepared,
                _storage_session=session,
                _transaction_scope=scope,
            )
            if current_prepared is None:
                report_failure = capture_operational_failure(
                    prepared,
                    model_event_context,
                    storage_session=session,
                )
                if model_event_context is not None:
                    record_model_invocation_started_event_in_current_transaction(
                        events=session.events,
                        context=model_event_context,
                        scope=scope,
                    )
    except Exception:
        return model_invocation_record_failed_result(prepared)
    if current_prepared is not None:
        return _invoke_untyped_prepared_capability_provider(current_prepared, revalidate=False)

    delegation_controller = composite_delegation_controller_from_prepared(
        prepared,
        model_event_context=model_event_context,
    )
    binding_context = prepared.operation_binding_context
    if (
        isinstance(binding_context, ModelInferenceProviderBindingContext)
        and binding_context.downstream_required
        and delegation_controller is None
    ):
        return model_invocation_record_failed_result(prepared)

    result = _invoke_untyped_prepared_capability_provider(
        prepared,
        revalidate=False,
        bound_model_inference_invoker=(
            delegation_controller.invoke if delegation_controller is not None else None
        ),
    )
    if result.invocation_state == "succeeded" and result.response_envelope is not None:
        try:
            ModelInferenceResponse.from_payload(result.response_envelope.data)
        except ModelInferenceContractValidationError as exc:
            result = _model_response_invalid_result(result=result, reason=str(exc))

    if model_event_context is not None:
        if delegation_controller is not None:
            result = finalize_composite_model_delegation(
                controller=delegation_controller,
                context=model_event_context,
                result=result,
            )
        else:
            record_terminal_event_best_effort(
                runtime_snapshot=prepared.runtime_loading_result,
                app_home=prepared.preparation.app_home,
                context=model_event_context,
                result=result,
            )
    report_failure(result.invocation_state, result.provider_error_reason)
    return result


def composite_delegation_controller_from_prepared(
    prepared: PreparedCapabilityProviderInvocation,
    *,
    model_event_context: ModelInvocationEventContext | None,
) -> CompositeModelDelegationController | None:
    binding_context = prepared.operation_binding_context
    request_envelope = prepared.request_envelope
    if not isinstance(binding_context, ModelInferenceProviderBindingContext):
        return None
    if not binding_context.downstream_required:
        return None
    if (
        binding_context.downstream is None
        or binding_context.execution_profile is None
        or model_event_context is None
        or not isinstance(request_envelope, CapabilityInvocationRequestEnvelope)
    ):
        return None
    primary = binding_context.primary
    downstream = binding_context.downstream
    model_id = selected_model_id(request_envelope.payload)
    if model_id is None or downstream.provider_id == primary.provider_id:
        return None
    runtime_generation = prepared.runtime_loading_result
    if not isinstance(runtime_generation, PluginRuntimeLoadingResult):
        return None
    publication = runtime_generation._publication_metadata
    if (
        publication is None
        or type(publication.history) is not CoreHistoryAdmission
        or publication.home != prepared.preparation.app_home
    ):
        return None

    def invoke_child(payload: Any) -> CapabilityProviderTracedInvocationResult:
        return invoke_model_inference_with_trace(
            native_stats_repository=prepared._native_stats_repository,
            storage_provider=prepared._storage_provider,
            home=prepared.preparation.app_home,
            caller_plugin_id=primary.provider_plugin_id,
            command_origin=request_envelope.command_origin,
            payload=payload,
            provider_id=downstream.provider_id,
            plugin_source_roots=prepared.plugin_source_roots,
            vault=prepared.vault,
            runtime_loading_result=runtime_generation,
        )

    return CompositeModelDelegationController(
        storage_provider=publication.storage_provider,
        history=publication.history,
        parent_invocation_id=request_envelope.invocation_id,
        original_caller_plugin_id=request_envelope.caller_plugin_id,
        delegator_plugin_id=primary.provider_plugin_id,
        primary_provider_id=primary.provider_id,
        primary_provider_plugin_id=primary.provider_plugin_id,
        downstream_provider_id=downstream.provider_id,
        downstream_provider_plugin_id=downstream.provider_plugin_id,
        selected_model_id=model_id,
        execution_profile=binding_context.execution_profile,
        binding_digest=binding_context.binding_digest,
        _invoke_child=invoke_child,
    )


def bound_model_inference_invoker_from_prepared(
    prepared: PreparedCapabilityProviderInvocation,
) -> Callable[[Any], BoundModelInferenceInvocationResult] | None:
    """Compatibility accessor for focused host tests; production retains the controller."""

    controller = composite_delegation_controller_from_prepared(
        prepared,
        model_event_context=model_invocation_context_from_prepared(prepared),
    )
    return None if controller is None else controller.invoke


def model_invocation_record_failed_result(
    prepared: PreparedCapabilityProviderInvocation,
) -> CapabilityProviderInvocationResult:
    preparation = prepared.preparation
    return CapabilityProviderInvocationResult(
        app_home=preparation.app_home,
        command_name=preparation.command_name,
        command_origin=preparation.command_origin,
        command_allowed=preparation.command_allowed,
        command_reason=preparation.command_reason,
        caller_plugin_id=preparation.caller_plugin_id,
        capability_name=preparation.capability_name,
        requested_provider_id=preparation.requested_provider_id,
        invocation_state="unavailable",
        invocation_reason=MODEL_INVOCATION_RECORD_FAILED_REASON,
        preparation=preparation,
        request_envelope=prepared.request_envelope,
        response_envelope=None,
        provider_error_type=None,
        provider_error_reason=None,
        response_error=None,
    )


def prepare_model_inference_provider_invocation(
    *,
    home: Path | None,
    caller_plugin_id: str,
    command_origin: str,
    payload: Any,
    provider_id: str | None = None,
    downstream_provider_id: str | None = None,
    downstream_requirement_declarations: Iterable[
        ModelInferenceDownstreamProviderRequirementDeclaration
    ] = (),
    plugin_source_roots: Iterable[Path] = (),
    vault: SecretVault | None = None,
    runtime_loading_result: PluginRuntimeLoadingResult | None = None,
    storage_provider=None,
    native_stats_repository=None,
    _storage_session=None,
    _transaction_scope=None,
    _admission_read=None,
) -> PreparedCapabilityProviderInvocation:
    prepared = None
    with ExitStack() as handoff:
        try:
            if _admission_read is not None and (
                type(_admission_read) is not ModelAdmissionRead
                or _storage_session is not None
                or _transaction_scope is not None
            ):
                raise PermissionGrantReadError(
                    "Model preparation received conflicting read owners."
                )
            with (
                nullcontext(_admission_read)
                if _admission_read is not None
                else ModelAdmissionRead(
                    storage_session=_storage_session,
                    transaction_scope=_transaction_scope,
                    provider_id=provider_id,
                )
            ) as admission:
                prepared = _prepare_untyped_capability_provider_invocation(
                    _permission_reader=admission.read_grants,
                    native_stats_repository=native_stats_repository,
                    home=home,
                    caller_plugin_id=caller_plugin_id,
                    capability_name=MODEL_INFER_CAPABILITY_NAME,
                    command_origin=command_origin,
                    payload=payload,
                    provider_id=provider_id,
                    plugin_source_roots=plugin_source_roots,
                    vault=vault,
                    runtime_loading_result=runtime_loading_result,
                    storage_provider=storage_provider,
                )

                handoff.enter_context(
                    runtime_result_handoff(
                        prepared.runtime_loading_result,
                        owned=runtime_loading_result is None,
                    )
                )
                return prepare_model_inference_provider_invocation_result(
                    storage_session=admission.session,
                    transaction_scope=admission.scope,
                    admission_read=admission,
                    prepared=prepared,
                    original_payload=payload,
                    downstream_provider_id=downstream_provider_id,
                    downstream_requirement_declarations=downstream_requirement_declarations,
                )
        except PermissionGrantReadError:
            if prepared is None:
                raise
            return prepared_with_model_preparation_state(
                prepared=prepared,
                state="unavailable",
                reason=MODEL_AUTHORITY_SCOPE_UNAVAILABLE_REASON,
                request_envelope=None,
            )


def revalidate_prepared_model_inference_provider(
    prepared: PreparedCapabilityProviderInvocation,
    *,
    _storage_session=None,
    _transaction_scope=None,
) -> PreparedCapabilityProviderInvocation | None:
    request_envelope = prepared.request_envelope
    if not isinstance(request_envelope, CapabilityInvocationRequestEnvelope):
        return prepared_with_model_preparation_state(
            prepared=prepared,
            state="handler_missing",
            reason="selected provider handler was not available at invocation time.",
            request_envelope=None,
        )

    if selected_model_inference_authority(prepared) is None:
        return prepared_with_model_preparation_state(
            prepared=prepared,
            state="admission_denied",
            reason=MODEL_AUTHORITY_SCOPE_UNAVAILABLE_REASON,
            request_envelope=None,
        )

    binding_context = prepared.operation_binding_context
    downstream_provider_id = None
    if (
        isinstance(binding_context, ModelInferenceProviderBindingContext)
        and binding_context.downstream is not None
    ):
        downstream_provider_id = binding_context.downstream.provider_id

    current_prepared = prepare_model_inference_provider_invocation(
        _storage_session=_storage_session,
        _transaction_scope=_transaction_scope,
        native_stats_repository=prepared._native_stats_repository,
        home=prepared.preparation.app_home,
        caller_plugin_id=request_envelope.caller_plugin_id,
        command_origin=request_envelope.command_origin,
        payload=request_envelope.payload,
        provider_id=request_envelope.selected_provider_id,
        downstream_provider_id=downstream_provider_id,
        plugin_source_roots=prepared.plugin_source_roots,
        vault=prepared.vault,
        runtime_loading_result=prepared.runtime_loading_result,
        storage_provider=prepared._storage_provider,
    )
    if current_prepared.preparation.preparation_state == "admission_denied":
        return current_prepared
    if current_prepared.preparation.preparation_state != "ready":
        return prepared_with_model_preparation_state(
            prepared=current_prepared,
            state="not_routed",
            reason=MODEL_REVALIDATION_DRIFT_REASON,
            request_envelope=None,
        )
    current_request = current_prepared.request_envelope
    if not isinstance(current_request, CapabilityInvocationRequestEnvelope):
        return prepared_with_model_preparation_state(
            prepared=current_prepared,
            state="handler_missing",
            reason="selected provider handler was not available at invocation time.",
            request_envelope=None,
        )
    if (
        current_request.selected_provider_id != request_envelope.selected_provider_id
        or current_request.selected_provider_plugin_id
        != request_envelope.selected_provider_plugin_id
        or current_request.selected_capability_name != request_envelope.selected_capability_name
        or current_request.selected_risk_class != request_envelope.selected_risk_class
    ):
        return prepared_with_model_preparation_state(
            prepared=current_prepared,
            state="not_routed",
            reason=MODEL_REVALIDATION_DRIFT_REASON,
            request_envelope=None,
        )
    if not model_inference_operation_binding_context_matches_preflight(
        operation_binding_context=prepared.operation_binding_context,
        preflight=current_prepared.preparation.preflight,
        runtime=runtime_loading_result_for_prepared(current_prepared),
    ):
        return prepared_with_model_preparation_state(
            prepared=current_prepared,
            state="not_routed",
            reason=MODEL_REVALIDATION_DRIFT_REASON,
            request_envelope=None,
        )
    if current_prepared.operation_binding_context != prepared.operation_binding_context:
        return prepared_with_model_preparation_state(
            prepared=current_prepared,
            state="not_routed",
            reason=MODEL_REVALIDATION_DRIFT_REASON,
            request_envelope=None,
        )
    return None


def prepare_model_inference_provider_invocation_result(
    *,
    storage_session,
    transaction_scope,
    admission_read=None,
    prepared: PreparedCapabilityProviderInvocation,
    original_payload: Any,
    downstream_provider_id: str | None = None,
    downstream_requirement_declarations: Iterable[
        ModelInferenceDownstreamProviderRequirementDeclaration
    ] = (),
) -> PreparedCapabilityProviderInvocation:
    if prepared.preparation.preparation_state in {"command_denied", "payload_invalid"}:
        return prepared
    caller_declarations = tuple(downstream_requirement_declarations)
    if caller_declarations:
        return prepared_with_model_preparation_state(
            prepared=prepared,
            state="not_routed",
            reason=CALLER_SUPPLIED_DOWNSTREAM_REQUIREMENT_REASON,
            request_envelope=None,
        )
    if (
        prepared.preparation.preparation_state != "ready"
        and prepared.preparation.preparation_reason != GENERIC_HIGH_RISK_GRANT_REQUIRED_REASON
    ):
        return prepared

    authority = selected_model_inference_authority(prepared)
    if authority is None:
        return prepared_with_model_preparation_state(
            prepared=prepared,
            state="admission_denied",
            reason=MODEL_AUTHORITY_SCOPE_UNAVAILABLE_REASON,
            request_envelope=None,
        )
    if not scoped_model_authority_route_eligible(prepared):
        return prepared
    request_payload = model_request_payload(prepared, original_payload)
    decision = decide_model_inference_authority(
        storage_session=storage_session,
        transaction_scope=transaction_scope,
        admission_read=admission_read,
        app_home=prepared.preparation.app_home,
        caller_plugin_id=prepared.preparation.caller_plugin_id,
        selected_provider_id=prepared.preparation.preflight.selected_provider_id,
        selected_provider_plugin_id=prepared.preparation.preflight.selected_provider_plugin_id,
        selected_risk_class=prepared.preparation.preflight.selected_risk_class,
        request_payload=request_payload,
        authority=authority,
        storage_provider=prepared._storage_provider,
        runtime_loading_result=runtime_loading_result_for_prepared(prepared),
    )
    if not decision.allowed:
        return prepared_with_model_preparation_state(
            prepared=prepared,
            state="admission_denied",
            reason=decision.reason,
            request_envelope=None,
        )
    contextual = _is_contextual_model_request_payload(request_payload)
    if contextual and not _contextual_provider_contract_is_exact(prepared):
        return prepared_with_model_preparation_state(
            prepared=prepared,
            state="not_routed",
            reason=MODEL_CONTEXTUAL_CONTRACT_REQUIRED_REASON,
            request_envelope=None,
        )
    try:
        request = (
            ContextualModelInferenceRequest.from_payload(request_payload)
            if contextual
            else ModelInferenceRequest.from_payload(request_payload)
        )
    except (
        ContextualModelInferenceContractValidationError,
        ModelInferenceContractValidationError,
    ) as exc:
        return prepared_with_model_preparation_state(
            prepared=prepared,
            state="payload_invalid",
            reason=str(exc),
            request_envelope=prepared.request_envelope,
        )

    return prepared_with_model_inference_operation_binding_context(
        storage_session=storage_session,
        transaction_scope=transaction_scope,
        prepared=prepared_with_scoped_model_authority(
            prepared=prepared,
            request=request,
            reason=decision.reason,
        ),
        downstream_provider_id=downstream_provider_id,
    )


def prepared_with_model_inference_operation_binding_context(
    *,
    storage_session,
    transaction_scope,
    prepared: PreparedCapabilityProviderInvocation,
    downstream_provider_id: str | None,
) -> PreparedCapabilityProviderInvocation:
    if prepared.operation_binding_context is not None:
        return prepared
    if prepared.preparation.preparation_state != "ready":
        return prepared
    preflight = prepared.preparation.preflight
    if preflight is None or preflight.selected_provider_id is None:
        return prepared
    runtime = runtime_loading_result_for_prepared(prepared)
    plan = plan_model_inference_provider_bindings(
        active_capabilities=handler_ready_active_capabilities(
            runtime,
            capability_name=MODEL_INFER_CAPABILITY_NAME,
        ),
        primary_provider_id=preflight.selected_provider_id,
        downstream_provider_id=downstream_provider_id,
        downstream_requirements=runtime.model_inference_downstream_requirements,
    )
    if plan.state != "ready":
        return prepared_with_model_preparation_state(
            prepared=prepared,
            state="not_routed",
            reason=plan.reason,
            request_envelope=None,
        )
    binding_context = model_inference_provider_binding_context_from_plan(plan)
    if binding_context is None:
        return prepared_with_model_preparation_state(
            prepared=prepared,
            state="not_routed",
            reason=plan.reason,
            request_envelope=None,
        )
    if binding_context.downstream_required and (
        preflight.selected_provider_handler_accepts_context is not True
    ):
        return prepared_with_model_preparation_state(
            prepared=prepared,
            state="not_routed",
            reason=MODEL_BINDING_CONTEXT_UNDELIVERABLE_REASON,
            request_envelope=None,
        )
    return prepared_with_original_caller_downstream_authority(
        replace(prepared, operation_binding_context=binding_context),
        runtime_authorities=runtime.model_inference_authorities,
        storage_session=storage_session,
        transaction_scope=transaction_scope,
    )


def prepared_with_original_caller_downstream_authority(
    prepared: PreparedCapabilityProviderInvocation,
    *,
    storage_session,
    transaction_scope,
    runtime_authorities: Iterable[ModelInferenceProviderAuthorityDescriptor],
) -> PreparedCapabilityProviderInvocation:
    binding_context = prepared.operation_binding_context
    if not isinstance(binding_context, ModelInferenceProviderBindingContext):
        return prepared
    downstream = binding_context.downstream
    if not binding_context.downstream_required or downstream is None:
        return prepared
    preparation = prepared.preparation
    if preparation.app_home is None:
        return prepared_with_model_preparation_state(
            prepared=prepared,
            state="admission_denied",
            reason=MODEL_AUTHORITY_SCOPE_UNAVAILABLE_REASON,
            request_envelope=None,
        )
    authority = next(
        (
            candidate
            for candidate in runtime_authorities
            if candidate.provider_id == downstream.provider_id
            and candidate.provider_plugin_id == downstream.provider_plugin_id
        ),
        None,
    )
    if authority is None:
        return prepared_with_model_preparation_state(
            prepared=prepared,
            state="admission_denied",
            reason=MODEL_AUTHORITY_SCOPE_UNAVAILABLE_REASON,
            request_envelope=None,
        )
    decision = decide_model_inference_authority(
        storage_session=storage_session,
        transaction_scope=transaction_scope,
        app_home=preparation.app_home,
        caller_plugin_id=preparation.caller_plugin_id,
        selected_provider_id=downstream.provider_id,
        selected_provider_plugin_id=downstream.provider_plugin_id,
        selected_risk_class=downstream.risk_class,
        request_payload=model_request_payload(prepared, {}),
        authority=authority,
        storage_provider=prepared._storage_provider,
        runtime_loading_result=runtime_loading_result_for_prepared(prepared),
    )
    if decision.allowed:
        return prepared
    return prepared_with_model_preparation_state(
        prepared=prepared,
        state="admission_denied",
        reason=decision.reason,
        request_envelope=None,
    )


def model_inference_operation_binding_context_matches_preflight(
    *,
    operation_binding_context: Any | None,
    preflight: Any | None,
    runtime: PluginRuntimeLoadingResult,
) -> bool:
    if operation_binding_context is None:
        return True
    if not isinstance(operation_binding_context, ModelInferenceProviderBindingContext):
        return False
    if preflight is None:
        return False
    primary = operation_binding_context.primary
    if (
        primary.provider_id != preflight.selected_provider_id
        or primary.provider_plugin_id != preflight.selected_provider_plugin_id
        or primary.capability_name != preflight.selected_capability_name
        or primary.risk_class != preflight.selected_risk_class
    ):
        return False
    if (
        not operation_binding_context.downstream_required
        and operation_binding_context.downstream is not None
    ):
        return False
    if (
        operation_binding_context.downstream is not None
        and operation_binding_context.downstream.provider_id == primary.provider_id
    ):
        return False
    if operation_binding_context.downstream_required:
        if preflight.selected_provider_handler_accepts_context is not True:
            return False
        if operation_binding_context.downstream is None:
            return False
    providers_by_id = {
        provider.provider_id: provider
        for provider in handler_ready_active_capabilities(
            runtime,
            capability_name=MODEL_INFER_CAPABILITY_NAME,
        ).descriptors()
    }
    for binding in operation_binding_context.bindings:
        provider = providers_by_id.get(binding.provider_id)
        if provider is None:
            return False
        if (
            provider.provider_plugin_id != binding.provider_plugin_id
            or provider.capability_name != binding.capability_name
            or provider.risk_class.value != binding.risk_class
        ):
            return False
    return True


def model_request_payload(
    prepared: PreparedCapabilityProviderInvocation,
    original_payload: Any,
) -> Any:
    if prepared.request_envelope is not None:
        return prepared.request_envelope.payload
    return original_payload


def selected_model_inference_authority(
    prepared: PreparedCapabilityProviderInvocation,
) -> ModelInferenceProviderAuthorityDescriptor | None:
    preparation = prepared.preparation
    preflight = preparation.preflight
    if (
        preflight is None
        or preparation.app_home is None
        or preflight.selected_provider_id is None
        or preflight.selected_provider_plugin_id is None
    ):
        return None

    runtime = runtime_loading_result_for_prepared(prepared)
    for authority in runtime.model_inference_authorities:
        if (
            authority.provider_id == preflight.selected_provider_id
            and authority.provider_plugin_id == preflight.selected_provider_plugin_id
        ):
            return authority
    return None


def runtime_loading_result_for_prepared(
    prepared: PreparedCapabilityProviderInvocation,
) -> PluginRuntimeLoadingResult:
    if isinstance(prepared.runtime_loading_result, PluginRuntimeLoadingResult):
        return prepared.runtime_loading_result
    return load_plugin_runtime_providers(
        home=prepared.preparation.app_home,
        plugin_source_roots=prepared.plugin_source_roots,
        storage_provider=prepared._storage_provider,
    )


def scoped_model_authority_route_eligible(
    prepared: PreparedCapabilityProviderInvocation,
) -> bool:
    preparation = prepared.preparation
    preflight = preparation.preflight
    if preflight is None or preparation.app_home is None:
        return False
    return (
        preflight.route_state == "selected"
        and preflight.caller_active
        and preflight.caller_declares_capability
        and preflight.selected_provider_handler_registered is True
        and preflight.selected_provider_id is not None
        and preflight.selected_provider_plugin_id is not None
        and preflight.selected_capability_name == MODEL_INFER_CAPABILITY_NAME
        and preflight.selected_risk_class is not None
    )


def prepared_with_scoped_model_authority(
    *,
    prepared: PreparedCapabilityProviderInvocation,
    request: ModelInferenceRequest | ContextualModelInferenceRequest,
    reason: str,
) -> PreparedCapabilityProviderInvocation:
    request_envelope = prepared.request_envelope
    if request_envelope is None:
        request_envelope = request_envelope_from_preflight(
            preflight=prepared.preparation.preflight,
            payload=request.payload,
        )

    preparation = replace(
        prepared.preparation,
        preparation_state="ready",
        preparation_reason=reason,
        request_envelope=request_envelope,
    )
    return replace(
        prepared,
        preparation=preparation,
        request_envelope=request_envelope,
    )


def _is_contextual_model_request_payload(payload: Any) -> bool:
    if not isinstance(payload, Mapping):
        return False
    blocks = payload.get("input")
    if not isinstance(blocks, Sequence) or isinstance(blocks, str | bytes | bytearray):
        return False
    return any(isinstance(block, Mapping) and block.get("type") == "artifact" for block in blocks)


def _contextual_provider_contract_is_exact(
    prepared: PreparedCapabilityProviderInvocation,
) -> bool:
    preflight = prepared.preparation.preflight
    if (
        preflight is None
        or preflight.selected_provider_id is None
        or preflight.selected_provider_plugin_id is None
    ):
        return False
    runtime = runtime_loading_result_for_prepared(prepared)
    matches = tuple(
        sidecar
        for sidecar in runtime.provider_contract_sidecars
        if sidecar.provider_id == preflight.selected_provider_id
        and sidecar.provider_plugin_id == preflight.selected_provider_plugin_id
        and sidecar.capability_name == MODEL_INFER_CAPABILITY_NAME
        and sidecar.steward_plugin_id == MODEL_INFER_CONTRACT_STEWARD_PLUGIN_ID
        and sidecar.contract_id == MODEL_INFER_CONTEXTUAL_CONTRACT_ID
        and sidecar.contract_digest == MODEL_INFER_CONTEXTUAL_CONTRACT_DIGEST
    )
    return len(matches) == 1


def prepared_with_model_preparation_state(
    *,
    prepared: PreparedCapabilityProviderInvocation,
    state: str,
    reason: str,
    request_envelope: Any | None,
) -> PreparedCapabilityProviderInvocation:
    preparation = replace(
        prepared.preparation,
        preparation_state=state,
        preparation_reason=reason,
        request_envelope=request_envelope,
    )
    return replace(prepared, preparation=preparation, request_envelope=request_envelope)


def _model_response_invalid_result(
    *,
    result: CapabilityProviderInvocationResult,
    reason: str,
) -> CapabilityProviderInvocationResult:
    return replace(
        result,
        invocation_state="response_invalid",
        invocation_reason=reason,
        response_envelope=None,
        provider_error_type=None,
        provider_error_reason=None,
        response_error=reason,
    )
