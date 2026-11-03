"""Registered origin Engine execution with service-owned canonical facts.

Only the existing admitted-parent model seam performs the provider effect. This
module creates no local Job/Run/Move, child event, turn or conversation mirror.
"""

from contextlib import ExitStack, suppress
from pathlib import Path

from branespace.app.services.agents.runs.core.bindings import prepare_managed_agent_run_binding
from branespace.app.services.agents.runs.core.context import (
    AgentRunBoundModelAttemptResult,
    AgentRunOperationBindingContext,
    AgentRunProviderInvocationContext,
    BoundModelAttemptController,
)
from branespace.app.services.agents.runs.core.invocation import (
    AgentRunAuthorityUnavailable,
    require_exact_agent_run_grants,
)
from branespace.app.services.agents.runs.core.lifecycle import AgentRunLifecycle
from branespace.app.services.agents.runs.core.model_child import (
    _model_started_payload,
    incomplete_attempt,
)
from branespace.app.services.extensions.runtime import MountedPluginRuntime
from branespace.app.services.extensions.runtime.loading.lifetime import runtime_result_scope
from branespace.app.services.governance.capabilities.invocations.queries import (
    _invoke_typed_model_inference_provider,
)
from branespace.app.services.models.inference.bound_invocations import (
    _CurrentInferenceChildState,
    _event_context,
    _host_authored_request,
    _inspect_current_inference_child,
    _prepared_child_invocation,
    _preseal_model_inference_child,
    _replace_runtime,
)
from branespace.kernel.domain.agents.runs.agent_run_contracts import (
    AgentRunContextualRequest,
    AgentRunProviderResult,
    AgentRunRequest,
)
from branespace.kernel.domain.agents.runs.agent_run_facts import (
    agent_run_model_inference_intent_payload_for_initiator,
    parse_agent_run_model_inference_intent_payload,
)
from branespace.kernel.domain.agents.runs.agent_run_primitives import (
    AGENT_RUN_EVENT_SOURCE,
    AGENT_RUN_EXECUTION_PROFILE,
    AGENT_RUN_MODEL_INFERENCE_INTENT_EVENT_TYPE,
    AGENT_RUN_SINGLE_MOVE_CONTEXTUAL_EXECUTION_PROFILE,
)
from branespace.kernel.domain.agents.runs.binding_facts import AgentRunBindingFacts
from branespace.kernel.domain.agents.runs.managed_execution import ManagedAgentRunOrigin
from branespace.kernel.domain.models.model_inference import (
    MODEL_INFER_CAPABILITY_NAME,
    MODEL_INFER_CONTRACT_DIGEST,
    MODEL_INFER_CONTRACT_ID,
    ModelInferenceRequest,
)
from branespace.kernel.domain.models.model_inference_contextual import (
    MODEL_INFER_CONTEXTUAL_CONTRACT_DIGEST,
    MODEL_INFER_CONTEXTUAL_CONTRACT_ID,
    ContextualModelInferenceRequest,
)
from branespace.kernel.domain.models.model_invocations import (
    MODEL_INVOCATION_EVENT_SOURCE,
    MODEL_INVOCATION_STARTED_EVENT_TYPE,
)
from branespace.kernel.ports.agents.conversation_storage import ConversationStorageProvider
from branespace.kernel.ports.substrate.secrets import SecretVault
from branespace.kernel.ports.substrate.transactions import TransactionOutcomeUnknownError

from .contracts import ManagedModelDispatch, ManagedOriginCallbacks, OriginEngineResult


class ManagedOriginUnavailable(RuntimeError):
    """Origin admission failed before invoking the registered Engine."""


