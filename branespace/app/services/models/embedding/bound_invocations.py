from __future__ import annotations

import logging
from collections.abc import Callable
from contextlib import ExitStack, suppress
from pathlib import Path
from uuid import uuid4

from branespace.app.services.extensions.runtime import (
    MountedPluginRuntime,
    PluginRuntimeLoadingResult,
    PluginRuntimeLoadState,
    load_plugin_runtime_providers,
    runtime_admission_unavailable_reason,
)
from branespace.app.services.extensions.runtime.loading.lifetime import runtime_result_scope
from branespace.app.services.extensions.runtime.mounted.mounted_currentness import (
    _capture_published_runtime_participant,
    _require_mounted_runtime_current,
)
from branespace.app.services.governance.capabilities.invocation_envelopes.dtos import (
    CapabilityInvocationEnvelopePreparationResult,
)
from branespace.app.services.governance.capabilities.invocations.dtos import (
    CapabilityProviderInvocationResult,
    PreparedCapabilityProviderInvocation,
)
from branespace.app.services.governance.capabilities.invocations.queries import (
    _invoke_typed_model_embedding_provider,
)
from branespace.bootstrap.home.paths import resolve_home
from branespace.kernel.domain.capabilities.capability_invocations import (
    CapabilityInvocationRequestEnvelope,
)
from branespace.kernel.domain.capabilities.provider_failures import (
    CapabilityProviderFailureCode,
    provider_failure_code_or_default,
)
from branespace.kernel.domain.models.model_embedding import (
    MODEL_EMBED_CAPABILITY_NAME,
    MODEL_EMBED_INVOKE_COMMAND_NAME,
    MODEL_EMBED_REQUIRED_RISK_CLASS,
    ModelEmbeddingRequest,
    ModelEmbeddingResponse,
)
from branespace.kernel.domain.models.model_embedding_authority import (
    ModelEmbeddingAuthorityValidationError,
)
from branespace.kernel.domain.models.model_embedding_invocations import (
    MODEL_EMBEDDING_AUTHORITY_DENIED_REASON,
    MODEL_EMBEDDING_PROVIDER_OUTCOME_UNKNOWN_REASON,
    MODEL_EMBEDDING_REVALIDATION_UNAVAILABLE_REASON,
)
from branespace.kernel.ports.substrate.secrets import SecretVault
from branespace.kernel.ports.substrate.transactions import (
    TransactionCommittedCleanupError,
    TransactionOutcomeUnknownError,
)

from . import invocation_events as embedding_invocation_events
from .bindings import (
    ModelEmbeddingBindingError,
    ModelEmbeddingOperationBindingContext,
    _resolve_compatible_model_embedding_operation_binding,
    _resolve_compatible_profile_scoped_model_embedding_operation_binding,
    _resolve_profile_scoped_model_embedding_operation_binding,
    resolve_model_embedding_operation_binding,
)
from .invocation_events import ModelEmbeddingInvocationEventContext

__all__: tuple[str, ...] = ()

from .bound_operation import _EmbeddingOperationInputs
from .bound_storage import (
    _EmbeddingParentRead,
    _exact_grant_state,
    embedding_storage_binding,
    record_bound_embedding_trace,
    revalidate_owned_embedding_inputs,
)
from .bound_types import (
    _BOUND_EMBEDDING_AUTHORITY_DENIED_REASON as _BOUND_EMBEDDING_AUTHORITY_DENIED_REASON,
)
from .bound_types import (
    _BOUND_EMBEDDING_OUTCOME_UNKNOWN_REASON as _BOUND_EMBEDDING_OUTCOME_UNKNOWN_REASON,
)
from .bound_types import (
    _BOUND_EMBEDDING_PROVIDER_FAILED_REASON as _BOUND_EMBEDDING_PROVIDER_FAILED_REASON,
)
from .bound_types import (
    _BOUND_EMBEDDING_REQUEST_INVALID_REASON as _BOUND_EMBEDDING_REQUEST_INVALID_REASON,
)
from .bound_types import (
    _BOUND_EMBEDDING_RESPONSE_INVALID_REASON as _BOUND_EMBEDDING_RESPONSE_INVALID_REASON,
)
from .bound_types import (
    _BOUND_EMBEDDING_SUCCEEDED_REASON as _BOUND_EMBEDDING_SUCCEEDED_REASON,
)
from .bound_types import (
    _BOUND_EMBEDDING_UNAVAILABLE_REASON,
    _BOUND_RESULT_REASONS,
    _BoundModelEmbeddingInvocationResult,
    _CurrentEmbeddingChild,
    _CurrentEmbeddingChildState,
    _generic_trace_metadata,
    _PresealedModelEmbeddingChild,
    _scope_from_binding,
    _terminal_metadata,
    _validate_child,
)
from .contract_dispatch import request_for_child as _host_authored_request
from .contract_dispatch import response_for_binding
from .currentness import (
    _prepare_published_embedding_inputs,
    _require_embedding_handler_admission,
)
from .multimodal_binding import (
    MultimodalEmbeddingTargetBinding,
    _resolve_compatible_projection_embedding_binding,
    resolve_projection_embedding_binding,
)


