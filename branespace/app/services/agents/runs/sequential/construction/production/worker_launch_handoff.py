"""Two-phase selected-v2 worker-launch publication custody."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from threading import get_ident

from branespace.app.runtime.agent_worker.recipe import (
    AgentRunSequentialWorkerLaunchRecipe,
)
from branespace.app.services.agents.runs.sequential.callbacks.computer.execution.resource_profile import (
    SequentialRunComputerResourcePreparation,
)
from branespace.app.services.agents.runs.sequential.callbacks.model.contracts import (
    SequentialBoundModelEffectCustody,
)
from branespace.app.services.agents.runs.sequential.construction.preparation.preflight import (
    _SequentialResponseConstructionPreflightEvidence,
)
from branespace.app.services.agents.runs.sequential.execution.currentness.computer import (
    SequentialComputerCurrentnessProof,
)
from branespace.app.services.agents.runs.sequential.preparation.initial.currentness import (
    _SequentialAgentSettingsCurrentnessCustody,
)
from branespace.app.services.agents.runs.sequential.preparation.session.initialization import (
    InitializedSequentialAgentSessionClaim,
    InitializedSequentialAgentSessionCustody,
)
from branespace.app.services.extensions.runtime import (
    MountedPluginRuntime,
    PluginRuntimeLoadingResult,
    PluginRuntimeOperationScope,
)
from branespace.kernel.domain.agents.construction.sequential_response_construction_challenge_states import (
    SequentialRunResponseConstructionSupervisedChallenge,
)
from branespace.kernel.domain.agents.runs.agent_run_contracts import (
    AgentRunInitiator,
    AgentRunRequest,
)
from branespace.kernel.domain.agents.sequential.computer.sequential_computer_executions import (
    SequentialRunComputerLimits,
    SequentialRunComputerPolicy,
)
from branespace.kernel.domain.agents.sequential.contracts.sequential_session_metadata import (
    SequentialAgentRunAuthorityScope,
    SequentialAgentRunBinding,
)
from branespace.kernel.domain.agents.sequential.contracts.sequential_worker_contracts import (
    AgentRunSequentialComputerPlan,
    AgentRunSequentialWorkerSettings,
)


@dataclass(frozen=True, slots=True)
class _SequentialRunResponseConstructionPlanSeal:
    """Token-free commitment facts authenticated before the old packet is cleared."""

    plan_commitment: str
    fingerprint: str
    display_digest: str


@dataclass(frozen=True, slots=True, repr=False)
class _SequentialRunResponseConstructionWorkerLaunchComposition:
    """Exact live facts whose Run request survives only until launch handoff."""

    app_home: Path
    source_roots: tuple[Path, ...]
    mounted_runtime: MountedPluginRuntime = field(repr=False)
    mounted_loading_result: PluginRuntimeLoadingResult = field(repr=False)
    runtime_scope: PluginRuntimeOperationScope = field(repr=False)
    initiator: AgentRunInitiator = field(repr=False)
    binding: SequentialAgentRunBinding = field(repr=False)
    authority_scope: SequentialAgentRunAuthorityScope = field(repr=False)
    preflight: _SequentialResponseConstructionPreflightEvidence = field(repr=False)
    request: AgentRunRequest = field(repr=False)
    worker_settings: AgentRunSequentialWorkerSettings = field(repr=False)
    computer_plan: AgentRunSequentialComputerPlan = field(repr=False)
    worker_recipe: AgentRunSequentialWorkerLaunchRecipe = field(repr=False)
    computer: SequentialRunComputerResourcePreparation = field(repr=False)
    computer_binding: object = field(repr=False)
    computer_policy: SequentialRunComputerPolicy = field(repr=False)
    computer_limits: SequentialRunComputerLimits = field(repr=False)
    settings_currentness: _SequentialAgentSettingsCurrentnessCustody = field(repr=False)
    model: SequentialBoundModelEffectCustody = field(repr=False)
    computer_currentness: SequentialComputerCurrentnessProof = field(repr=False)
    consumed_challenge: SequentialRunResponseConstructionSupervisedChallenge = field(repr=False)
    plan_seal: _SequentialRunResponseConstructionPlanSeal = field(repr=False)


def _attach_session_tail_cleanup_attempt(source: object, *, cleanup: object) -> bool:
    """Attach the still-registry-rooted initializer backstop before return."""

    try:
        from branespace.app.services.agents.runs.sequential.construction.session.cleanup import (
            SequentialRunResponseConstructionSessionCleanupCustody,
        )
        from branespace.app.services.agents.runs.sequential.construction.session.consumed_live import (
            SequentialRunResponseConstructionConsumedLiveCustody,
        )

        if (
            type(source) is not SequentialRunResponseConstructionConsumedLiveCustody
            or type(cleanup) is not SequentialRunResponseConstructionSessionCleanupCustody
            or get_ident() != source._owner_thread_id
        ):
            return False
        with cleanup._lock:
            exact_cleanup = (
                not cleanup._settled
                and cleanup._live is source
                and cleanup._currentness is not None
                and cleanup._registry_owned
                and cleanup._transition is not None
            )
        if not exact_cleanup:
            return False
        with source._lock:
            if source._state != "ready":
                return False
            if source._session_tail_cleanup_backstop is None:
                source._session_tail_cleanup_backstop = cleanup
                return True
            return source._session_tail_cleanup_backstop is cleanup
    except BaseException:
        return False


def _launch_publication_attempt(source: object, *, destination: object) -> bool:
    """Bind, deposit, and publish into the caller-retained production owner."""

    try:
        from branespace.app.services.agents.runs.sequential.construction.session.cleanup import (
            SequentialRunResponseConstructionSessionCleanupCustody,
        )
        from branespace.app.services.agents.runs.sequential.construction.session.consumed_live import (
            SequentialRunResponseConstructionConsumedLiveCustody,
        )

        from .launch_owner import (
            _SequentialResponseConstructionProductionLaunchOwner,
        )

        if (
            type(source) is not SequentialRunResponseConstructionConsumedLiveCustody
            or type(destination) is not _SequentialResponseConstructionProductionLaunchOwner
            or get_ident() != source._owner_thread_id
        ):
            return False
        with source._lock:
            existing = source._launch_destination
            if existing is None:
                if source._state != "ready":
                    return False
                cleanup = source._session_tail_cleanup_backstop
                if type(cleanup) is not SequentialRunResponseConstructionSessionCleanupCustody:
                    return False
                source._launch_destination = destination
                source._state = "launch_bound"
            elif existing is not destination or source._state in {"launched", "revoked"}:
                return False
            launch = source._launch
            session_source = source._session
            memory = source._memory
        if (
            type(launch) is not _SequentialRunResponseConstructionWorkerLaunchComposition
            or type(session_source) is not InitializedSequentialAgentSessionCustody
        ):
            return False
        destination._bind_consumed_live_worker_launch(source=source)
        session_source._deposit_response_construction_worker_launch_claim(
            destination=source,
        )
        with source._lock:
            session_claim = source._session_claim
        if type(session_claim) is not InitializedSequentialAgentSessionClaim:
            return False
        destination._deposit_consumed_live_worker_launch(
            source=source,
            launch=launch,
            session=session_claim,
            memory=memory,
        )
        destination._publish_consumed_live_worker_launch(source=source)
        with source._lock:
            if source._launch_destination is not destination:
                return False
            source._state = "launch_published"
        return True
    except BaseException:
        return False


def _session_claim_deposit_attempt(
    destination: object,
    *,
    claim: object,
    source: object,
) -> bool:
    """Accept the generic session claim before its source may disarm."""

    try:
        from branespace.app.services.agents.runs.sequential.construction.session.consumed_live import (
            SequentialRunResponseConstructionConsumedLiveCustody,
        )

        if (
            type(destination) is not SequentialRunResponseConstructionConsumedLiveCustody
            or type(claim) is not InitializedSequentialAgentSessionClaim
            or type(source) is not InitializedSequentialAgentSessionCustody
            or get_ident() != destination._owner_thread_id
        ):
            return False
        with destination._lock:
            launch = destination._launch
            if (
                destination._launch_destination is None
                or destination._state in {"launched", "revoked"}
                or destination._session is not source
                or type(launch) is not _SequentialRunResponseConstructionWorkerLaunchComposition
            ):
                return False
            challenge = launch.consumed_challenge
            if (
                claim.job.id != challenge.payload["job_id"]
                or claim.run.id != challenge.payload["run_id"]
                or claim.delegation.delegation_id != challenge.payload["delegation_id"]
                or claim.binding is not launch.binding
                or claim.authority_scope is not launch.authority_scope
            ):
                return False
            if destination._session_claim is None:
                destination._session_claim = claim
                return True
            return destination._session_claim is claim
    except BaseException:
        return False


def _deposit_response_construction_worker_launch_claim_from_session(
    source: object,
    *,
    destination: object,
) -> None:
    """Deposit a selected-v2 claim before the generic session source disarms."""

    deposited = False
    try:
        from branespace.app.services.agents.runs.sequential.construction.session.consumed_live import (
            SequentialRunResponseConstructionConsumedLiveCustody,
        )
        from branespace.app.services.agents.runs.sequential.preparation.session.initialization import (
            _SESSION_CLAIM_GUARD,
        )

        if (
            type(source) is InitializedSequentialAgentSessionCustody
            and type(destination) is SequentialRunResponseConstructionConsumedLiveCustody
        ):
            source._require_thread()
            retained = source._claimed
            if retained is False:
                claim = InitializedSequentialAgentSessionClaim(
                    _guard=_SESSION_CLAIM_GUARD,
                    storage_provider=source._storage_provider,
                    expected_history=source._history,
                    job=source._job,
                    run=source._run,
                    delegation=source._delegation,
                    binding=source._binding,
                    authority_scope=source._authority_scope,
                )
                source._claimed = (destination, claim)
            elif (
                type(retained) is tuple
                and len(retained) == 2
                and retained[0] is destination
                and type(retained[1]) is InitializedSequentialAgentSessionClaim
            ):
                claim = retained[1]
            else:
                raise RuntimeError
            destination._deposit_initialized_session_claim(claim=claim, source=source)
            deposited = True
    except BaseException:
        deposited = False
    del source, destination
    if not deposited:
        raise RuntimeError("initialized sequential agent session is unavailable.") from None


def _acknowledge_response_construction_worker_launch_from_session(
    source: object,
    *,
    destination: object,
) -> None:
    """Clear the generic source only after its exact selected-v2 destination owns it."""

    acknowledged = False
    try:
        from branespace.app.services.agents.runs.sequential.construction.session.consumed_live import (
            SequentialRunResponseConstructionConsumedLiveCustody,
        )

        if (
            type(source) is InitializedSequentialAgentSessionCustody
            and type(destination) is SequentialRunResponseConstructionConsumedLiveCustody
        ):
            source._require_thread()
            retained = source._claimed
            if retained is True:
                with destination._lock:
                    acknowledged = (
                        destination._session is source and destination._destination_verified
                    )
            elif (
                type(retained) is tuple
                and len(retained) == 2
                and retained[0] is destination
                and type(retained[1]) is InitializedSequentialAgentSessionClaim
            ):
                with destination._lock:
                    exact = (
                        destination._session is source
                        and destination._session_claim is retained[1]
                        and destination._destination_verified
                    )
                if exact:
                    source._job = None
                    source._run = None
                    source._delegation = None
                    source._binding = None
                    source._authority_scope = None
                    source._claimed = True
                    acknowledged = True
    except BaseException:
        acknowledged = False
    del source, destination
    if not acknowledged:
        raise RuntimeError("initialized sequential agent session is unavailable.") from None


def _destination_acknowledgement_attempt(source: object, *, destination: object) -> bool:
    """Disarm the source only after the caller-retained destination claims."""

    try:
        from branespace.app.services.agents.runs.sequential.construction.session.consumed_live import (
            SequentialRunResponseConstructionConsumedLiveCustody,
        )

        from .launch_owner import (
            _require_exact_consumed_live_launch_destination,
            _SequentialResponseConstructionProductionLaunchOwner,
        )

        if (
            type(source) is not SequentialRunResponseConstructionConsumedLiveCustody
            or type(destination) is not _SequentialResponseConstructionProductionLaunchOwner
            or get_ident() != source._owner_thread_id
        ):
            return False
        with source._lock:
            if source._state == "launched":
                return source._launch_destination is destination
            if source._launch_destination is not destination:
                return False
            launch = source._launch
            session_source = source._session
            session_claim = source._session_claim
            memory = source._memory
            cleanup = source._session_tail_cleanup_backstop
            destination_verified = source._destination_verified
            session_acknowledged = source._session_source_acknowledged
            cleanup_acknowledged = source._tail_cleanup_acknowledged
        if not destination_verified:
            _require_exact_consumed_live_launch_destination(
                destination,
                source=source,
                launch=launch,
                session=session_claim,
                memory=memory,
            )
            with source._lock:
                source._destination_verified = True
        if not session_acknowledged:
            session_source._acknowledge_response_construction_worker_launch(
                destination=source,
            )
            with source._lock:
                source._session_source_acknowledged = True
        if not cleanup_acknowledged:
            cleanup._complete_initialized_handoff()
            with source._lock:
                source._tail_cleanup_acknowledged = True
        with source._lock:
            if source._launch_destination is not destination:
                return False
            source._launch = None
            source._session = None
            source._session_claim = None
            source._memory = None
            source._identity = None
            source._session_tail_cleanup_backstop = None
            source._state = "launched"
        return True
    except BaseException:
        return False


__all__: tuple[str, ...] = ()