def invoke_managed_origin_engine(
    *,
    app_home: Path,
    mounted_runtime: MountedPluginRuntime,
    plugin_source_roots: tuple[Path, ...],
    origin: ManagedAgentRunOrigin,
    facts: AgentRunBindingFacts,
    lifecycle: AgentRunLifecycle,
    request: AgentRunRequest | AgentRunContextualRequest,
    callbacks: ManagedOriginCallbacks,
    storage_provider: ConversationStorageProvider,
    vault: SecretVault | None = None,
    new_work_guard=None,
    before_model_effect=None,
) -> OriginEngineResult:
    """Execute one admitted text or contextual request through registered owners.

    The caller establishes trusted service admission before releasing this
    request. Constructing origin/facts alone is not authorization. All canonical
    closure and handler-outcome classification remain with the service.
    """
    try:
        if storage_provider is None:
            raise ValueError
        if new_work_guard is not None:
            new_work_guard()
        if (
            type(mounted_runtime) is not MountedPluginRuntime
            or type(lifecycle) is not AgentRunLifecycle
        ):
            raise ValueError
        request_type = {
            AGENT_RUN_EXECUTION_PROFILE: AgentRunRequest,
            AGENT_RUN_SINGLE_MOVE_CONTEXTUAL_EXECUTION_PROFILE: AgentRunContextualRequest,
        }.get(facts.execution_profile)
        if request_type is None or type(request) is not request_type:
            raise ValueError
        request_type.from_payload(request.payload)
        attachments = tuple(request.payload.get("attachments", ()))
        if len({item["artifact_version_id"] for item in attachments}) != len(attachments):
            raise ValueError
        local = _binding(app_home, mounted_runtime.loading_result, origin, facts, storage_provider)
        child = _seal_model(app_home, plugin_source_roots, mounted_runtime, local, storage_provider)
    except Exception:
        raise ManagedOriginUnavailable(
            "Managed origin runtime or authority is unavailable."
        ) from None

    def host_attempt(payload):
        return _model_attempt(
            app_home=app_home,
            roots=plugin_source_roots,
            mounted=mounted_runtime,
            origin=origin,
            facts=facts,
            child=child,
            payload=payload,
            callbacks=callbacks,
            vault=vault,
            new_work_guard=new_work_guard,
            lifecycle=lifecycle,
            before_model_effect=before_model_effect,
            storage_provider=storage_provider,
            attachments=attachments,
        )

    context = AgentRunProviderInvocationContext(
        operation_binding_context=AgentRunOperationBindingContext(
            schema_version=1,
            execution_profile=facts.execution_profile,
            binding_digest=facts.binding.digest,
        ),
        controller=BoundModelAttemptController(
            host_attempt, execution_profile=facts.execution_profile
        ),
    )
    provider_return, provider_failed, provider_returned = None, False, False
    try:
        with mounted_runtime.open_operation_scope() as operation, ExitStack() as owners:
            if new_work_guard is not None:
                new_work_guard()
            local = _binding(
                app_home, mounted_runtime.loading_result, origin, facts, storage_provider
            )
            current = _inspect_current_inference_child(
                app_home=app_home,
                plugin_source_roots=plugin_source_roots,
                child=child,
                _own_runtime=lambda runtime: owners.enter_context(
                    runtime_result_scope(
                        runtime, owned=True, preserve_result=lambda: provider_returned
                    )
                ),
            )
            if current.state is not _CurrentInferenceChildState.READY:
                raise ManagedOriginUnavailable("Origin provider publication is unavailable.")
            provider_return = operation._run_while_active(
                lambda: local.agent_handler.handler(request, context)
            )
            provider_returned = True
    except Exception:
        provider_failed = True
    finally:
        snapshot = context._freeze_and_revoke()
    provider_result = None
    if not provider_failed:
        with suppress(Exception):
            provider_result = AgentRunProviderResult.from_payload(provider_return)
    return OriginEngineResult(provider_result, provider_failed, snapshot)


def _binding(app_home, runtime, origin, facts, storage_provider):
    local = prepare_managed_agent_run_binding(
        runtime_snapshot=runtime,
        origin=origin,
        agent_provider_id=facts.agent_provider_id,
        model_provider_id=facts.model_provider_id,
        model_id=facts.selected_model_id,
        execution_profile=facts.execution_profile,
    )
    if local.facts != facts:
        raise ManagedOriginUnavailable("Origin binding differs from canonical admission.")
    require_exact_agent_run_grants(
        app_home=app_home,
        prepared=local,
        runtime_loading_result=runtime,
        storage_provider=storage_provider,
    )
    return local