def _invoke_presealed_model_embedding(
    *,
    app_home: Path,
    plugin_source_roots: tuple[Path, ...],
    child: _PresealedModelEmbeddingChild,
    text_inputs: tuple[str, ...] = (),
    material_inputs: tuple | None = None,
    command_origin: str,
    vault: SecretVault | None,
    pre_provider_revalidation: Callable[[], str | None],
    before_provider_dispatch: Callable[[], str | None] | None = None,
    _mounted_runtime: MountedPluginRuntime | None = None,
    _operation_inputs: _EmbeddingOperationInputs | None = None,
) -> _BoundModelEmbeddingInvocationResult:
    result = None
    with ExitStack() as owners:

        def own(runtime):
            owners.enter_context(
                runtime_result_scope(
                    runtime,
                    owned=True,
                    preserve_result=lambda: (
                        type(result) is _BoundModelEmbeddingInvocationResult
                        and result.no_entry is None
                    ),
                )
            )

        result = _invoke_current_model_embedding(
            app_home=app_home,
            plugin_source_roots=plugin_source_roots,
            child=child,
            text_inputs=text_inputs,
            material_inputs=material_inputs,
            command_origin=command_origin,
            vault=vault,
            pre_provider_revalidation=pre_provider_revalidation,
            before_provider_dispatch=before_provider_dispatch,
            _mounted_runtime=_mounted_runtime,
            _own_runtime=own,
            _operation_inputs=_operation_inputs,
        )
        return result


