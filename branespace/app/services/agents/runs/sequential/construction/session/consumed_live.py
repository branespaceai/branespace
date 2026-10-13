"""Token-free live custody after an exact ADR-125 v2 consumed readback."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from threading import RLock, get_ident
from typing import NoReturn

from branespace.app.services.agents.runs.sequential.construction.initial.challenge_memory import (
    _revoke_initial_computer_or_quarantine_evidence_attempt,
)
from branespace.app.services.agents.runs.sequential.construction.initial.currentness import (
    SequentialRunResponseConstructionInitialCurrentnessCustody,
    _SequentialResponseConstructionLiveComposition,
)
from branespace.app.services.agents.runs.sequential.construction.initial.memory_owner import (
    SequentialResponseConstructionBoundMemoryRunCustody,
)
from branespace.app.services.agents.runs.sequential.construction.preparation.preflight import (
    _SequentialResponseConstructionPreflightEvidence,
)
from branespace.app.services.agents.runs.sequential.construction.production.worker_launch_handoff import (
    _attach_session_tail_cleanup_attempt,
    _destination_acknowledgement_attempt,
    _launch_publication_attempt,
    _SequentialRunResponseConstructionPlanSeal,
    _SequentialRunResponseConstructionWorkerLaunchComposition,
    _session_claim_deposit_attempt,
)
from branespace.app.services.agents.runs.sequential.inspection.selected import (
    SelectedSequentialInspectionReader,
)
from branespace.app.services.agents.runs.sequential.preparation.session.initialization import (
    InitializedSequentialAgentSessionClaim,
    InitializedSequentialAgentSessionCustody,
)
from branespace.kernel.domain.agents.construction.sequential_response_construction_challenge_custody import (
    SequentialRunResponseConstructionConsumedChallengeClaim,
)
from branespace.kernel.domain.agents.construction.sequential_response_construction_challenge_states import (
    SequentialRunResponseConstructionSupervisedChallenge,
    validate_sequential_run_response_construction_challenge_prepare_result,
)
from branespace.kernel.domain.agents.sequential.admission.sequential_run_challenges import (
    SequentialRunSupervisedChallengeState,
)
from branespace.kernel.domain.agents.sequential.contracts.sequential_session_metadata import (
    SequentialAgentRunAuthorityScope,
    SequentialAgentRunBinding,
)
from branespace.kernel.domain.agents.sequential.contracts.sequential_worker_contracts import (
    AgentRunSequentialComputerPlan,
)

_CONSUMED_LIVE_GUARD = object()
_LIVE_UNAVAILABLE = "selected v2 consumed live Run custody is unavailable."


@dataclass(frozen=True, slots=True, repr=False)
class _SequentialRunResponseConstructionOperationFacts:
    inspection_reader: object = field(repr=False)
    app_home: Path
    preflight: _SequentialResponseConstructionPreflightEvidence = field(repr=False)
    binding: SequentialAgentRunBinding = field(repr=False)
    authority_scope: SequentialAgentRunAuthorityScope = field(repr=False)
    consumed_challenge: SequentialRunResponseConstructionSupervisedChallenge = field(repr=False)
    plan_seal: _SequentialRunResponseConstructionPlanSeal = field(repr=False)


@dataclass(frozen=True, slots=True, repr=False, init=False)
class _SequentialRunResponseConstructionConsumedLiveIdentityFacts:
    challenge_id: str
    invocation_id: str
    job_id: str
    run_id: str
    delegation_id: str
    memory_mode: str
    command_origin: str

    def __init__(self, *, _guard: object, **values: str) -> None:
        names = (
            "challenge_id",
            "invocation_id",
            "job_id",
            "run_id",
            "delegation_id",
            "memory_mode",
            "command_origin",
        )
        if (
            _guard is not _CONSUMED_LIVE_GUARD
            or set(values) != set(names)
            or any(type(values[name]) is not str or not values[name] for name in names)
            or values["memory_mode"] not in {"disabled", "bound"}
            or values["command_origin"] not in {"local.cli", "local.http"}
        ):
            del _guard, values
            raise TypeError(_LIVE_UNAVAILABLE) from None
        for name in names:
            object.__setattr__(self, name, values[name])

    def __copy__(self) -> NoReturn:
        del self
        raise TypeError(_LIVE_UNAVAILABLE) from None

    def __deepcopy__(self, _memo: object) -> NoReturn:
        del self, _memo
        raise TypeError(_LIVE_UNAVAILABLE) from None

    def __reduce__(self) -> NoReturn:
        del self
        raise TypeError(_LIVE_UNAVAILABLE) from None

    def __reduce_ex__(self, _protocol: int) -> NoReturn:
        del self, _protocol
        raise TypeError(_LIVE_UNAVAILABLE) from None


class _SequentialRunResponseConstructionOperationSeal:
    """Opaque one-use authority for post-worker response construction."""

    __slots__ = ("_claimed", "_facts", "_lock", "_owner_thread_id")

    def __init__(
        self,
        *,
        _guard: object,
        facts: _SequentialRunResponseConstructionOperationFacts,
    ) -> None:
        if (
            _guard is not _CONSUMED_LIVE_GUARD
            or type(facts) is not _SequentialRunResponseConstructionOperationFacts
        ):
            del _guard, facts
            raise TypeError(_LIVE_UNAVAILABLE) from None
        self._facts = facts
        self._owner_thread_id = get_ident()
        self._lock = RLock()
        self._claimed = False

    def _claim_for_operation_adapter(
        self,
    ) -> _SequentialRunResponseConstructionOperationFacts:
        claimed = _operation_adapter_claim_attempt(self)
        del self
        if claimed is None:
            raise RuntimeError(_LIVE_UNAVAILABLE) from None
        return claimed

    def __copy__(self) -> NoReturn:
        del self
        raise TypeError(_LIVE_UNAVAILABLE) from None

    def __deepcopy__(self, _memo: object) -> NoReturn:
        del self, _memo
        raise TypeError(_LIVE_UNAVAILABLE) from None

    def __reduce__(self) -> NoReturn:
        del self
        raise TypeError(_LIVE_UNAVAILABLE) from None

    def __reduce_ex__(self, _protocol: int) -> NoReturn:
        del self, _protocol
        raise TypeError(_LIVE_UNAVAILABLE) from None

    def __repr__(self) -> str:
        return "<selected v2 response-construction operation seal token=redacted>"


class SequentialRunResponseConstructionConsumedLiveCustody:
    """Creator-thread one-use launch and post-worker operation custody."""

    __slots__ = (
        "_computer_cleanup_complete",
        "_destination_verified",
        "_launch",
        "_launch_destination",
        "_identity",
        "_lock",
        "_memory",
        "_memory_cleanup_complete",
        "_operation",
        "_owner_thread_id",
        "_resource_quarantined",
        "_session",
        "_session_claim",
        "_session_initialization_ack_seal",
        "_session_source_acknowledged",
        "_session_tail_cleanup_backstop",
        "_state",
        "_tail_cleanup_acknowledged",
    )

    def __init__(
        self,
        *,
        _guard: object,
        launch: _SequentialRunResponseConstructionWorkerLaunchComposition,
        identity: _SequentialRunResponseConstructionConsumedLiveIdentityFacts,
        operation: _SequentialRunResponseConstructionOperationSeal,
        session: InitializedSequentialAgentSessionCustody,
        memory: SequentialResponseConstructionBoundMemoryRunCustody | None,
    ) -> None:
        if (
            _guard is not _CONSUMED_LIVE_GUARD
            or type(launch) is not _SequentialRunResponseConstructionWorkerLaunchComposition
            or type(identity) is not _SequentialRunResponseConstructionConsumedLiveIdentityFacts
            or type(operation) is not _SequentialRunResponseConstructionOperationSeal
            or type(session) is not InitializedSequentialAgentSessionCustody
            or (
                memory is not None
                and type(memory) is not SequentialResponseConstructionBoundMemoryRunCustody
            )
        ):
            del _guard, launch, identity, operation, session, memory
            raise TypeError(_LIVE_UNAVAILABLE) from None
        challenge = launch.consumed_challenge
        if (
            identity.challenge_id != challenge.challenge_id
            or identity.invocation_id != challenge.payload["invocation_id"]
            or identity.job_id != challenge.payload["job_id"]
            or identity.run_id != challenge.payload["run_id"]
            or identity.delegation_id != challenge.payload["delegation_id"]
            or identity.memory_mode != launch.binding.payload["memory_mode"]
            or identity.command_origin != challenge.payload["command_origin"]
        ):
            del _guard, launch, identity, operation, session, memory, challenge
            raise TypeError(_LIVE_UNAVAILABLE) from None
        self._launch = launch
        self._launch_destination = None
        self._identity = identity
        self._operation = operation
        self._resource_quarantined = False
        self._session = session
        self._session_claim = None
        self._session_initialization_ack_seal = None
        self._session_source_acknowledged = False
        self._session_tail_cleanup_backstop = None
        self._tail_cleanup_acknowledged = False
        self._destination_verified = False
        self._memory = memory
        self._computer_cleanup_complete = False
        self._memory_cleanup_complete = memory is None
        self._owner_thread_id = get_ident()
        self._lock = RLock()
        self._state = "ready"

    def _claim_identity_facts(
        self,
    ) -> _SequentialRunResponseConstructionConsumedLiveIdentityFacts:
        claimed = _identity_claim_attempt(self)
        del self
        if claimed is None:
            raise RuntimeError(_LIVE_UNAVAILABLE) from None
        return claimed

    def _require_command_origin_for_production_owner(self, *, expected: str) -> None:
        if not _command_origin_attempt(self, expected=expected):
            del self, expected
            raise RuntimeError(_LIVE_UNAVAILABLE) from None

    def _claim_for_worker_launch(
        self,
        *,
        destination: object,
    ) -> None:
        published = _launch_publication_attempt(self, destination=destination)
        del self, destination
        if not published:
            raise RuntimeError(_LIVE_UNAVAILABLE) from None

    def _attach_session_tail_cleanup_backstop(self, cleanup: object) -> None:
        attached = _attach_session_tail_cleanup_attempt(self, cleanup=cleanup)
        del self, cleanup
        if not attached:
            raise RuntimeError(_LIVE_UNAVAILABLE) from None

    def _deposit_initialized_session_claim(
        self,
        *,
        claim: InitializedSequentialAgentSessionClaim,
        source: InitializedSequentialAgentSessionCustody,
    ) -> None:
        deposited = _session_claim_deposit_attempt(self, claim=claim, source=source)
        del self, claim, source
        if not deposited:
            raise RuntimeError(_LIVE_UNAVAILABLE) from None

    def _acknowledge_destination(self, destination: object) -> None:
        acknowledged = _destination_acknowledgement_attempt(self, destination=destination)
        del self, destination
        if not acknowledged:
            raise RuntimeError(_LIVE_UNAVAILABLE) from None

    def _claim_for_response_construction(
        self,
    ) -> _SequentialRunResponseConstructionOperationSeal:
        claimed = _operation_claim_attempt(self)
        del self
        if claimed is None:
            raise RuntimeError(_LIVE_UNAVAILABLE) from None
        return claimed

    def _revoke_after_execution(self) -> None:
        failed = _revoke_attempt(self)
        del self
        if failed:
            raise RuntimeError(_LIVE_UNAVAILABLE) from None

    def _revoke_for_live_challenge_registry(self) -> None:
        failed = _revoke_attempt(self, require_owner_thread=False)
        del self
        if failed:
            raise RuntimeError(_LIVE_UNAVAILABLE) from None

    def __copy__(self) -> NoReturn:
        del self
        raise TypeError(_LIVE_UNAVAILABLE) from None

    def __deepcopy__(self, _memo: object) -> NoReturn:
        del self, _memo
        raise TypeError(_LIVE_UNAVAILABLE) from None

    def __reduce__(self) -> NoReturn:
        del self
        raise TypeError(_LIVE_UNAVAILABLE) from None

    def __reduce_ex__(self, _protocol: int) -> NoReturn:
        del self, _protocol
        raise TypeError(_LIVE_UNAVAILABLE) from None

    def __repr__(self) -> str:
        return "<selected v2 consumed live Run custody token=redacted>"


def _transfer_consumed_live_attempt(
    currentness: object,
    **values: object,
) -> SequentialRunResponseConstructionConsumedLiveCustody | None:
    try:
        consumed_claim = values["consumed_claim"]
        session = values["session"]
        memory = values["memory"]
        if (
            type(currentness) is not SequentialRunResponseConstructionInitialCurrentnessCustody
            or type(consumed_claim) is not SequentialRunResponseConstructionConsumedChallengeClaim
            or type(session) is not InitializedSequentialAgentSessionCustody
        ):
            return None
        with currentness._lock:
            composition = currentness._composition
            if (
                currentness._state != "ready"
                or currentness._prepared_owner_claimed != "approved"
                or type(composition) is not _SequentialResponseConstructionLiveComposition
                or consumed_claim.prepare_result is not composition.prepare_result
            ):
                return None
            challenge = consumed_claim.challenge
            if (
                type(challenge) is not SequentialRunResponseConstructionSupervisedChallenge
                or challenge.state is not SequentialRunSupervisedChallengeState.CONSUMED
            ):
                return None
            validate_sequential_run_response_construction_challenge_prepare_result(
                challenge,
                prepare_result=composition.prepare_result,
            )
            session._require_exact_consumed_response_construction_challenge(
                challenge=challenge,
                binding=composition.binding,
                authority_scope=composition.authority_scope,
            )
            if composition.binding.payload["memory_mode"] == "disabled":
                if memory is not None:
                    return None
            elif type(memory) is SequentialResponseConstructionBoundMemoryRunCustody:
                memory._require_exact_consumed_live_correlation(
                    challenge=challenge,
                    binding=composition.binding,
                    authority_scope=composition.authority_scope,
                )
            else:
                return None
            prepared = composition.prepare_result
            plan_seal = _SequentialRunResponseConstructionPlanSeal(
                plan_commitment=prepared.plan_commitment,
                fingerprint=prepared.fingerprint,
                display_digest=challenge.payload["response_construction_display_digest"],
            )
            worker_plan = AgentRunSequentialComputerPlan(
                {
                    **composition.computer_plan.payload,
                    "delegation_expires_at": session._delegation_expires_at_for_worker_plan(),
                }
            )
            launch = _SequentialRunResponseConstructionWorkerLaunchComposition(
                app_home=composition.app_home,
                source_roots=composition.source_roots,
                mounted_runtime=composition.mounted_runtime,
                mounted_loading_result=currentness._mounted_loading_result,
                runtime_scope=composition.runtime_scope,
                initiator=composition.initiator,
                binding=composition.binding,
                authority_scope=composition.authority_scope,
                preflight=composition.preflight,
                request=composition.request,
                worker_settings=composition.worker_settings,
                computer_plan=worker_plan,
                worker_recipe=composition.worker_recipe,
                computer=composition.computer,
                computer_binding=composition.computer_binding,
                computer_policy=composition.computer_policy,
                computer_limits=composition.computer_limits,
                settings_currentness=composition.settings_currentness,
                model=composition.model,
                computer_currentness=composition.computer_currentness,
                consumed_challenge=challenge,
                plan_seal=plan_seal,
            )
            operation_facts = _SequentialRunResponseConstructionOperationFacts(
                inspection_reader=SelectedSequentialInspectionReader(
                    storage_provider=session._storage_provider, expected_history=session._history
                ),
                app_home=composition.app_home,
                preflight=composition.preflight,
                binding=composition.binding,
                authority_scope=composition.authority_scope,
                consumed_challenge=challenge,
                plan_seal=plan_seal,
            )
            operation = _SequentialRunResponseConstructionOperationSeal(
                _guard=_CONSUMED_LIVE_GUARD,
                facts=operation_facts,
            )
            identity = _SequentialRunResponseConstructionConsumedLiveIdentityFacts(
                _guard=_CONSUMED_LIVE_GUARD,
                challenge_id=challenge.challenge_id,
                invocation_id=challenge.payload["invocation_id"],
                job_id=challenge.payload["job_id"],
                run_id=challenge.payload["run_id"],
                delegation_id=challenge.payload["delegation_id"],
                memory_mode=composition.binding.payload["memory_mode"],
                command_origin=challenge.payload["command_origin"],
            )
            transferred = SequentialRunResponseConstructionConsumedLiveCustody(
                _guard=_CONSUMED_LIVE_GUARD,
                launch=launch,
                identity=identity,
                operation=operation,
                session=session,
                memory=memory,  # type: ignore[arg-type]
            )
            currentness._transferred_cleanup_delegate = transferred
            currentness._state = "transferred"
            if memory is not None:
                memory._detach_initial_registry_cleanup_delegate_after_live_transfer()
            currentness._composition = None
            currentness._mounted_loading_result = None
            return transferred
    except BaseException:
        return None


def _identity_claim_attempt(
    owner: object,
) -> _SequentialRunResponseConstructionConsumedLiveIdentityFacts | None:
    try:
        if type(owner) is not SequentialRunResponseConstructionConsumedLiveCustody:
            return None
        with owner._lock:
            if get_ident() != owner._owner_thread_id or owner._state != "ready":
                return None
            identity = owner._identity
            if type(identity) is not _SequentialRunResponseConstructionConsumedLiveIdentityFacts:
                return None
            owner._identity = None
            return identity
    except Exception:
        return None


def _command_origin_attempt(owner: object, *, expected: object) -> bool:
    try:
        if type(owner) is not SequentialRunResponseConstructionConsumedLiveCustody:
            return False
        with owner._lock:
            launch = owner._launch
            return (
                get_ident() == owner._owner_thread_id
                and owner._state == "ready"
                and type(expected) is str
                and expected in {"local.cli", "local.http"}
                and launch.consumed_challenge.payload["command_origin"] == expected
            )
    except Exception:
        return False


def _operation_claim_attempt(
    owner: object,
) -> _SequentialRunResponseConstructionOperationSeal | None:
    try:
        if type(owner) is not SequentialRunResponseConstructionConsumedLiveCustody:
            return None
        with owner._lock:
            if get_ident() != owner._owner_thread_id or owner._state != "launched":
                return None
            operation = owner._operation
            if type(operation) is not _SequentialRunResponseConstructionOperationSeal:
                return None
            owner._launch = None
            owner._launch_destination = None
            owner._session = None
            owner._session_claim = None
            owner._memory = None
            owner._identity = None
            owner._operation = None
            owner._session_tail_cleanup_backstop = None
            owner._state = "revoked"
            return operation
    except Exception:
        return None


def _operation_adapter_claim_attempt(
    seal: object,
) -> _SequentialRunResponseConstructionOperationFacts | None:
    try:
        if type(seal) is not _SequentialRunResponseConstructionOperationSeal:
            return None
        with seal._lock:
            if get_ident() != seal._owner_thread_id or seal._claimed:
                return None
            facts = seal._facts
            if type(facts) is not _SequentialRunResponseConstructionOperationFacts:
                return None
            seal._facts = None
            seal._claimed = True
            return facts
    except Exception:
        return None


def _detach_transferred_consumed_live_cleanup_delegate(
    *,
    currentness: SequentialRunResponseConstructionInitialCurrentnessCustody,
    live_custody: SequentialRunResponseConstructionConsumedLiveCustody,
) -> None:
    detached = False
    try:
        if (
            type(currentness) is SequentialRunResponseConstructionInitialCurrentnessCustody
            and type(live_custody) is SequentialRunResponseConstructionConsumedLiveCustody
        ):
            with currentness._lock:
                if (
                    get_ident() == currentness._owner_thread_id
                    and currentness._state == "transferred"
                    and currentness._transferred_cleanup_delegate is live_custody
                ):
                    currentness._transferred_cleanup_delegate = None
                    detached = True
    except Exception:
        detached = False
    del currentness, live_custody
    if not detached:
        raise RuntimeError(_LIVE_UNAVAILABLE) from None


def _revoke_attempt(owner: object, *, require_owner_thread: bool = True) -> bool:
    try:
        if type(owner) is not SequentialRunResponseConstructionConsumedLiveCustody:
            return True
        with owner._lock:
            if require_owner_thread and get_ident() != owner._owner_thread_id:
                return True
            if owner._state == "revoked":
                return False
            if owner._launch_destination is not None and owner._state != "launched":
                return True
            if owner._state in {"launched", "operation_claimed"}:
                owner._launch = None
                owner._launch_destination = None
                owner._session = None
                owner._session_claim = None
                owner._memory = None
                owner._identity = None
                owner._operation = None
                owner._session_tail_cleanup_backstop = None
                owner._state = "revoked"
                return False
            if owner._state not in {"ready", "cleanup_pending"}:
                return True
            launch = owner._launch
            memory = owner._memory
            owner._state = "revoking"
        return _cleanup_unlaunched_attempt(
            owner,
            launch=launch,
            memory=memory,
            registry_safe=not require_owner_thread,
        )
    except BaseException:
        try:
            if type(owner) is SequentialRunResponseConstructionConsumedLiveCustody:
                with owner._lock:
                    if owner._state == "revoking":
                        owner._state = "cleanup_pending"
        except BaseException:
            pass
        return True


def _cleanup_unlaunched_attempt(
    owner: SequentialRunResponseConstructionConsumedLiveCustody,
    *,
    launch: _SequentialRunResponseConstructionWorkerLaunchComposition,
    memory: SequentialResponseConstructionBoundMemoryRunCustody | None,
    registry_safe: bool = False,
) -> bool:
    with owner._lock:
        computer_complete = owner._computer_cleanup_complete
        memory_complete = owner._memory_cleanup_complete
    if not computer_complete:
        complete, quarantined = _revoke_initial_computer_or_quarantine_evidence_attempt(
            launch.computer
        )
        if complete:
            with owner._lock:
                owner._computer_cleanup_complete = True
                owner._resource_quarantined = owner._resource_quarantined or quarantined
    if not memory_complete:
        try:
            if memory is None:
                raise RuntimeError(_LIVE_UNAVAILABLE)
            if registry_safe:
                memory._revoke_for_live_challenge_registry()
            else:
                memory.revoke_before_runtime_transfer()
        except BaseException:
            pass
        else:
            with owner._lock:
                owner._memory_cleanup_complete = True
    with owner._lock:
        if not (owner._computer_cleanup_complete and owner._memory_cleanup_complete):
            owner._state = "cleanup_pending"
            return True
        owner._launch = None
        owner._launch_destination = None
        owner._session = None
        owner._session_claim = None
        owner._memory = None
        owner._identity = None
        owner._operation = None
        owner._session_tail_cleanup_backstop = None
        owner._state = "revoked"
    return False


__all__: tuple[str, ...] = ()
