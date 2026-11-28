"""Storage ownership for the closed local MCP initial-consent preparation."""

from contextlib import ExitStack, contextmanager
from datetime import UTC, datetime

from branespace.app.runtime.plugins.snapshot_imports import plugin_runtime_callback_gate
from branespace.app.runtime.storage.managed_history import has_native_phase_reader
from branespace.app.services.agents.tools.authority.binding_observation import (
    _original_dispatch,
    _plain_fields,
    original_profile_configuration,
)
from branespace.app.services.agents.tools.preparation.configuration import _initial_profile_sources
from branespace.app.services.agents.tools.preparation.storage import (
    profile_read_session,
    require_profile_readiness_after_read,
    runtime_storage_provider,
)


def initial_prompt_observations(profile, source):
    """Recover this conversation's existing owner; never create or adopt one."""
    from branespace.app.services.agents.tools.preparation.observations import (
        PreparationObservations,
    )
    from branespace.app.services.models.context.sources import ConversationContextOwner

    context = getattr(source, "context_owner", None)
    if type(context) is not ConversationContextOwner or context.prompt_observations is None:
        return None
    observed = context.prompt_observations
    provider = runtime_storage_provider(profile.home, profile.agent.generation)
    history = profile.agent.generation._publication_metadata.history
    if (
        type(observed) is not PreparationObservations
        or observed.provider is not provider
        or observed.history != history
        or context.storage_provider is not provider
    ):
        raise ValueError("Initial preparation observation belongs to another owner.")
    if observed._closed:
        return None
    observed.require_open()
    observed.select_profile(profile)
    return observed


@contextmanager
def bind_initial_prompt_observations(profile, source, session):
    observed = initial_prompt_observations(profile, source)
    if observed is None or session is None:
        yield
    else:
        with observed.bind_session(session):
            yield


def _plain_request(value, *, depth=0):
    # A supplied Mapping, iterator or conversion callback stays outside this
    # acquisition. The existing request parser still validates the actual data.
    kind = type(value)
    if any(kind is scalar for scalar in (str, int, float, bool)) or value is None:
        return True
    if depth >= 32:
        return False
    if kind is dict:
        return all(
            type(key) is str and _plain_request(item, depth=depth + 1)
            for key, item in value.items()
        )
    if kind is tuple or kind is list:
        return all(_plain_request(item, depth=depth + 1) for item in value)
    return False


def _original_consent_dispatch():
    from . import initial

    kind = initial.PreparedFunctionToolInitialConsent
    return (
        kind.__getattribute__ is object.__getattribute__
        and not any("__getattr__" in base.__dict__ for base in kind.__mro__)
        and all(
            kind.__dict__.get(name) is original
            for name, original in initial._INITIAL_PREPARATION_DISPATCH
        )
        and all(vars(initial).get(name) is original for name, original in initial._INITIAL_READERS)
    )


def _source_provider(profile, computer, *, consumption=False):
    from branespace.app.services.agents.runs.sequential.callbacks.computer.execution.resource_profile import (
        _PREPARATION_DISPATCH,
        MountedComputerResourceCatalog,
        SequentialRunComputerResourcePreparation,
    )
    from branespace.app.services.agents.tools.preparation.profile import PreparedFunctionToolProfile

    if (
        not _original_consent_dispatch()
        or type(profile) is not PreparedFunctionToolProfile
        or type(computer) is not SequentialRunComputerResourcePreparation
        or not original_profile_configuration(profile)
    ):
        return None
    dispatch = dict(_PREPARATION_DISPATCH)
    if (
        not _original_dispatch(
            computer,
            SequentialRunComputerResourcePreparation,
            dispatch[SequentialRunComputerResourcePreparation],
        )
        or not _plain_fields(
            computer,
            (
                "_catalog",
                "_web_presenter",
                "_remote_presenter",
                "_channel_grant_review",
            ),
        )
        or not _plain_fields(computer._catalog, ("_lock", "_mounted", "_home", "_source_roots"))
        or not _original_dispatch(
            computer._catalog,
            MountedComputerResourceCatalog,
            dispatch[MountedComputerResourceCatalog],
        )
    ):
        return None
    if computer._remote_presenter is not None or computer._channel_grant_review is not None:
        return None
    if computer._web_presenter is not None:
        from branespace.app.services.governance.local_access.web_shell_presenter.resolution import (
            original_snapshot_resolution,
        )

        if not consumption or not original_snapshot_resolution(computer._web_presenter.registry):
            return None
    provider = runtime_storage_provider(profile.home, profile.agent.generation)
    return (
        provider
        if (
            has_native_phase_reader(provider)
            and _initial_profile_sources(profile, provider, native_metadata=consumption)
        )
        else None
    )


def _inert_initial_inputs(inputs):
    artifacts = inputs.get("artifact_inputs", ())
    delegations = inputs.get("function_tool_delegations", ())
    now = inputs.get("now")
    return not (
        inputs.get("require_web_presenter") is not False
        or inputs.get("_expected_unbound_turn") is not None
        or inputs.get("require_remote_presenter", False) is not False
        or inputs.get("memory") is not None
        or inputs.get("response_construction") is not None
        or type(artifacts) is not tuple
        or len(artifacts) != 0
        or type(delegations) is not tuple
        or len(delegations) != 0
        or now is not None
        and (type(now) is not datetime or now.tzinfo is not UTC)
        or type(inputs.get("computer_cwd")) is not str
        or not _plain_request(inputs.get("computer_predicates"))
        or not _plain_request(inputs.get("request"))
    )