def _invoke_current_model_embedding(
    *,
    app_home: Path,
    plugin_source_roots: tuple[Path, ...],
    child: _PresealedModelEmbeddingChild,
    text_inputs: tuple[str, ...] = (),
    material_inputs: tuple | None = None,
    command_origin: str,
    vault: SecretVault | None,
    pre_provider_revalidation: Callable[[], str | None],
    before_provider_dispatch: Callable[[], str | None] | None = None,
    _mounted_runtime: MountedPluginRuntime | None = None,
    _operation_inputs: _EmbeddingOperationInputs | None = None,
    _own_runtime,
) -> _BoundModelEmbeddingInvocationResult:
    """Invoke one exact child without accepting route, model, or purpose overrides.

    The host checkpoint is never supplied by a provider plugin. An owned parent
    read joins parent facts and the exact child grant in one current snapshot;
    arbitrary host callbacks retain separate before/after validation. Every read
    closes before dispatch. Origin preserves admitted-parent provenance; public
    command admission belongs to the owning entry point.
    """

    try:
        if not isinstance(app_home, Path):
            raise ValueError
        resolved_home = resolve_home(app_home)
        source_roots = _require_source_roots(plugin_source_roots)
        if (
            type(child) is not _PresealedModelEmbeddingChild
            or type(command_origin) is not str
            or not command_origin
            or command_origin != command_origin.strip()
            or not callable(pre_provider_revalidation)
            or (before_provider_dispatch is not None and not callable(before_provider_dispatch))
        ):
            raise ValueError
        _validate_child(child)
    except Exception:
        _report_preflight_failure("invocation_validation")
        return _bound_result("unavailable")

    if _operation_inputs is not None:
        from .bound_operation import invoke_owned_embedding

        return invoke_owned_embedding(
            inputs=_operation_inputs,
            home=resolved_home,
            roots=source_roots,
            child=child,
            text_inputs=text_inputs,
            material_inputs=material_inputs,
            command_origin=command_origin,
            vault=vault,
            before_provider_dispatch=before_provider_dispatch,
            mounted_runtime=_mounted_runtime,
        )

    current = _inspect_current_embedding_child(
        app_home=resolved_home,
        plugin_source_roots=source_roots,
        child=child,
        _mounted_runtime=_mounted_runtime,
        _preparation_parent=pre_provider_revalidation,
        _own_runtime=_own_runtime,
    )
    if current.state is not _CurrentEmbeddingChildState.READY:
        return _bound_result(
            "authority_denied"
            if current.state is _CurrentEmbeddingChildState.DENIED
            else "unavailable"
        )

    from .bound_operation import invoke_owned_embedding, parent_operation_inputs

    inputs = parent_operation_inputs(
        home=resolved_home,
        roots=source_roots,
        child=child,
        current=current,
        parent=pre_provider_revalidation,
        mounted=_mounted_runtime,
    )
    if inputs is not None:
        return invoke_owned_embedding(
            inputs=inputs,
            home=resolved_home,
            roots=source_roots,
            child=child,
            text_inputs=text_inputs,
            material_inputs=material_inputs,
            command_origin=command_origin,
            vault=vault,
            before_provider_dispatch=before_provider_dispatch,
            mounted_runtime=_mounted_runtime,
        )
    if type(pre_provider_revalidation) is _EmbeddingParentRead and (
        pre_provider_revalidation.bracket_before_dispatch is True
    ):
        before_provider_dispatch = pre_provider_revalidation.bracket_dispatch(
            before_provider_dispatch
        )

    try:
        request = _host_authored_request(
            child=child,
            text_inputs=text_inputs,
            material_inputs=material_inputs,
        )
    except Exception:
        _report_preflight_failure("request_validation")
        return _bound_result("request_invalid")

    try:
        prepared = _prepared_child_invocation(
            app_home=resolved_home,
            plugin_source_roots=source_roots,
            runtime=current.runtime,
            child=child,
            request=request,
            command_origin=command_origin,
            vault=vault,
        )
    except Exception:
        _report_preflight_failure("invocation_preparation")
        return _bound_result("unavailable")
    try:
        event_context = _event_context(
            request_envelope=prepared.request_envelope,
            child=child,
        )
    except Exception:
        _report_preflight_failure("event_context")
        return _bound_result_with_trace(
            prepared=prepared,
            state="unavailable",
        )
    try:
        embedding_invocation_events.record_model_embedding_started_event(
            app_home=resolved_home,
            context=event_context,
            runtime_snapshot=prepared.runtime_loading_result,
        )
    except TransactionOutcomeUnknownError, TransactionCommittedCleanupError:
        _report_preflight_failure("start_event_outcome_unknown")
        return _bound_result_with_trace(
            prepared=prepared,
            state="outcome_unknown",
            trace_state="unavailable",
        )
    except Exception as error:
        _report_preflight_failure("start_event_unavailable", error=error)
        return _bound_result_with_trace(
            prepared=prepared,
            state="unavailable",
        )

    parent_read = (
        pre_provider_revalidation
        if type(pre_provider_revalidation) is _EmbeddingParentRead
        else None
    )
    current = _inspect_current_embedding_child(
        app_home=resolved_home,
        plugin_source_roots=source_roots,
        child=child,
        _previous=current,
        _mounted_runtime=_mounted_runtime,
        _parent_read=parent_read,
        _own_runtime=_own_runtime,
    )
    if current.state is not _CurrentEmbeddingChildState.READY:
        return _terminal_revalidation_failure(
            app_home=resolved_home,
            prepared=prepared,
            event_context=event_context,
            authority_denied=current.state is _CurrentEmbeddingChildState.DENIED,
        )

    if parent_read is None:
        try:
            outer_state = pre_provider_revalidation()
        except Exception:
            outer_state = "unavailable"
        if outer_state is not None:
            authority_denied = type(outer_state) is str and outer_state == "authority_denied"
            return _terminal_revalidation_failure(
                app_home=resolved_home,
                prepared=prepared,
                event_context=event_context,
                authority_denied=authority_denied,
            )

        current = _inspect_current_embedding_child(
            app_home=resolved_home,
            plugin_source_roots=source_roots,
            child=child,
            _previous=current,
            _mounted_runtime=_mounted_runtime,
            _own_runtime=_own_runtime,
        )
        if current.state is not _CurrentEmbeddingChildState.READY:
            return _terminal_revalidation_failure(
                app_home=resolved_home,
                prepared=prepared,
                event_context=event_context,
                authority_denied=current.state is _CurrentEmbeddingChildState.DENIED,
            )

    report_failure = embedding_invocation_events.capture_operational_failure(
        prepared, request.purpose
    )
    dispatch_child_check = None
    if before_provider_dispatch is not None:

        def child_current():
            observed_child = _inspect_current_embedding_child(
                app_home=resolved_home,
                plugin_source_roots=source_roots,
                child=child,
                _previous=current,
                _mounted_runtime=_mounted_runtime,
                _own_runtime=_own_runtime,
            )
            if current._binding_seal is None and _mounted_runtime is not None:
                with _mounted_runtime.open_operation_scope() as scope:
                    if not scope._run_while_active(
                        lambda: (
                            _mounted_runtime.loading_result_for_host(
                                app_home=resolved_home,
                                source_roots=source_roots,
                            )
                            is current.runtime
                        )
                    ):
                        return "unavailable"
            return {
                _CurrentEmbeddingChildState.READY: None,
                _CurrentEmbeddingChildState.DENIED: "authority_denied",
            }.get(observed_child.state, "unavailable")

        if current._binding_seal is None:
            dispatch_child_check = child_current
        else:
            checkpoint = before_provider_dispatch

            def dispatch_current():
                state = checkpoint()
                return state if state is not None else child_current()

            before_provider_dispatch = dispatch_current
    try:
        provider_result = _invoke_typed_model_embedding_provider(
            _replace_runtime(prepared, runtime=current.runtime),
            expected_command_origin=command_origin,
            operation_authority_guard=lambda: _bound_operation_is_current(
                app_home=resolved_home,
                plugin_source_roots=source_roots,
                child=child,
                outer_revalidation=pre_provider_revalidation,
                _previous=current,
                _mounted_runtime=_mounted_runtime,
                _own_runtime=_own_runtime,
            ),
            before_provider_dispatch=before_provider_dispatch,
            _after_dispatch_child_check=dispatch_child_check,
        )
    except Exception:
        result_state, response, generic_trace_state = (
            "outcome_unknown",
            None,
            "outcome_unknown",
        )
        provider_failure_code = CapabilityProviderFailureCode.PROVIDER_FAILED.value
    else:
        result_state, response, generic_trace_state = _validated_provider_response(
            result=provider_result,
            request=request,
            child=child,
        )
        provider_failure_code = (
            provider_failure_code_or_default(provider_result.provider_error_reason)
            if result_state in {"provider_failed", "provider_outcome_unknown"}
            else None
        )
    terminal = _terminal_metadata(result_state)
    try:
        embedding_invocation_events.record_model_embedding_terminal_event(
            app_home=resolved_home,
            context=event_context,
            runtime_snapshot=prepared.runtime_loading_result,
            **terminal,
        )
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
            state="unavailable",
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


