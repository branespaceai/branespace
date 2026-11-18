"""Capture exact current grant and participant facts before initial consumption.

This is a read-only input to the existing consumption transaction, not consent
or a dispatch seal. That transaction must recheck these facts and the live
Profile/source/connection preparation while holding its write lock.
"""

from __future__ import annotations

from contextlib import closing, nullcontext

from branespace.app.services.agents.runs.function_tools.execution.persistence import RunStorage
from branespace.app.services.agents.runs.function_tools.preparation.initial import (
    FunctionToolInitialConsentUnavailable,
    PreparedFunctionToolInitialConsent,
)
from branespace.app.services.agents.runs.function_tools.preparation.initial_observation import (
    _consumption_provider,
    initial_prompt_observations,
)
from branespace.app.services.agents.runs.sequential.preparation.session.challenge_initialization import (
    _capture_sequential_run_consumption_authority_snapshot,
    _SequentialConsumptionActivationExpectation,
    _SequentialConsumptionGrantExpectation,
    _SequentialRunConsumptionAuthoritySnapshot,
)
from branespace.app.services.agents.runs.sequential.preparation.session.consumption_authority import (
    _memory_authority_expectations,
)
from branespace.app.services.agents.sequential_presets.function_tool_authority import (
    FunctionToolProfileAuthority,
)
from branespace.app.services.agents.sequential_presets.function_tool_grant_storage import (
    original_initial_authority_dispatch,
)
from branespace.app.services.agents.tools.preparation.storage import (
    require_profile_readiness_after_read,
    runtime_storage_provider,
)
from branespace.kernel.domain.agents.sequential.admission.sequential_run_challenges import (
    SequentialRunSupervisedChallengeInvalidationCode,
)


def capture_function_tool_initial_authority(
    prepared: PreparedFunctionToolInitialConsent,
) -> _SequentialRunConsumptionAuthoritySnapshot:
    """Read the current exact model/context/use/leaf grants; never grant them."""
    try:
        if type(prepared) is not PreparedFunctionToolInitialConsent:
            raise ValueError
        with prepared.profile.mounted_runtime.open_operation_scope() as operation:
            return operation._run_while_active(lambda: _capture(prepared))
    except Exception:
        raise FunctionToolInitialConsentUnavailable(
            "function_tool_initial_authority_unavailable"
        ) from None


def _capture(prepared):
    # Decide before invoking any replaceable factory. Custom/self-restoring
    # dispatch keeps the ordinary path for this entire capture.
    provider = _consumption_provider(prepared)
    if provider is None or not original_initial_authority_dispatch():
        return _capture_separately(prepared)
    profile, readiness = prepared.profile, []
    history = profile.agent.generation._publication_metadata.history
    observed = initial_prompt_observations(profile, prepared.conversation_source)
    with (closing(RunStorage(provider, history)) as storage,
          nullcontext() if observed is None else storage.observe_prompt(observed),
          storage.read("initial.authority") as phase):
        profile._require_captured_binding(
            prepared.binding, computer=prepared.computer, memory=prepared.memory,
            storage_session=phase.session,
        )
        authority = FunctionToolProfileAuthority.from_initial_consent(
            prepared, _storage_session=phase.session, _readiness=readiness,
        )
        try:
            if (_consumption_provider(prepared) is not provider
                    or not original_initial_authority_dispatch(authority)
                    or authority._binding != prepared.binding):
                raise ValueError
            captured = _capture_facts(
                prepared, authority, provider, phase, storage_session=phase.session, readiness=readiness,
                **_memory_expectations(prepared),
            )
            prepared.require_current(_storage_session=phase.session, _readiness=readiness)
            if (_consumption_provider(prepared) is not provider
                    or not original_initial_authority_dispatch(authority)):
                raise ValueError
            phase.require(scope=None)
        finally:
            authority.close()
    if (_consumption_provider(prepared) is not provider
            or not original_initial_authority_dispatch()):
        raise ValueError
    require_profile_readiness_after_read(profile, readiness)
    return captured