def _selected_provider(inputs):
    return (
        _source_provider(inputs.get("profile"), inputs.get("computer"))
        if _inert_initial_inputs(inputs)
        else None
    )


def _consumption_provider(consent):
    """Join the original local/Web consumer, with inert already-parsed input."""
    from .initial import PreparedFunctionToolInitialConsent, SequentialRunPrepareResult

    if type(consent) is not PreparedFunctionToolInitialConsent or not _original_consent_dispatch():
        return None
    if (
        consent.construction is not None
        or consent.remote is not None
        or type(consent.artifact_inputs) is not tuple
        or len(consent.artifact_inputs) != 0
        or type(consent.prepare_result) is not SequentialRunPrepareResult
    ):
        return None
    request = consent.prepare_result.challenge_packet.prepare_request.payload
    if (
        consent.prepare_result.plan.payload["command_origin"] not in ("local.cli", "local.http")
        or request.get("function_tool_delegations")
        or request.get("response_construction")
    ):
        return None
    if not _original_memory_binding(consent.memory):
        return None
    if consent.memory is not None:
        from branespace.app.services.agents.runs.sequential.memory.preparation.initial_owner import (
            _CONSUMPTION_DISPATCH as owner_dispatch,
        )
        from branespace.app.services.agents.runs.sequential.memory.preparation.initial_owner import (
            SequentialBoundMemoryInitialOwner,
        )

        if not _original_dispatch(
            consent.memory_owner, SequentialBoundMemoryInitialOwner, owner_dispatch
        ):
            return None
    elif consent.memory_owner is not None:
        return None
    return _source_provider(consent.profile, consent.computer, consumption=True)


def _original_memory_binding(memory):
    from branespace.app.services.agents.runs.sequential.memory.preparation.bound_preparation import (
        _CONSUMPTION_DISPATCH,
        _SequentialBoundMemoryPreparation,
    )

    return memory is None or _original_dispatch(
        memory,
        _SequentialBoundMemoryPreparation,
        _CONSUMPTION_DISPATCH,
    )


def require_consent_in_owned_read(consent, *, now):
    provider = _consumption_provider(consent)
    if provider is None:
        return False
    profile, readiness = consent.profile, []
    with (
        profile_read_session(profile.home, profile.agent.generation) as session,
        bind_initial_prompt_observations(profile, consent.conversation_source, session),
    ):
        consent.require_current(now=now, _storage_session=session, _readiness=readiness)
        if _consumption_provider(consent) is not provider:
            raise ValueError("Initial consumption changed its storage owner.")
    require_profile_readiness_after_read(profile, readiness)
    return True


def require_consent_for_turn(
    consent, *, expected, now, storage_session=None, transaction_scope=None
):
    """Keep the final turn writer and join its fresh initial-consent check."""
    from branespace.app.services.agents.sessions.runtime.function_tool_run_binding import (
        require_unbound_function_tool_turn,
    )

    from .initial import _require_current_in_writer

    profile = consent.profile
    provider = runtime_storage_provider(profile.home, profile.agent.generation)
    joined = _consumption_provider(consent) is provider
    if storage_session is not None:
        if not joined or transaction_scope is None:
            raise ValueError("Initial preparation lost its original turn writer.")
        with bind_initial_prompt_observations(
            profile, consent.conversation_source, storage_session
        ):
            storage_session.require_participants(transaction_scope)
            storage_session.history.require_current(
                consent.computer._storage_history, scope=transaction_scope
            )
            _require_current_in_writer(
                consent,
                storage=storage_session,
                scope=transaction_scope,
                provider=provider,
                now=now,
            )
            if (
                require_unbound_function_tool_turn(storage=storage_session, consent=consent)
                != expected
            ):
                raise ValueError("Initial consent turn changed.")
        return
    if not joined:
        consent.require_current(now=now)
    # Tool approval can hold presenter custody while it writes. Reserve the
    # same callback lane before a consent writer can visit that presenter.
    with plugin_runtime_callback_gate(), ExitStack() as resources:
        if has_native_phase_reader(provider):
            owner = resources.enter_context(
                provider.phase_session(expected_history=consent.computer._storage_history)
            )
            observed = initial_prompt_observations(profile, consent.conversation_source)
            acquisition = (
                owner.admitted_transaction()
                if observed is None
                else observed.admission(owner, writer=True)
            )
            storage, scope, _ = resources.enter_context(acquisition)
        else:
            storage = resources.enter_context(provider.session())
            scope = resources.enter_context(storage.transaction())
        resources.enter_context(
            bind_initial_prompt_observations(profile, consent.conversation_source, storage)
        )
        storage.require_participants(scope)
        storage.history.require_current(consent.computer._storage_history, scope=scope)
        if joined:
            _require_current_in_writer(
                consent, storage=storage, scope=scope, provider=provider, now=now
            )
        if require_unbound_function_tool_turn(storage=storage, consent=consent) != expected:
            raise ValueError("Initial consent turn changed.")