def _bound_operation_is_current(
    *,
    app_home: Path,
    plugin_source_roots: tuple[Path, ...],
    child: _PresealedModelEmbeddingChild,
    outer_revalidation: Callable[[], str | None],
    _previous: _CurrentEmbeddingChild | None = None,
    _mounted_runtime: MountedPluginRuntime | None = None,
    _own_runtime,
) -> bool:
    parent_read = outer_revalidation if type(outer_revalidation) is _EmbeddingParentRead else None
    if parent_read is None and not _outer_operation_is_current(outer_revalidation):
        return False
    current = _inspect_current_embedding_child(
        app_home=app_home,
        plugin_source_roots=plugin_source_roots,
        child=child,
        _previous=_previous,
        _mounted_runtime=_mounted_runtime,
        _parent_read=parent_read,
        _own_runtime=_own_runtime,
    )
    if parent_read is not None:
        return current.state is _CurrentEmbeddingChildState.READY
    return (
        current.state is _CurrentEmbeddingChildState.READY
        and _exact_grant_state(app_home=app_home, child=child, runtime_snapshot=current.runtime)
        is _CurrentEmbeddingChildState.READY
        and _outer_operation_is_current(outer_revalidation)
    )


def _outer_operation_is_current(callback: Callable[[], str | None]) -> bool:
    try:
        return callback() is None
    except BaseException:
        return False


