"""Storage ownership for the closed local MCP initial-consent preparation."""

from contextlib import contextmanager
from datetime import UTC, datetime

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
from branespace.data_layer.agent_custody.currentness.read import (
    initial_preparation_provider_original,
)


def _plain_request(value, *, depth=0):
    # A supplied Mapping, iterator or conversion callback stays outside this
    # acquisition. The existing request parser still validates the actual data.
    kind = type(value)
    if any(kind is scalar for scalar in (str, int, float, bool)) or value is None:
        return True
    if depth >= 32:
        return False
    if kind is dict:
        return all(type(key) is str and _plain_request(item, depth=depth + 1)
                   for key, item in value.items())
    if kind is tuple or kind is list:
        return all(_plain_request(item, depth=depth + 1) for item in value)
    return False


def _original_consent_dispatch():
    from . import initial

    kind = initial.PreparedFunctionToolInitialConsent
    return (
        kind.__getattribute__ is object.__getattribute__
        and not any("__getattr__" in base.__dict__ for base in kind.__mro__)
        and all(kind.__dict__.get(name) is original
                for name, original in initial._INITIAL_PREPARATION_DISPATCH)
        and all(vars(initial).get(name) is original for name, original in initial._INITIAL_READERS)
    )


def _source_provider(profile, computer):
    from branespace.app.services.agents.runs.sequential.callbacks.computer.execution.resource_profile import (
        _PREPARATION_DISPATCH,
        MountedComputerResourceCatalog,
        SequentialRunComputerResourcePreparation,
    )
    from branespace.app.services.agents.tools.preparation.profile import PreparedFunctionToolProfile

    if (not _original_consent_dispatch()
            or type(profile) is not PreparedFunctionToolProfile
            or type(computer) is not SequentialRunComputerResourcePreparation
            or not original_profile_configuration(profile)):
        return None
    dispatch = dict(_PREPARATION_DISPATCH)
    if (not _original_dispatch(computer, SequentialRunComputerResourcePreparation,
                               dispatch[SequentialRunComputerResourcePreparation])
            or not _plain_fields(computer, (
                "_catalog", "_web_presenter", "_remote_presenter", "_channel_grant_review",
            ))
            or not _plain_fields(computer._catalog, ("_lock", "_mounted", "_home", "_source_roots"))
            or not _original_dispatch(computer._catalog, MountedComputerResourceCatalog,
                                      dispatch[MountedComputerResourceCatalog])):
        return None
    if (computer._web_presenter is not None or computer._remote_presenter is not None
            or computer._channel_grant_review is not None):
        return None
    provider = runtime_storage_provider(profile.home, profile.agent.generation)
    return provider if (initial_preparation_provider_original(provider)
                        and _initial_profile_sources(profile, provider)) else None


def _selected_provider(inputs):
    artifacts = inputs.get("artifact_inputs", ())
    delegations = inputs.get("function_tool_delegations", ())
    now = inputs.get("now")
    if (
        inputs.get("require_web_presenter") is not False
        or inputs.get("require_remote_presenter", False) is not False
        or inputs.get("memory") is not None
        or inputs.get("response_construction") is not None
        or type(artifacts) is not tuple or len(artifacts) != 0
        or type(delegations) is not tuple or len(delegations) != 0
        or now is not None and (type(now) is not datetime or now.tzinfo is not UTC)
        or type(inputs.get("computer_cwd")) is not str
        or not _plain_request(inputs.get("computer_predicates"))
        or not _plain_request(inputs.get("request"))
    ):
        return None
    return _source_provider(inputs.get("profile"), inputs.get("computer"))


def _consumption_provider(consent):
    """Reuse only the original local program, with inert already-parsed input."""
    from .initial import PreparedFunctionToolInitialConsent, SequentialRunPrepareResult

    if type(consent) is not PreparedFunctionToolInitialConsent or not _original_consent_dispatch():
        return None
    if (consent.memory is not None or consent.memory_owner is not None
            or consent.construction is not None or consent.remote is not None
            or type(consent.artifact_inputs) is not tuple or len(consent.artifact_inputs) != 0
            or type(consent.prepare_result) is not SequentialRunPrepareResult):
        return None
    request = consent.prepare_result.challenge_packet.prepare_request.payload
    if (consent.prepare_result.plan.payload["command_origin"] != "local.cli"
            or request.get("function_tool_delegations")
            or request.get("response_construction")):
        return None
    return _source_provider(consent.profile, consent.computer)


@contextmanager
def owned_initial_observation(inputs):
    """Keep custom/effect-bearing preparation on its original call path."""
    provider = _selected_provider(inputs)
    if provider is None:
        yield None, None
        return
    profile = inputs["profile"]
    readiness = []
    with profile_read_session(profile.home, profile.agent.generation) as session:
        transactions = session.transactions
        checkpoint = transactions.phase_checkpoint(None)
        yield session, readiness
        if _selected_provider(inputs) is not provider or session.transactions is not transactions:
            raise ValueError("Initial preparation changed its storage owner.")
        session.require_coherent_read()
        transactions.require_phase_unchanged(None, checkpoint)
    if _selected_provider(inputs) is not provider:
        raise ValueError("Initial preparation changed its storage owner.")
    require_profile_readiness_after_read(profile, readiness)