def require_preparing_turn(session, expected):
    """Recheck accepted cancellation in the exact policy or grant owner's scope."""
    if expected is None:
        return
    from branespace.app.services.agents.runs.function_tools.inspection.turn_facts import (
        require_function_tool_turn,
    )

    session.require_coherent_read()
    rows = session.function_tool_turns.by_id(expected.turn_id)
    if rows is None or require_function_tool_turn(rows) != expected:
        raise ValueError("Initial preparation turn changed.")


def prepare_policy_binding(
    profile, computer, memory, *, expected_turn=None, conversation_source=None
):
    """Finish the initial read before Memory finalization can write its grants."""
    from branespace.app.services.agents.tools.authority.execution_facts import (
        function_tool_profile_binding_payload,
    )
    from branespace.kernel.domain.agents.sequential.contracts.sequential_session_metadata import (
        SequentialAgentRunBinding,
    )

    provider = (
        _source_provider(profile, computer, consumption=True)
        if _original_memory_binding(memory)
        else None
    )
    readiness = []
    with (
        profile_read_session(profile.home, profile.agent.generation) as session,
        bind_initial_prompt_observations(profile, conversation_source, session),
    ):
        require_preparing_turn(session, expected_turn)
        policy = session.agent_run_policy.inspect()
        if provider is not None:
            binding = SequentialAgentRunBinding(
                function_tool_profile_binding_payload(
                    profile,
                    computer,
                    profile._binding_fields(computer, memory),
                )
            )
            profile.require_binding_current(
                binding,
                computer=computer,
                memory=memory,
                storage_session=session,
                _readiness=readiness,
            )
            if _source_provider(profile, computer, consumption=True) is not provider:
                raise ValueError("Initial preparation changed its storage owner.")
    if provider is None:
        binding = profile.bind(computer=computer, memory=memory)
    else:
        require_profile_readiness_after_read(profile, readiness)
    return policy, binding


@contextmanager
def owned_initial_observation(inputs):
    """Keep custom/effect-bearing preparation on its original call path."""
    provider = _selected_web_turn_provider(inputs)
    if provider is not None:
        profile, readiness = inputs["profile"], []
        history = profile.agent.generation._publication_metadata.history
        with (
            plugin_runtime_callback_gate(),
            provider.phase_session(expected_history=history) as owner,
            owner.transaction() as (session, scope),
            bind_initial_prompt_observations(profile, inputs.get("_conversation_source"), session),
        ):
            require_preparing_turn(session, inputs["_expected_unbound_turn"])
            transactions = session.transactions
            checkpoint = transactions.phase_checkpoint(scope)
            yield session, readiness, scope
            if (
                _selected_web_turn_provider(inputs) is not provider
                or session.transactions is not transactions
            ):
                raise ValueError("Initial preparation changed its turn writer.")
            session.require_participants(scope)
            transactions.require_phase_unchanged(scope, checkpoint)
        if _selected_web_turn_provider(inputs) is not provider:
            raise ValueError("Initial preparation changed its turn writer.")
        require_profile_readiness_after_read(profile, readiness)
        return
    provider = _selected_provider(inputs)
    if provider is None:
        yield None, None, None
        return
    profile = inputs["profile"]
    readiness = []
    with (
        profile_read_session(profile.home, profile.agent.generation) as session,
        bind_initial_prompt_observations(profile, inputs.get("_conversation_source"), session),
    ):
        require_preparing_turn(session, inputs.get("_expected_unbound_turn"))
        transactions = session.transactions
        checkpoint = transactions.phase_checkpoint(None)
        yield session, readiness, None
        if _selected_provider(inputs) is not provider or session.transactions is not transactions:
            raise ValueError("Initial preparation changed its storage owner.")
        session.require_coherent_read()
        transactions.require_phase_unchanged(None, checkpoint)
    if _selected_provider(inputs) is not provider:
        raise ValueError("Initial preparation changed its storage owner.")
    require_profile_readiness_after_read(profile, readiness)


def _selected_web_turn_provider(inputs):
    """Original inert Web preparation may join its required final turn writer.

    Memory grants, delegated effects and replaceable materializers retain their
    existing separate lifetimes. No challenge or Run is created in this writer.
    """
    from branespace.kernel.domain.agents.sessions.session_turns import AgentSessionTurnRecord

    expected = inputs.get("_expected_unbound_turn")
    if (
        inputs.get("require_web_presenter") is not True
        or type(expected) is not AgentSessionTurnRecord
        or expected.command_origin != "local.http"
    ):
        return None
    ordinary = {**inputs, "require_web_presenter": False, "_expected_unbound_turn": None}
    # Apply the same inert-input restrictions as the existing standalone read,
    # while allowing the original snapshot-bound Web presenter resolution.
    if not _inert_initial_inputs(ordinary):
        return None
    return _source_provider(inputs.get("profile"), inputs.get("computer"), consumption=True)