def _inspect_current_embedding_child(
    *,
    app_home: Path,
    plugin_source_roots: tuple[Path, ...],
    child: _PresealedModelEmbeddingChild,
    _previous: _CurrentEmbeddingChild | None = None,
    _mounted_runtime: MountedPluginRuntime | None = None,
    _parent_read: _EmbeddingParentRead | None = None,
    _preparation_parent: _EmbeddingParentRead | None = None,
    _own_runtime,
) -> _CurrentEmbeddingChild:
    stage = "child_validation"
    try:
        _validate_child(child)
        if _previous is not None and _previous._child is not child:
            raise ValueError
        if _previous is not None and _previous._binding_seal is not None:
            return revalidate_owned_embedding_inputs(
                home=app_home,
                roots=plugin_source_roots,
                child=child,
                previous=_previous,
                parent=_parent_read,
                mounted=_mounted_runtime,
            )
        binding_seal = None
        publication = None if _previous is None else _previous._publication
        observed_grant = None
        stage = "runtime_currentness"
        metadata = _prepare_published_embedding_inputs(
            home=app_home,
            roots=plugin_source_roots,
            child=child,
            mounted=_mounted_runtime,
            parent=_preparation_parent,
        )
        if metadata is not None:
            runtime, current_binding, binding_seal, observed_grant = metadata
            publication = binding_seal._route._publication
        elif _mounted_runtime is not None:
            runtime = _require_mounted_runtime_current(
                home=app_home,
                plugin_source_roots=plugin_source_roots,
                mounted_runtime=_mounted_runtime,
                selected_plugin_ids=(
                    child.binding.caller_plugin_id,
                    child.binding.provider_plugin_id,
                ),
            )
            if _previous is not None and _previous.runtime is not runtime:
                raise ValueError
        elif publication is None:
            runtime = load_plugin_runtime_providers(
                home=app_home, plugin_source_roots=plugin_source_roots
            )
            _own_runtime(runtime)
        else:
            runtime = _previous.runtime
            publication._require_current(
                runtime_snapshot=runtime, home=app_home, plugin_source_roots=plugin_source_roots
            )
        if (
            type(runtime) is not PluginRuntimeLoadingResult
            or runtime_admission_unavailable_reason(
                runtime,
                caller_plugin_id=child.binding.caller_plugin_id,
            )
            is not None
        ):
            _report_preflight_failure("runtime_admission")
            return _CurrentEmbeddingChild(_CurrentEmbeddingChildState.UNAVAILABLE)
        stage = "binding_resolution"
        storage_provider, _history = embedding_storage_binding(app_home, runtime)
        binding_inputs = dict(
            home=app_home,
            plugin_source_roots=plugin_source_roots,
            runtime_snapshot=runtime,
            caller_plugin_id=child.binding.caller_plugin_id,
            provider_id=child.binding.provider_id,
            model_id=child.binding.model_id,
        )
        if metadata is not None:
            current_binding = metadata[1]
        elif type(child.binding) is MultimodalEmbeddingTargetBinding:
            current_binding = resolve_projection_embedding_binding(
                **binding_inputs, storage_provider=storage_provider
            )
        elif _mounted_runtime is not None or publication is not None:
            current_binding, binding_seal = (
                _resolve_profile_scoped_model_embedding_operation_binding(
                    **binding_inputs,
                    mounted_runtime=_mounted_runtime,
                    host_revalidate=lambda: None,
                )
            )
        else:
            current_binding = resolve_model_embedding_operation_binding(
                **binding_inputs, storage_provider=storage_provider
            )
        history_reader = None
        if (
            current_binding.vector_space.digest != child.binding.vector_space_digest
            and _mounted_runtime is not None
        ):
            if publication is None:
                publication = _capture_published_runtime_participant(
                    home=app_home,
                    plugin_source_roots=plugin_source_roots,
                    runtime_snapshot=runtime,
                    selected_plugin_ids=(
                        child.binding.caller_plugin_id,
                        child.binding.provider_plugin_id,
                    ),
                    mounted_runtime=_mounted_runtime,
                )
            history_reader = publication._read_runtime_history
        if type(child.binding) is MultimodalEmbeddingTargetBinding:
            if current_binding.vector_space.digest != child.binding.vector_space_digest:
                current_binding = _resolve_compatible_projection_embedding_binding(
                    home=app_home,
                    runtime_snapshot=runtime,
                    resolution=current_binding,
                    expected_vector_space_digest=child.binding.vector_space_digest,
                    _history_reader=history_reader,
                )
            current_binding = current_binding.binding
        if (
            type(child.binding) is ModelEmbeddingOperationBindingContext
            and current_binding.vector_space_digest != child.binding.vector_space_digest
        ):
            if binding_seal is None:
                current_binding = _resolve_compatible_model_embedding_operation_binding(
                    home=app_home,
                    runtime_snapshot=runtime,
                    binding=current_binding,
                    expected_vector_space_digest=child.binding.vector_space_digest,
                    _history_reader=history_reader,
                )
            else:
                current_binding, binding_seal = (
                    _resolve_compatible_profile_scoped_model_embedding_operation_binding(
                        plugin_source_roots=plugin_source_roots,
                        runtime_snapshot=runtime,
                        binding=current_binding,
                        seal=binding_seal,
                        expected_vector_space_digest=child.binding.vector_space_digest,
                    )
                )
        current_scope = _scope_from_binding(current_binding)
        stage = "handler_admission"
        _require_embedding_handler_admission(runtime, plugin_source_roots, child)
    except (
        AttributeError,
        ModelEmbeddingAuthorityValidationError,
        ModelEmbeddingBindingError,
        OSError,
        RuntimeError,
        TypeError,
        ValueError,
    ):
        _report_preflight_failure(stage)
        return _CurrentEmbeddingChild(_CurrentEmbeddingChildState.UNAVAILABLE)
    if current_binding != child.binding or current_scope != child.authority_scope:
        _report_preflight_failure("binding_changed")
        return _CurrentEmbeddingChild(_CurrentEmbeddingChildState.DENIED)
    grant_state = observed_grant
    if grant_state is None:
        grant_state = (
            _exact_grant_state(app_home=app_home, child=child, runtime_snapshot=runtime)
            if _parent_read is None
            else _parent_read.read_child(app_home=app_home, child=child, runtime_snapshot=runtime)
        )
    if grant_state is not _CurrentEmbeddingChildState.READY:
        _report_preflight_failure("embedding_authority")
        return _CurrentEmbeddingChild(grant_state)
    if publication is None:
        selected = (child.binding.caller_plugin_id, child.binding.provider_plugin_id)
        loaded = {
            item.plugin_id
            for item in runtime.plugin_results
            if item.state is PluginRuntimeLoadState.LOADED
        }
        if set(selected).issubset(loaded):
            try:
                publication = _capture_published_runtime_participant(
                    home=app_home,
                    plugin_source_roots=plugin_source_roots,
                    runtime_snapshot=runtime,
                    selected_plugin_ids=selected,
                    mounted_runtime=_mounted_runtime,
                )
            except OSError, RuntimeError, TypeError, ValueError:
                _report_preflight_failure("runtime_publication")
                return _CurrentEmbeddingChild(_CurrentEmbeddingChildState.UNAVAILABLE)
    return _CurrentEmbeddingChild(
        _CurrentEmbeddingChildState.READY,
        runtime=runtime,
        _publication=publication,
        _child=child,
        _binding_seal=binding_seal
        if binding_seal is not None and binding_seal.binding == current_binding
        else None,
    )