def _one(values):
    if len(values) != 1:
        raise ManagedOriginUnavailable("Origin provider evidence is ambiguous or unavailable.")
    return values[0]


def _seal_model(home, roots, mounted, local, storage_provider):
    runtime = mounted.loading_result
    contract_id, contract_digest = (
        (MODEL_INFER_CONTEXTUAL_CONTRACT_ID, MODEL_INFER_CONTEXTUAL_CONTRACT_DIGEST)
        if local.execution_profile == AGENT_RUN_SINGLE_MOVE_CONTEXTUAL_EXECUTION_PROFILE
        else (MODEL_INFER_CONTRACT_ID, MODEL_INFER_CONTRACT_DIGEST)
    )
    caller = _one(
        tuple(
            item
            for item in runtime.activated_manifest_digests
            if item.plugin_id == local.agent_provider_plugin_id
        )
    )
    provider = _one(
        tuple(
            item
            for item in runtime.activated_manifest_digests
            if item.plugin_id == local.model_provider_plugin_id
        )
    )
    contract = _one(
        tuple(
            item
            for item in runtime.provider_contract_sidecars
            if item.provider_id == local.model_provider_id
            and item.provider_plugin_id == local.model_provider_plugin_id
            and item.capability_name == MODEL_INFER_CAPABILITY_NAME
            and item.contract_id == contract_id
            and item.contract_digest == contract_digest
        )
    )
    return _preseal_model_inference_child(
        caller_activation=caller,
        provider=local.model_provider,
        provider_activation=provider,
        provider_contract=contract,
        authority_scope=local.model_authority_scope,
        loading_result=runtime,
        app_home=home,
        plugin_source_roots=roots,
        mounted_runtime=mounted,
        storage_provider=storage_provider,
    )


def _model_attempt(**arguments):
    attempt = None
    with ExitStack() as owners:

        def own(runtime):
            owners.enter_context(
                runtime_result_scope(
                    runtime,
                    owned=True,
                    preserve_result=lambda: type(attempt) is AgentRunBoundModelAttemptResult,
                )
            )

        attempt = _model_attempt_current(_own_runtime=own, **arguments)
        return attempt


def _model_attempt_current(
    *,
    app_home,
    roots,
    mounted,
    origin,
    facts,
    child,
    payload,
    callbacks,
    vault,
    new_work_guard,
    lifecycle,
    before_model_effect,
    storage_provider,
    attachments,
    _own_runtime,
):
    dispatch = None
    child_id = None
    effect_entered = False
    try:
        _binding(app_home, mounted.loading_result, origin, facts, storage_provider)
        current = _inspect_current_inference_child(
            app_home=app_home, plugin_source_roots=roots, child=child, _own_runtime=_own_runtime
        )
        if current.state is not _CurrentInferenceChildState.READY:
            return incomplete_attempt(
                "authority_denied"
                if current.state is _CurrentInferenceChildState.DENIED
                else "unavailable"
            )
        supplied = (
            ContextualModelInferenceRequest.from_payload(payload)
            if attachments
            else ModelInferenceRequest.from_payload(payload)
        )
        supplied_artifacts = supplied.artifact_inputs if attachments else ()
        if supplied_artifacts != attachments:
            return incomplete_attempt("request_invalid")
        request = _host_authored_request(
            child=child,
            text_inputs=supplied.text_inputs,
            artifact_inputs=supplied_artifacts,
            max_output_tokens=supplied.payload.get("generation", {}).get("max_output_tokens"),
        )
        # The Engine may frame input but cannot override the admitted model.
        if (
            supplied.payload.get("model", {}).get("requested_model_id", facts.selected_model_id)
            != facts.selected_model_id
        ):
            return incomplete_attempt("unavailable")
        prepared = _prepared_child_invocation(
            app_home=app_home,
            plugin_source_roots=roots,
            runtime=current.runtime,
            child=child,
            request=request,
            command_origin=facts.initiator.command_origin,
            vault=vault,
        )
        child_id = prepared.request_envelope.invocation_id
        candidate = callbacks.begin_model(prepared.request_envelope)
        _require_dispatch(candidate, prepared, child, origin, facts, lifecycle)
        dispatch = candidate
        _binding(app_home, mounted.loading_result, origin, facts, storage_provider)
        current = _inspect_current_inference_child(
            app_home=app_home,
            plugin_source_roots=roots,
            child=child,
            _previous=current,
            _own_runtime=_own_runtime,
        )
        if current.state is not _CurrentInferenceChildState.READY:
            return _incomplete(
                dispatch,
                "authority_denied"
                if current.state is _CurrentInferenceChildState.DENIED
                else "unavailable",
            )
        prepared = _replace_runtime(prepared, runtime=current.runtime)
        if new_work_guard is not None:
            new_work_guard()
        if before_model_effect is not None:
            before_model_effect()
        effect_entered = True
        result = _invoke_typed_model_inference_provider(
            prepared,
            expected_command_origin=facts.initiator.command_origin,
            expected_authority_scope=facts.model_authority_scope,
        )
        attempt = callbacks.finish_model(dispatch, result)
        if (
            type(attempt) is not AgentRunBoundModelAttemptResult
            or attempt.child_model_invocation_id != child_id
            or attempt.intent_event != dispatch.intent_event
            or attempt.started_event != dispatch.started_event
            or (
                result.invocation_state == "outcome_unknown"
                and attempt.attempt_state != "outcome_unknown"
            )
        ):
            return _incomplete(dispatch, "outcome_unknown")
        return attempt
    except AgentRunAuthorityUnavailable:
        return _incomplete(
            dispatch, "outcome_unknown" if effect_entered else "authority_denied", child_id
        )
    except TransactionOutcomeUnknownError:
        return _incomplete(dispatch, "outcome_unknown", child_id)
    except Exception:
        return _incomplete(
            dispatch, "outcome_unknown" if effect_entered else "unavailable", child_id
        )