def _capture_separately(prepared):
    prepared.profile._require_captured_binding(
        prepared.binding, computer=prepared.computer, memory=prepared.memory,
    )
    authority = FunctionToolProfileAuthority.from_initial_consent(prepared)
    try:
        if authority._binding != prepared.binding:
            raise ValueError
        memory_activations, memory_grants = (), ()
        if prepared.memory_owner is not None:
            recall, observe = prepared.memory_owner._exact_plans_for_consumption_fence(
                prepare_result=prepared.prepare_result,
                binding=prepared.binding,
                authority_scope=prepared.authority,
            )
            memory_activations, memory_grants = _memory_authority_expectations(
                recall=recall,
                observe=observe,
                invalidation_code=SequentialRunSupervisedChallengeInvalidationCode.MEMORY_OWNER_UNAVAILABLE,
            )
        provider = runtime_storage_provider(prepared.profile.home, prepared.profile.agent.generation)
        history = prepared.profile.agent.generation._publication_metadata.history
        # These may be supplied readers. Finish their own admission/cleanup
        # before the fixed Core snapshot; no callback borrows its SQL lifetime.
        participants = _participants(prepared)
        observed = initial_prompt_observations(prepared.profile, prepared.conversation_source)
        with (closing(RunStorage(provider, history)) as storage,
              nullcontext() if observed is None else storage.observe_prompt(observed),
              storage.read("initial.authority") as phase):
            captured = _capture_facts(
                prepared, authority, provider, phase,
                participant_activations=participants,
                memory_activations=memory_activations, memory_grants=memory_grants,
            )
        prepared.require_current()
        return captured
    finally:
        authority.close()


def _memory_expectations(prepared):
    if prepared.memory_owner is None:
        return {}
    recall, observe = prepared.memory_owner._exact_plans_for_consumption_fence(
        prepare_result=prepared.prepare_result, binding=prepared.binding,
        authority_scope=prepared.authority,
    )
    activations, grants = _memory_authority_expectations(
        recall=recall, observe=observe,
        invalidation_code=SequentialRunSupervisedChallengeInvalidationCode.MEMORY_OWNER_UNAVAILABLE,
    )
    return {"memory_activations": activations, "memory_grants": grants}


def _capture_facts(
    prepared, authority, provider, phase, *, storage_session=None, readiness=None,
    memory_activations=(), memory_grants=(), participant_activations=None,
):
    code = SequentialRunSupervisedChallengeInvalidationCode.AGENT_BINDING_CHANGED
    if participant_activations is None:
        participant_activations = _participants(prepared, **({} if storage_session is None else {
            "storage_session": storage_session, "readiness": readiness,
        }))
    return _capture_sequential_run_consumption_authority_snapshot(
        app_home=prepared.profile.home,
        storage_provider=provider, storage_phase=phase,
        activations=(*participant_activations, *memory_activations),
        grants=tuple(
            _SequentialConsumptionGrantExpectation(
                grant=item.request.grant,
                authority_scope=item.request.authority_scope,
                invalidation_code=code,
            )
            for item in authority._requirements
        ) + tuple(memory_grants),
        binding_digest=prepared.binding.digest,
        physical_resource_lock_id=prepared.computer.physical_resource_lock_id,
        function_tool_consent=prepared,
    )


def _participants(prepared, *, storage_session=None, readiness=None):
    profile, bound = prepared.profile, prepared.binding.payload
    computer = bound["computer_binding"]
    codes = {
        name: SequentialRunSupervisedChallengeInvalidationCode.AGENT_BINDING_CHANGED
        for name in (
            bound["agent_provider_plugin_id"],
            bound["model_provider_plugin_id"],
        )
    }
    for name in (computer["provider_plugin_id"],):
        codes[name] = SequentialRunSupervisedChallengeInvalidationCode.COMPUTER_BINDING_CHANGED
    for projection in profile.projections:
        for contribution in (projection.provider_contribution, projection.steward_contribution):
            codes[contribution.plugin_id] = (
                SequentialRunSupervisedChallengeInvalidationCode.AGENT_BINDING_CHANGED
            )
    observations = {}
    for remote in profile.remote_tools:
        tool = remote.binding.payload
        key = (
            remote._catalog,
            tool["observed_catalog_revision"],
            tool["remote_client_options_snapshot_id"],
            remote._readiness_revision,
        )
        if key not in observations:
            observations[key] = remote._binding_observation(
                **({} if storage_session is None else {"_storage_session": storage_session})
            )
            if readiness is not None:
                readiness.append(observations[key])
        # The witness is shared only in this capture; each tool still proves
        # its own operation, retained generation and readiness deadlines.
        remote._require_binding_observation_current(observations[key])
        source = observations[key].selection.source_binding.payload
        for name in (
            tool["provider_plugin_id"],
            source["owner_plugin_id"],
        ):
            if name is not None:
                codes[name] = SequentialRunSupervisedChallengeInvalidationCode.AGENT_BINDING_CHANGED
    activations = {
        item.plugin_id: item for item in profile.agent.generation.activated_manifest_digests
    }
    return tuple(
        _SequentialConsumptionActivationExpectation(
            activation=activations[name], invalidation_code=code
        )
        for name, code in sorted(codes.items())
    )