def _report_preflight_failure(stage: str, *, error: Exception | None = None) -> None:
    # Log only host-authored stages and Core module/line locations. Never log
    # exception prose, model inputs, bindings, settings, paths or credentials.
    with suppress(Exception):
        logger = logging.getLogger(__name__)
        if error is None:
            logger.warning("bound_embedding_preflight_unavailable stage=%s", stage)
            return
        prefix = str(Path(__file__).resolve().parents[4]) + "/"
        sites = []
        seen = set()
        for _ in range(8):
            if error is None or id(error) in seen:
                break
            seen.add(id(error))
            trace = error.__traceback__
            while trace is not None:
                filename = trace.tb_frame.f_code.co_filename
                if filename.startswith(prefix):
                    module = filename[len(prefix) :].removesuffix(".py").replace("/", ".")
                    sites.append(f"{module}:{trace.tb_lineno}")
                trace = trace.tb_next
            error = error.__cause__ or error.__context__
        logger.warning(
            "bound_embedding_preflight_unavailable stage=%s host_sites=%s",
            stage,
            ",".join(sites[-16:]) or "unavailable",
        )


def _prepared_child_invocation(
    *,
    app_home: Path,
    plugin_source_roots: tuple[Path, ...],
    runtime: PluginRuntimeLoadingResult | None,
    child: _PresealedModelEmbeddingChild,
    request: ModelEmbeddingRequest,
    command_origin: str,
    vault: SecretVault | None,
) -> PreparedCapabilityProviderInvocation:
    request_envelope = CapabilityInvocationRequestEnvelope(
        invocation_id=str(uuid4()),
        command_name=MODEL_EMBED_INVOKE_COMMAND_NAME,
        command_origin=command_origin,
        caller_plugin_id=child.binding.caller_plugin_id,
        capability_name=MODEL_EMBED_CAPABILITY_NAME,
        requested_provider_id=child.binding.provider_id,
        selected_provider_id=child.binding.provider_id,
        selected_provider_plugin_id=child.binding.provider_plugin_id,
        selected_capability_name=MODEL_EMBED_CAPABILITY_NAME,
        selected_risk_class=MODEL_EMBED_REQUIRED_RISK_CLASS.value,
        payload=request.payload,
    )
    preparation = CapabilityInvocationEnvelopePreparationResult(
        app_home=app_home,
        command_name=MODEL_EMBED_INVOKE_COMMAND_NAME,
        command_origin=command_origin,
        command_allowed=True,
        command_reason="bound child model embedding parent authority retained",
        caller_plugin_id=child.binding.caller_plugin_id,
        capability_name=MODEL_EMBED_CAPABILITY_NAME,
        requested_provider_id=child.binding.provider_id,
        preparation_state="ready",
        preparation_reason="exact bound model embedding authority matched",
        payload_error=None,
        preflight=None,
        request_envelope=request_envelope,
    )
    return PreparedCapabilityProviderInvocation(
        preparation=preparation,
        request_envelope=request_envelope,
        response_envelope=None,
        plugin_source_roots=plugin_source_roots,
        vault=vault,
        operation_binding_context=child.binding,
        runtime_loading_result=runtime,
        _storage_provider=embedding_storage_binding(app_home, runtime)[0],
        _native_stats_repository=runtime._publication_metadata.native_stats_repository,
    )