def _incomplete(dispatch, state, child_id=None):
    return incomplete_attempt(
        state,
        child_model_invocation_id=child_id
        if dispatch is None
        else dispatch.child_model_invocation_id,
        intent_event=None if dispatch is None else dispatch.intent_event,
        started_event=None if dispatch is None else dispatch.started_event,
    )


def _require_dispatch(dispatch, prepared, child, origin, facts, lifecycle):
    if (
        type(dispatch) is not ManagedModelDispatch
        or dispatch.child_model_invocation_id != prepared.request_envelope.invocation_id
    ):
        raise ValueError("Service model dispatch identity differs.")
    intent, started = dispatch.intent_event, dispatch.started_event
    payload = parse_agent_run_model_inference_intent_payload(intent.payload)
    context = _event_context(request_envelope=prepared.request_envelope, child=child)
    expected = agent_run_model_inference_intent_payload_for_initiator(
        agent_run_invocation_id=origin.operation_id,
        child_model_invocation_id=dispatch.child_model_invocation_id,
        job_id=lifecycle.job_id,
        run_id=lifecycle.run_id,
        move_id=lifecycle.move_id,
        initiator=facts.initiator,
        agent_provider_id=facts.agent_provider_id,
        agent_provider_plugin_id=facts.agent_provider_plugin_id,
        model_provider_id=facts.model_provider_id,
        model_provider_plugin_id=facts.model_provider_plugin_id,
        selected_model_id=facts.selected_model_id,
        binding_digest=facts.binding.digest,
        agent_authority_scope_digest=facts.authority_scope.digest,
        model_authority_scope_digest=facts.model_authority_scope.digest,
        execution_profile=facts.execution_profile,
        request_schema_id=context.request_schema_id,
    )
    if (
        intent.event_type != AGENT_RUN_MODEL_INFERENCE_INTENT_EVENT_TYPE
        or intent.source != AGENT_RUN_EVENT_SOURCE
        or intent.actor_id != facts.agent_provider_plugin_id
        or payload != expected
        or intent.sequence >= started.sequence
        or started.event_type != MODEL_INVOCATION_STARTED_EVENT_TYPE
        or started.source != MODEL_INVOCATION_EVENT_SOURCE
        or started.actor_id != facts.agent_provider_plugin_id
        or started.payload != _model_started_payload(context)
    ):
        raise ValueError("Service model dispatch facts differ from the admitted child.")
