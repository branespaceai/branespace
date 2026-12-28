"""Challenge-specific transaction-time helpers for sequential initialization."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, replace
from datetime import datetime
from pathlib import Path
from threading import get_ident
from typing import Any

from branespace.app.services.agents.runs.function_tools.execution.persistence import RunStoragePhase
from branespace.app.services.extensions.runtime import ActivatedPluginManifestDigest
from branespace.kernel.domain.agents.runs.agent_run_contracts import AgentRunInitiator
from branespace.kernel.domain.agents.sequential.admission.sequential_run_challenges import (
    SequentialRunPrepareResult,
    SequentialRunSupervisedChallenge,
    SequentialRunSupervisedChallengeInvalidationCode,
    consume_sequential_run_challenge,
    invalidate_sequential_run_challenge,
    validate_sequential_run_challenge_prepare_result,
)
from branespace.kernel.domain.agents.sequential.computer.sequential_computer_executions import (
    SEQUENTIAL_RUN_COMPUTER_CLI_APPROVAL_METHOD,
    SEQUENTIAL_RUN_COMPUTER_CLI_PRESENTER_ID,
    SequentialRunComputerLimits,
    SequentialRunComputerPolicy,
)
from branespace.kernel.domain.agents.sequential.contracts.sequential_session_metadata import (
    SequentialAgentRunAuthorityScope,
    SequentialAgentRunBinding,
)
from branespace.kernel.domain.agents.sequential.contracts.sequential_worker_contracts import (
    AgentRunSequentialWorkerSettings,
)
from branespace.kernel.domain.extensions.plugin_settings import PluginSettingsSnapshot
from branespace.kernel.domain.extensions.plugins import (
    PluginLifecycleRecord,
    PluginLifecycleState,
)
from branespace.kernel.domain.governance.computer_delegation_policy import (
    computer_delegation_deadline,
)
from branespace.kernel.domain.governance.scoped_permissions import (
    ScopedPermissionGrant,
    ScopedPermissionGrantRecord,
    ScopedPermissionGrantStatus,
)
from branespace.kernel.domain.substrate.storage import CoreHistoryAdmission
from branespace.kernel.ports.agents.conversation_storage import (
    ConversationStorageProvider,
    ConversationStorageSession,
)
from branespace.kernel.ports.agents.sequential_run_challenges import SequentialRunChallengeStore
from branespace.kernel.ports.governance.authority_storage import AuthorityScopedPermissions
from branespace.kernel.ports.substrate.transactions import (
    ScopedTransactionManager,
    TransactionScope,
)
from branespace.kernel.services.extensions.plugins.activation import (
    PluginActivationStatus,
    activation_statuses_from_events,
)

from .contracts import (
    SequentialRunDelegationScopeSeed,
)

_CONSUMPTION_AUTHORITY_UNAVAILABLE = "sequential consumption authority unavailable."
_CONSUMPTION_AUTHORITY_SNAPSHOT_GUARD = object()


@dataclass(frozen=True, slots=True, repr=False)
class _SequentialConsumptionActivationExpectation:
    activation: ActivatedPluginManifestDigest
    invalidation_code: SequentialRunSupervisedChallengeInvalidationCode


@dataclass(frozen=True, slots=True, repr=False)
class _SequentialConsumptionGrantExpectation:
    grant: ScopedPermissionGrant
    authority_scope: Mapping[str, Any]
    invalidation_code: SequentialRunSupervisedChallengeInvalidationCode


@dataclass(frozen=True, slots=True, repr=False)
class _SequentialConsumptionParticipantSnapshot:
    activation: ActivatedPluginManifestDigest
    lifecycle: PluginLifecycleRecord
    status: PluginActivationStatus
    invalidation_code: SequentialRunSupervisedChallengeInvalidationCode


@dataclass(frozen=True, slots=True, repr=False)
class _SequentialConsumptionGrantSnapshot:
    record: ScopedPermissionGrantRecord
    invalidation_code: SequentialRunSupervisedChallengeInvalidationCode


@dataclass(frozen=True, slots=True, repr=False, init=False)
class _SequentialRunConsumptionAuthoritySnapshot:
    participants: tuple[_SequentialConsumptionParticipantSnapshot, ...]
    grants: tuple[_SequentialConsumptionGrantSnapshot, ...]
    binding_digest: str
    physical_resource_lock_id: str
    owner_thread_id: int
    function_tool_consent: object | None
    storage_provider: ConversationStorageProvider
    history: CoreHistoryAdmission

    def __init__(
        self,
        *,
        _guard: object,
        participants: tuple[_SequentialConsumptionParticipantSnapshot, ...],
        grants: tuple[_SequentialConsumptionGrantSnapshot, ...],
        binding_digest: str,
        physical_resource_lock_id: str,
        owner_thread_id: int,
        storage_provider: ConversationStorageProvider,
        history: CoreHistoryAdmission,
        function_tool_consent: object | None = None,
    ) -> None:
        if (
            _guard is not _CONSUMPTION_AUTHORITY_SNAPSHOT_GUARD
            or type(participants) is not tuple
            or not participants
            or any(
                type(value) is not _SequentialConsumptionParticipantSnapshot
                for value in participants
            )
            or type(grants) is not tuple
            or not grants
            or any(type(value) is not _SequentialConsumptionGrantSnapshot for value in grants)
            or type(binding_digest) is not str
            or not binding_digest
            or type(physical_resource_lock_id) is not str
            or not physical_resource_lock_id
            or type(owner_thread_id) is not int
            or owner_thread_id != get_ident()
            or not callable(getattr(storage_provider, "session", None))
            or type(history) is not CoreHistoryAdmission
        ):
            raise TypeError(_CONSUMPTION_AUTHORITY_UNAVAILABLE)
        if function_tool_consent is not None:
            _require_function_tool_consent(
                function_tool_consent,
                binding_digest=binding_digest,
                physical_resource_lock_id=physical_resource_lock_id,
            )
        object.__setattr__(self, "participants", participants)
        object.__setattr__(self, "grants", grants)
        object.__setattr__(self, "binding_digest", binding_digest)
        object.__setattr__(self, "physical_resource_lock_id", physical_resource_lock_id)
        object.__setattr__(self, "owner_thread_id", owner_thread_id)
        object.__setattr__(self, "function_tool_consent", function_tool_consent)
        object.__setattr__(self, "storage_provider", storage_provider)
        object.__setattr__(self, "history", history)


class _SequentialConsumptionAuthorityDrift(RuntimeError):
    def __init__(
        self,
        invalidation_code: SequentialRunSupervisedChallengeInvalidationCode,
    ) -> None:
        self.invalidation_code = invalidation_code
        super().__init__(_CONSUMPTION_AUTHORITY_UNAVAILABLE)


def _consume_approved_challenge_and_initialize_sequential_agent_session(
    *,
    app_home: Path,
    initiator: AgentRunInitiator,
    binding: SequentialAgentRunBinding,
    authority_scope: SequentialAgentRunAuthorityScope,
    delegation_scope_seed: SequentialRunDelegationScopeSeed,
    computer_policy: SequentialRunComputerPolicy,
    computer_limits: SequentialRunComputerLimits,
    approved_challenge: SequentialRunSupervisedChallenge,
    prepare_result: SequentialRunPrepareResult,
    sealed_worker_settings: AgentRunSequentialWorkerSettings | None,
    sealed_authority: _SequentialRunConsumptionAuthoritySnapshot | None,
):
    """Atomically consume approval and create the zero-Move lifecycle prefix."""

    # Local import keeps the shared custody/state-machine module independent of
    # this production-only challenge adapter at module import time.
    from .initialization import (
        _initialize_sequential_agent_session,
    )

    return _initialize_sequential_agent_session(
        app_home=app_home,
        initiator=initiator,
        binding=binding,
        authority_scope=authority_scope,
        delegation_scope_seed=delegation_scope_seed,
        computer_policy=computer_policy,
        computer_limits=computer_limits,
        approved_challenge=approved_challenge,
        prepare_result=prepare_result,
        sealed_worker_settings=sealed_worker_settings,
        sealed_authority=sealed_authority,
        fixture_challenge_consumption_guard=None,
    )


def _capture_sequential_run_consumption_authority_snapshot(
    *,
    app_home: Path,
    activations: tuple[_SequentialConsumptionActivationExpectation, ...],
    grants: tuple[_SequentialConsumptionGrantExpectation, ...],
    binding_digest: str,
    physical_resource_lock_id: str,
    function_tool_consent: object | None = None,
    storage_provider: ConversationStorageProvider,
    storage_phase: RunStoragePhase,
) -> _SequentialRunConsumptionAuthoritySnapshot:
    """Seal exact Core authority rows before entering the lifecycle transaction."""

    try:
        normalized_activations = _normalize_activation_expectations(activations)
        normalized_grants = _normalize_grant_expectations(grants)
        if function_tool_consent is not None:
            exact = _require_function_tool_consent(
                function_tool_consent,
                binding_digest=binding_digest,
                physical_resource_lock_id=physical_resource_lock_id,
            )
            if exact.profile.home != app_home:
                raise ValueError
        if (
            type(binding_digest) is not str
            or not binding_digest
            or type(physical_resource_lock_id) is not str
            or not physical_resource_lock_id
        ):
            raise ValueError
        if type(storage_phase) is not RunStoragePhase:
            raise ValueError
        storage_phase.require(scope=None)
        provider = storage_phase.owner.provider
        if provider is not storage_provider:
            raise ValueError
        session, history = storage_phase.session, storage_phase.owner.history
        if function_tool_consent is not None:
            _require_unbound_turn_in_session(session, function_tool_consent)
        lifecycle_store = session.lifecycle
        lifecycles, statuses = _current_participant_facts(
            lifecycle_store,
            tuple(item.activation.plugin_id for item in normalized_activations),
        )
        participant_snapshots = tuple(
            _capture_participant_snapshot(
                lifecycles=lifecycles,
                statuses=statuses,
                expectation=expectation,
            )
            for expectation in normalized_activations
        )
        grant_store = session.scoped_permissions
        current_grants = _read_consumption_grants(
            grant_store,
            tuple(expectation.grant for expectation in normalized_grants),
        )
        grant_snapshots = tuple(
            _capture_grant_snapshot(
                record=record,
                expectation=expectation,
            )
            for expectation, record in zip(normalized_grants, current_grants, strict=True)
        )
        if physical_resource_lock_id in (
            session.computer_quarantine.list_quarantining_physical_resource_lock_ids()
        ):
            raise _SequentialConsumptionAuthorityDrift(
                SequentialRunSupervisedChallengeInvalidationCode.COMPUTER_BINDING_CHANGED
            )
        return _SequentialRunConsumptionAuthoritySnapshot(
            _guard=_CONSUMPTION_AUTHORITY_SNAPSHOT_GUARD,
            participants=participant_snapshots,
            grants=grant_snapshots,
            binding_digest=binding_digest,
            physical_resource_lock_id=physical_resource_lock_id,
            owner_thread_id=get_ident(),
            storage_provider=provider,
            history=history,
            function_tool_consent=function_tool_consent,
        )
    except _SequentialConsumptionAuthorityDrift:
        raise
    except Exception:
        raise RuntimeError(_CONSUMPTION_AUTHORITY_UNAVAILABLE) from None


def _normalize_activation_expectations(
    values: tuple[_SequentialConsumptionActivationExpectation, ...],
) -> tuple[_SequentialConsumptionActivationExpectation, ...]:
    if type(values) is not tuple or not values:
        raise ValueError
    by_plugin: dict[str, _SequentialConsumptionActivationExpectation] = {}
    for value in values:
        if (
            type(value) is not _SequentialConsumptionActivationExpectation
            or type(value.activation) is not ActivatedPluginManifestDigest
            or type(value.invalidation_code) is not SequentialRunSupervisedChallengeInvalidationCode
        ):
            raise ValueError
        existing = by_plugin.get(value.activation.plugin_id)
        if existing is not None and existing.activation != value.activation:
            raise ValueError
        by_plugin.setdefault(value.activation.plugin_id, value)
    return tuple(by_plugin[plugin_id] for plugin_id in sorted(by_plugin))


def _normalize_grant_expectations(
    values: tuple[_SequentialConsumptionGrantExpectation, ...],
) -> tuple[_SequentialConsumptionGrantExpectation, ...]:
    if type(values) is not tuple or not values:
        raise ValueError
    by_key: dict[tuple[object, ...], _SequentialConsumptionGrantExpectation] = {}
    for value in values:
        if (
            type(value) is not _SequentialConsumptionGrantExpectation
            or type(value.grant) is not ScopedPermissionGrant
            or not isinstance(value.authority_scope, Mapping)
            or type(value.invalidation_code) is not SequentialRunSupervisedChallengeInvalidationCode
        ):
            raise ValueError
        grant = value.grant
        key = (
            grant.caller_plugin_id,
            grant.capability_name,
            grant.risk_class,
            grant.authority_scope_schema_id,
            grant.authority_scope_digest,
        )
        existing = by_key.get(key)
        if existing is not None and existing.authority_scope != value.authority_scope:
            raise ValueError
        by_key.setdefault(key, value)
    return tuple(by_key[key] for key in sorted(by_key, key=repr))


def _current_participant_facts(lifecycle_store, plugin_ids):
    facts = lifecycle_store.current_activation_facts(plugin_ids=tuple(dict.fromkeys(plugin_ids)))
    return (
        {item.lifecycle.plugin_id: item.lifecycle for item in facts},
        activation_statuses_from_events(
            item.activation_event for item in facts if item.activation_event is not None
        ),
    )


def _capture_participant_snapshot(
    *,
    lifecycles: Mapping[str, PluginLifecycleRecord],
    statuses: Mapping[str, PluginActivationStatus],
    expectation: _SequentialConsumptionActivationExpectation,
) -> _SequentialConsumptionParticipantSnapshot:
    activation = expectation.activation
    lifecycle = lifecycles.get(activation.plugin_id)
    status = statuses.get(activation.plugin_id)
    if (
        lifecycle is None
        or status is None
        or not _participant_is_exactly_active(
            activation=activation,
            lifecycle=lifecycle,
            status=status,
        )
    ):
        raise _SequentialConsumptionAuthorityDrift(expectation.invalidation_code)
    return _SequentialConsumptionParticipantSnapshot(
        activation=activation,
        lifecycle=lifecycle,
        status=status,
        invalidation_code=expectation.invalidation_code,
    )


def _capture_grant_snapshot(
    *,
    record: ScopedPermissionGrantRecord | None,
    expectation: _SequentialConsumptionGrantExpectation,
) -> _SequentialConsumptionGrantSnapshot:
    if record is None or record.status is ScopedPermissionGrantStatus.REVOKED:
        raise _SequentialConsumptionAuthorityDrift(expectation.invalidation_code)
    if not _grant_record_matches_expectation(record=record, expectation=expectation):
        raise ValueError
    return _SequentialConsumptionGrantSnapshot(
        record=record,
        invalidation_code=expectation.invalidation_code,
    )


def _participant_is_exactly_active(
    *,
    activation: ActivatedPluginManifestDigest,
    lifecycle: PluginLifecycleRecord,
    status: PluginActivationStatus,
) -> bool:
    return (
        lifecycle.plugin_id == activation.plugin_id
        and lifecycle.state is PluginLifecycleState.ENABLED
        and status.plugin_id == activation.plugin_id
        and status.activated
        and status.version == lifecycle.version
        and status.manifest_path == lifecycle.manifest_path
        and status.manifest_digest == activation.manifest_digest
        and status.runtime_artifact_revision == activation.runtime_artifact_revision
    )


def _grant_record_matches_expectation(
    *,
    record: ScopedPermissionGrantRecord,
    expectation: _SequentialConsumptionGrantExpectation,
) -> bool:
    grant = expectation.grant
    return (
        type(record) is ScopedPermissionGrantRecord
        and record.caller_plugin_id == grant.caller_plugin_id
        and record.capability_name == grant.capability_name
        and record.risk_class is grant.risk_class
        and record.authority_scope_schema_id == grant.authority_scope_schema_id
        and record.authority_scope_digest == grant.authority_scope_digest
        and record.authority_scope == expectation.authority_scope
        and record.status is ScopedPermissionGrantStatus.ACTIVE
    )


def _sealed_worker_settings_match_binding(
    *,
    binding: SequentialAgentRunBinding,
    sealed: AgentRunSequentialWorkerSettings,
) -> bool:
    if (
        type(binding) is not SequentialAgentRunBinding
        or type(sealed) is not AgentRunSequentialWorkerSettings
    ):
        return False
    expected = sealed.payload
    bound = binding.payload
    return (
        expected["plugin_id"] == bound["agent_provider_plugin_id"]
        and expected["manifest_digest"] == bound["agent_manifest_digest"]
        and expected["revision"] == bound["agent_settings_revision"]
    )


def _sealed_authorities_match_binding(
    binding: SequentialAgentRunBinding,
    settings: AgentRunSequentialWorkerSettings | None,
    authority: _SequentialRunConsumptionAuthoritySnapshot | None,
) -> bool:
    if settings is None or authority is None:
        return settings is None and authority is None
    return (
        type(authority) is _SequentialRunConsumptionAuthoritySnapshot
        and _sealed_worker_settings_match_binding(binding=binding, sealed=settings)
        and authority.owner_thread_id == get_ident()
        and authority.binding_digest == binding.digest
        and authority.physical_resource_lock_id
        == binding.computer_binding["physical_resource_lock_id"]
        and (binding.payload["schema_id"] == "agent.run.sequential.binding.v2")
        == (authority.function_tool_consent is not None)
    )


def _current_plugin_settings_match_sealed(
    *,
    sealed: AgentRunSequentialWorkerSettings,
    current: PluginSettingsSnapshot | None,
) -> bool:
    if type(sealed) is not AgentRunSequentialWorkerSettings:
        return False
    expected = sealed.payload
    if expected["revision"] is None:
        return current is None and not expected["settings"]
    return (
        type(current) is PluginSettingsSnapshot
        and current.plugin_id == expected["plugin_id"]
        and current.plugin_version == expected["plugin_version"]
        and current.manifest_digest == expected["manifest_digest"]
        and current.revision == expected["revision"]
        and current.settings == expected["settings"]
    )


def _invalidate_challenge_if_worker_settings_changed_in_current_transaction(
    *,
    connection: Any = None,
    transactions: ScopedTransactionManager | None = None,
    storage: ConversationStorageSession,
    scope: TransactionScope,
    challenge_store: SequentialRunChallengeStore,
    challenge: SequentialRunSupervisedChallenge,
    sealed: AgentRunSequentialWorkerSettings | None,
    transitioned_at: str,
) -> SequentialRunSupervisedChallenge | None:
    if sealed is None:
        return None
    if connection is not None or transactions is not None:
        raise TypeError("Selected consumption cannot mix storage participants.")
    storage.require_participants(scope)
    settings = storage.settings
    current = settings.get(plugin_id=sealed.payload["plugin_id"])
    if _current_plugin_settings_match_sealed(sealed=sealed, current=current):
        return None
    invalidated = invalidate_sequential_run_challenge(
        challenge,
        invalidation_code=(SequentialRunSupervisedChallengeInvalidationCode.AGENT_BINDING_CHANGED),
        transitioned_at=transitioned_at,
    )
    persisted = challenge_store.compare_and_set(
        scope=scope,
        expected=challenge,
        replacement=invalidated,
    )
    if persisted != invalidated:
        raise ValueError("settings-drift invalidation write is inexact.")
    return persisted


def _invalidate_if_consumption_seal_changed_in_current_transaction(
    *,
    connection: Any = None,
    transactions: ScopedTransactionManager | None = None,
    storage: ConversationStorageSession,
    scope: TransactionScope,
    challenge_store: SequentialRunChallengeStore,
    challenge: SequentialRunSupervisedChallenge,
    settings: AgentRunSequentialWorkerSettings | None,
    authority: _SequentialRunConsumptionAuthoritySnapshot | None,
    transitioned_at: str,
) -> tuple[SequentialRunSupervisedChallenge | None, Exception | None]:
    invalidated = _invalidate_challenge_if_worker_settings_changed_in_current_transaction(
        connection=connection,
        transactions=transactions,
        storage=storage,
        scope=scope,
        challenge_store=challenge_store,
        challenge=challenge,
        sealed=settings,
        transitioned_at=transitioned_at,
    )
    if invalidated is not None:
        return invalidated, None
    return _invalidate_challenge_if_consumption_authority_changed_in_current_transaction(
        connection=connection,
        transactions=transactions,
        storage=storage,
        scope=scope,
        challenge_store=challenge_store,
        challenge=challenge,
        sealed=authority,
        transitioned_at=transitioned_at,
    )


def _invalidate_challenge_if_consumption_authority_changed_in_current_transaction(
    *,
    connection: Any = None,
    transactions: ScopedTransactionManager | None = None,
    storage: ConversationStorageSession,
    scope: TransactionScope,
    challenge_store: SequentialRunChallengeStore,
    challenge: SequentialRunSupervisedChallenge,
    sealed: _SequentialRunConsumptionAuthoritySnapshot | None,
    transitioned_at: str,
) -> tuple[SequentialRunSupervisedChallenge | None, Exception | None]:
    """Compare every sealed authority fact on the lifecycle write connection."""

    if sealed is None:
        return None, None
    if connection is not None or transactions is not None:
        raise TypeError("Selected consumption cannot mix storage participants.")
    storage.require_participants(scope)
    if sealed.owner_thread_id != get_ident():
        raise ValueError(_CONSUMPTION_AUTHORITY_UNAVAILABLE)
    drift_code = _consumption_authority_drift_in_current_transaction(
        connection=connection,
        storage=storage,
        sealed=sealed,
    )
    refusal = None
    if drift_code is None and sealed.function_tool_consent is not None:
        consent = _require_function_tool_consent(
            sealed.function_tool_consent,
            binding_digest=sealed.binding_digest,
            physical_resource_lock_id=sealed.physical_resource_lock_id,
        )
        validate_sequential_run_challenge_prepare_result(
            challenge,
            prepare_result=consent.prepare_result,
        )
        # This connection already owns the write slot. Profile, connection and
        # source reads therefore cannot race a competing local authority write.
        from branespace.app.services.agents.runs.function_tools.preparation.initial import (
            FunctionToolInitialConsentUnavailable,
            _require_current_in_writer,
        )
        from branespace.app.services.agents.sessions.runtime.function_tool_run_binding import (
            FunctionToolTurnBindingUnavailable,
        )

        try:
            _require_current_in_writer(
                consent,
                storage=storage,
                scope=scope,
                provider=sealed.storage_provider,
                now=datetime.fromisoformat(transitioned_at),
            )
            _require_unbound_turn_in_session(storage, consent)
        except (FunctionToolInitialConsentUnavailable, FunctionToolTurnBindingUnavailable) as error:
            refusal = error
            drift_code = SequentialRunSupervisedChallengeInvalidationCode.AGENT_BINDING_CHANGED
    if drift_code is None:
        return None, None
    invalidated = invalidate_sequential_run_challenge(
        challenge,
        invalidation_code=drift_code,
        transitioned_at=transitioned_at,
    )
    persisted = challenge_store.compare_and_set(
        scope=scope,
        expected=challenge,
        replacement=invalidated,
    )
    if persisted != invalidated:
        raise ValueError("authority-drift invalidation write is inexact.")
    return persisted, refusal


def _require_unbound_turn_in_session(storage, consent):
    from branespace.app.services.agents.sessions.runtime.function_tool_run_binding import (
        require_unbound_function_tool_turn,
    )

    storage.history.require_current(consent.computer._storage_history)
    return require_unbound_function_tool_turn(storage=storage, consent=consent)


def _consumption_authority_drift_in_current_transaction(
    *,
    connection: Any = None,
    storage: ConversationStorageSession,
    sealed: _SequentialRunConsumptionAuthoritySnapshot,
) -> SequentialRunSupervisedChallengeInvalidationCode | None:
    if connection is not None:
        raise TypeError("Selected consumption cannot mix storage participants.")
    storage.history.require_current(sealed.history)
    lifecycle_store, grant_store = (
        storage.lifecycle,
        storage.scoped_permissions,
    )
    lifecycles, statuses = _current_participant_facts(
        lifecycle_store,
        tuple(item.activation.plugin_id for item in sealed.participants),
    )
    for participant in sealed.participants:
        lifecycle = lifecycles.get(participant.activation.plugin_id)
        status = statuses.get(participant.activation.plugin_id)
        if lifecycle != participant.lifecycle or status != participant.status:
            return participant.invalidation_code
        if not _participant_is_exactly_active(
            activation=participant.activation,
            lifecycle=lifecycle,
            status=status,
        ):
            return participant.invalidation_code

    current_grants = _read_consumption_grants(
        grant_store,
        tuple(expected.record.to_grant() for expected in sealed.grants),
    )
    for expected, current in zip(sealed.grants, current_grants, strict=True):
        if current != expected.record:
            return expected.invalidation_code

    if sealed.physical_resource_lock_id in (
        storage.computer_quarantine.list_quarantining_physical_resource_lock_ids()
    ):
        return SequentialRunSupervisedChallengeInvalidationCode.COMPUTER_BINDING_CHANGED
    return None


def _read_consumption_grants(grant_store: AuthorityScopedPermissions, grants):
    """Read the complete authority set once at each existing consumption fence."""
    acquire = getattr(grant_store, "get_projection_set", None)
    if callable(acquire):
        records = acquire(grants=grants)
        if type(records) is not tuple or len(records) != len(grants):
            raise ValueError("Consumption grant projection set is incomplete.")
        return records
    return tuple(
        grant_store.get(
            caller_plugin_id=grant.caller_plugin_id,
            capability_name=grant.capability_name,
            risk_class=grant.risk_class,
            authority_scope_schema_id=grant.authority_scope_schema_id,
            authority_scope_digest=grant.authority_scope_digest,
        )
        for grant in grants
    )


def _require_function_tool_consent(value, *, binding_digest, physical_resource_lock_id):
    from branespace.app.services.agents.runs.function_tools.preparation.initial import (
        PreparedFunctionToolInitialConsent,
    )
    from branespace.kernel.domain.tools.agent.authority.initial_consent import (
        is_function_tool_variant,
    )

    if (
        type(value) is not PreparedFunctionToolInitialConsent
        or value.owner_thread != get_ident()
        or value.binding.digest != binding_digest
        or value.binding.payload["schema_id"] != "agent.run.sequential.binding.v2"
        or value.computer.physical_resource_lock_id != physical_resource_lock_id
        or not is_function_tool_variant(value.prepare_result.plan.payload, "plan")
    ):
        raise TypeError(_CONSUMPTION_AUTHORITY_UNAVAILABLE)
    return value


def _consume_initial_challenge_in_transaction(
    *,
    connection,
    transactions,
    scope,
    challenge_store,
    challenge,
    prepare_result,
    delegation,
    consumed_at,
    authority,
    storage: ConversationStorageSession,
):
    storage.require_participants(scope)
    consumed = consume_sequential_run_challenge(
        challenge,
        prepare_result=prepare_result,
        job_id=delegation.scope.job_id,
        run_id=delegation.scope.run_id,
        delegation_id=delegation.delegation_id,
        transitioned_at=consumed_at,
    )
    persisted = challenge_store.compare_and_set(
        scope=scope, expected=challenge, replacement=consumed
    )
    if persisted != consumed:
        raise ValueError("consumed challenge write is inexact.")
    if authority is not None and authority.function_tool_consent is not None:
        from branespace.app.services.agents.sessions.runtime.function_tool_run_binding import (
            bind_consumed_function_tool_turn,
        )

        consent = authority.function_tool_consent
        bind_consumed_function_tool_turn(
            storage=storage,
            expected_history=authority.history,
            scope=scope,
            consent=consent,
            challenge=consumed,
        )
    return consumed


def _require_initialization_turn_readback(*, challenge, authority, storage_phase):
    storage_phase.require(scope=None)
    if authority is not None and authority.function_tool_consent is not None:
        from branespace.app.services.agents.sessions.runtime.function_tool_run_binding import (
            read_bound_function_tool_turn_in_session,
        )

        if (
            storage_phase.owner.provider is not authority.storage_provider
            or storage_phase.owner.history != authority.history
        ):
            raise ValueError("initialization confirmation belongs to another owner")
        return read_bound_function_tool_turn_in_session(
            consent=authority.function_tool_consent,
            challenge=challenge,
            storage=storage_phase.session,
        )


def _strict_sequential_run_challenge_readback(
    *,
    expected: SequentialRunSupervisedChallenge,
    storage_phase: RunStoragePhase,
) -> SequentialRunSupervisedChallenge:
    storage_phase.require(scope=None)
    current = storage_phase.session.sequential_challenges.get(expected.challenge_id)
    if current != expected:
        raise ValueError("sequential Run challenge strict readback is inexact.")
    return current


def _seed_at_authoritative_consumption(
    seed: SequentialRunDelegationScopeSeed,
    *,
    consumed_at: str,
    lifetime_seconds: int,
) -> SequentialRunDelegationScopeSeed:
    consumed = datetime.strptime(consumed_at, "%Y-%m-%dT%H:%M:%SZ")
    expires = computer_delegation_deadline(consumed, lifetime_seconds)
    return replace(
        seed,
        consumed_at=consumed_at,
        expires_at=expires.strftime("%Y-%m-%dT%H:%M:%SZ"),
    )


def _scope_seed_matches_approved_challenge(
    *,
    seed: SequentialRunDelegationScopeSeed,
    challenge: SequentialRunSupervisedChallenge,
) -> bool:
    payload = challenge.payload
    approved_at = payload["approved_at"]
    if type(approved_at) is not str:
        return False
    return all(
        left == right
        for left, right in (
            (seed.challenge_id, payload["challenge_id"]),
            (seed.invocation_id, payload["invocation_id"]),
            (seed.command_origin, payload["command_origin"]),
            (seed.remote_channel, payload.get("remote_channel")),
            (seed.authority_scope, payload["authority_scope"]),
            (seed.agent_binding_digest, payload["agent_binding_digest"]),
            (seed.computer_binding_digest, payload["computer_binding_digest"]),
            (seed.physical_resource_lock_id, payload["physical_resource_lock_id"]),
            (seed.policy_digest, payload["policy_digest"]),
            (seed.limits_digest, payload["limits_digest"]),
            (seed.predicate_count, payload["predicate_count"]),
            (seed.plan_commitment, payload["plan_commitment"]),
            (seed.allowance_total, payload["computer_allowance"]),
            (seed.issued_at, payload["issued_at"]),
            (seed.approved_at, approved_at),
        )
    )


def _scope_seed_matches_computer_profile(
    *,
    seed: SequentialRunDelegationScopeSeed,
    policy: SequentialRunComputerPolicy,
    limits: SequentialRunComputerLimits,
) -> bool:
    try:
        exact_policy = policy.payload
        consumed_at = datetime.fromisoformat(seed.consumed_at.replace("Z", "+00:00"))
        expires_at = datetime.fromisoformat(seed.expires_at.replace("Z", "+00:00"))
        presenter_pair = (
            exact_policy["presenter_id"],
            exact_policy["approval_method"],
        )
        if seed.command_origin == "local.cli":
            expected_presenter_pair = (
                SEQUENTIAL_RUN_COMPUTER_CLI_PRESENTER_ID,
                SEQUENTIAL_RUN_COMPUTER_CLI_APPROVAL_METHOD,
            )
            if presenter_pair != expected_presenter_pair:
                return False
        return (
            seed.command_origin in tuple(exact_policy["allowed_origins"])
            and seed.policy_digest == policy.digest
            and seed.limits_digest == limits.digest
            and exact_policy["limits_digest"] == limits.digest
            and seed.predicate_count == exact_policy["predicate_count"]
            and seed.allowance_total == exact_policy["computer_allowance"]
            and int((expires_at - consumed_at).total_seconds())
            == exact_policy["delegation_lifetime_seconds"]
        )
    except Exception:
        return False


__all__: tuple[str, ...] = ()