def _replace_runtime(
    prepared: PreparedCapabilityProviderInvocation,
    *,
    runtime: PluginRuntimeLoadingResult | None,
) -> PreparedCapabilityProviderInvocation:
    return PreparedCapabilityProviderInvocation(
        preparation=prepared.preparation,
        request_envelope=prepared.request_envelope,
        response_envelope=None,
        plugin_source_roots=prepared.plugin_source_roots,
        vault=prepared.vault,
        operation_binding_context=prepared.operation_binding_context,
        runtime_loading_result=runtime,
        _storage_provider=prepared._storage_provider,
        _native_stats_repository=prepared._native_stats_repository,
    )


def _event_context(
    *,
    request_envelope: CapabilityInvocationRequestEnvelope | None,
    child: _PresealedModelEmbeddingChild,
) -> ModelEmbeddingInvocationEventContext:
    if type(request_envelope) is not CapabilityInvocationRequestEnvelope:
        raise ValueError(_BOUND_EMBEDDING_UNAVAILABLE_REASON)
    binding = child.binding
    scope = child.authority_scope
    return ModelEmbeddingInvocationEventContext(
        invocation_id=request_envelope.invocation_id,
        command_name=request_envelope.command_name,
        command_origin=request_envelope.command_origin,
        caller_plugin_id=request_envelope.caller_plugin_id,
        capability_name=MODEL_EMBED_CAPABILITY_NAME,
        selected_provider_id=binding.provider_id,
        selected_provider_plugin_id=binding.provider_plugin_id,
        selected_model_id=binding.model_id,
        provider_class=binding.provider_class,
        data_egress_class=binding.data_egress_class,
        connection_type_id=binding.connection_type_id,
        contract_steward_plugin_id=binding.contract_steward_plugin_id,
        contract_id=binding.contract_id,
        contract_digest=binding.contract_digest,
        activated_manifest_digest=binding.provider_activated_manifest_digest,
        runtime_artifact_revision=binding.provider_runtime_artifact_revision,
        binding_schema_id=binding.schema_id,
        binding_digest=binding.digest,
        vector_space_schema_id=binding.vector_space.payload["schema_id"],
        vector_space_digest=binding.vector_space_digest,
        authority_scope_schema_id=scope.schema_id,
        authority_scope_digest=scope.digest,
    )


def _validated_provider_response(
    *,
    result: CapabilityProviderInvocationResult,
    request: ModelEmbeddingRequest,
    child: _PresealedModelEmbeddingChild,
) -> tuple[str, ModelEmbeddingResponse | None, str]:
    if type(result) is not CapabilityProviderInvocationResult:
        return "unavailable", None, "unavailable"
    if result.invocation_state in {
        "admission_denied",
        "command_denied",
        "handler_missing",
        "not_routed",
        "payload_invalid",
        "unavailable",
    }:
        return "unavailable", None, "unavailable"
    if (
        result.invocation_state == "outcome_unknown"
        or result.provider_error_reason == MODEL_EMBEDDING_PROVIDER_OUTCOME_UNKNOWN_REASON
    ):
        return "outcome_unknown", None, "provider_outcome_unknown"
    if result.invocation_state == "response_invalid":
        return "response_invalid", None, "response_invalid"
    if result.invocation_state == "provider_failed":
        return "provider_failed", None, "provider_failed"
    if result.invocation_state != "succeeded" or result.response_envelope is None:
        return "unavailable", None, "unavailable"
    try:
        response = response_for_binding(child.binding, request, result.response_envelope.data)
    except AttributeError, ValueError:
        return "response_invalid", None, "response_invalid"
    return "succeeded", response, "succeeded"


def _terminal_revalidation_failure(
    *,
    app_home: Path,
    prepared: PreparedCapabilityProviderInvocation,
    event_context: ModelEmbeddingInvocationEventContext,
    authority_denied: bool,
) -> _BoundModelEmbeddingInvocationResult:
    result_state = "authority_denied" if authority_denied else "unavailable"
    try:
        embedding_invocation_events.record_model_embedding_terminal_event(
            app_home=app_home,
            context=event_context,
            runtime_snapshot=prepared.runtime_loading_result,
            terminal_state="failed",
            terminal_reason=(
                MODEL_EMBEDDING_AUTHORITY_DENIED_REASON
                if authority_denied
                else MODEL_EMBEDDING_REVALIDATION_UNAVAILABLE_REASON
            ),
            provider_error_type=None,
            provider_error_reason=None,
            response_error=None,
        )
    except TransactionOutcomeUnknownError, TransactionCommittedCleanupError:
        return _bound_result_with_trace(
            prepared=prepared,
            state="outcome_unknown",
            trace_state=result_state,
        )
    except Exception:
        return _bound_result_with_trace(
            prepared=prepared,
            state="unavailable",
            trace_state=result_state,
        )
    return _bound_result_with_trace(
        prepared=prepared,
        state=result_state,
    )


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
    response: ModelEmbeddingResponse | None = None,
    trace_state: str | None = None,
    provider_failure_code: str | None = None,
) -> _BoundModelEmbeddingInvocationResult:
    _attempt_generic_trace(
        prepared=prepared,
        state=state if trace_state is None else trace_state,
        provider_failure_code=provider_failure_code,
    )
    return _bound_result(state, response=response)


def _attempt_generic_trace(
    *,
    prepared: PreparedCapabilityProviderInvocation,
    state: str,
    provider_failure_code: str | None = None,
    storage_session=None,
    transaction_scope=None,
) -> None:
    try:
        trace_state, trace_reason, provider_error_type, provider_error_reason, response_error = (
            _generic_trace_metadata(
                state,
                provider_failure_code=provider_failure_code,
            )
        )
        preparation = prepared.preparation
        result = CapabilityProviderInvocationResult(
            app_home=preparation.app_home,
            command_name=preparation.command_name,
            command_origin=preparation.command_origin,
            command_allowed=preparation.command_allowed,
            command_reason=preparation.command_reason,
            caller_plugin_id=preparation.caller_plugin_id,
            capability_name=preparation.capability_name,
            requested_provider_id=preparation.requested_provider_id,
            invocation_state=trace_state,
            invocation_reason=trace_reason,
            preparation=preparation,
            request_envelope=prepared.request_envelope,
            response_envelope=None,
            provider_error_type=provider_error_type,
            provider_error_reason=provider_error_reason,
            response_error=response_error,
        )
        # Started/terminal embedding facts already own child custody. This
        # optional generic trace must not consume the parent's deadline waiting
        # for persistence after the child has completed.
        record_bound_embedding_trace(
            prepared, result, storage_session=storage_session, transaction_scope=transaction_scope
        )
    except Exception:
        if storage_session is not None:
            raise
        return


def _bound_result(
    state: str,
    *,
    response: ModelEmbeddingResponse | None = None,
    no_entry=None,
) -> _BoundModelEmbeddingInvocationResult:
    return _BoundModelEmbeddingInvocationResult(
        invocation_state=state,
        invocation_reason=_BOUND_RESULT_REASONS[state],
        response=response,
        no_entry=no_entry,
    )
