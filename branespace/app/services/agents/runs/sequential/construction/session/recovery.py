"""Caller-retained recovery record for selected-v2 session initialization."""

from __future__ import annotations

from dataclasses import dataclass
from os import getpid
from pathlib import Path
from threading import RLock, current_thread, get_ident
from typing import NoReturn

from branespace.app.services.agents.runs.sequential.construction.initial.challenge_persistence import (
    SequentialRunResponseConstructionChallengeConsumptionReceipt,
)
from branespace.app.services.agents.runs.sequential.construction.initial.currentness import (
    SequentialRunResponseConstructionInitialCurrentnessCustody,
)
from branespace.app.services.computer_executions.custody.live_challenge_owners import (
    LiveComputerChallengeOwnerTransitionCustody,
)
from branespace.kernel.domain.agents.construction.sequential_response_construction_challenge_states import (
    SequentialRunResponseConstructionSupervisedChallenge,
)
from branespace.kernel.domain.agents.runs.agent_run_contracts import AgentRunInitiator
from branespace.kernel.domain.agents.sequential.admission.sequential_run_delegations import (
    SequentialRunDelegation,
)
from branespace.kernel.domain.agents.sequential.contracts.sequential_session_metadata import (
    SequentialAgentRunAuthorityScope,
    SequentialAgentRunBinding,
)
from branespace.kernel.domain.extensions.runtime import Job, Run
from branespace.kernel.domain.substrate.storage import CoreHistoryAdmission

from .terminal_projection import (
    _SequentialResponseConstructionSessionTerminalProjectionCustody,
)

_RECOVERY_UNAVAILABLE = "selected v2 session recovery aggregate is unavailable."


def _valid_commit_proof(proof: object) -> bool:
    return (
        type(proof) is tuple
        and len(proof) == 11
        and isinstance(proof[0], Path)
        and type(proof[1]) is SequentialRunResponseConstructionSupervisedChallenge
        and type(proof[2]) is SequentialRunResponseConstructionChallengeConsumptionReceipt
        and type(proof[3]) is Job
        and type(proof[4]) is Run
        and type(proof[5]) is SequentialRunDelegation
        and type(proof[6]) is AgentRunInitiator
        and type(proof[7]) is SequentialAgentRunBinding
        and type(proof[8]) is SequentialAgentRunAuthorityScope
        and callable(getattr(proof[9], "session", None))
        and (proof[10] is None or type(proof[10]) is CoreHistoryAdmission)
    )


@dataclass(frozen=True, slots=True, repr=False)
class _PreLiveSessionLineageReceipt:
    identity: tuple[str, ...]

    def __post_init__(self) -> None:
        if (
            type(self.identity) is not tuple
            or len(self.identity) != 6
            or any(type(value) is not str or not value for value in self.identity)
            or self.identity[5] not in {"disabled", "bound"}
        ):
            raise TypeError(_RECOVERY_UNAVAILABLE) from None

    def __repr__(self) -> str:
        return "<selected v2 pre-live lineage receipt content-free>"

    def __copy__(self) -> NoReturn:
        raise TypeError(_RECOVERY_UNAVAILABLE) from None

    def __deepcopy__(self, _memo: object) -> NoReturn:
        raise TypeError(_RECOVERY_UNAVAILABLE) from None

    def __reduce__(self) -> NoReturn:
        raise TypeError(_RECOVERY_UNAVAILABLE) from None

    def __reduce_ex__(self, _protocol: int) -> NoReturn:
        raise TypeError(_RECOVERY_UNAVAILABLE) from None


@dataclass(frozen=True, slots=True, repr=False)
class _PreLiveSessionRecoveryRecord:
    approved_destination: object
    commit_proof: tuple[object, ...]
    currentness: SequentialRunResponseConstructionInitialCurrentnessCustody
    terminal_projection: _SequentialResponseConstructionSessionTerminalProjectionCustody
    transition: LiveComputerChallengeOwnerTransitionCustody | None
    lineage_receipt: _PreLiveSessionLineageReceipt

    def __post_init__(self) -> None:
        if (
            not _valid_commit_proof(self.commit_proof)
            or type(self.currentness)
            is not SequentialRunResponseConstructionInitialCurrentnessCustody
            or type(self.terminal_projection)
            is not _SequentialResponseConstructionSessionTerminalProjectionCustody
            or type(self.lineage_receipt) is not _PreLiveSessionLineageReceipt
            or self.lineage_receipt.identity != _commit_proof_identity(self.commit_proof)
            or (
                self.transition is not None
                and type(self.transition) is not LiveComputerChallengeOwnerTransitionCustody
            )
        ):
            raise TypeError(_RECOVERY_UNAVAILABLE) from None

    def __repr__(self) -> str:
        return "<selected v2 pre-live recovery record content-free>"

    def __copy__(self) -> NoReturn:
        raise TypeError(_RECOVERY_UNAVAILABLE) from None

    def __deepcopy__(self, _memo: object) -> NoReturn:
        raise TypeError(_RECOVERY_UNAVAILABLE) from None

    def __reduce__(self) -> NoReturn:
        raise TypeError(_RECOVERY_UNAVAILABLE) from None

    def __reduce_ex__(self, _protocol: int) -> NoReturn:
        raise TypeError(_RECOVERY_UNAVAILABLE) from None


class _SequentialResponseConstructionPreLiveRecoveryAggregate:
    __slots__ = (
        "_handoff",
        "_journal",
        "_lock",
        "_owner_process_id",
        "_owner_thread",
        "_owner_thread_id",
        "_terminal_projection",
    )
    __hash__ = None

    def __init__(self, *, handoff: object, terminal_projection: object) -> None:
        if (
            type(terminal_projection)
            is not _SequentialResponseConstructionSessionTerminalProjectionCustody
        ):
            raise TypeError(_RECOVERY_UNAVAILABLE) from None
        self._handoff = handoff
        self._terminal_projection = terminal_projection
        self._owner_process_id = getpid()
        self._owner_thread = current_thread()
        self._owner_thread_id = get_ident()
        self._lock = RLock()
        self._journal = ("new", None)

    @property
    def _state(self) -> str:
        return self._journal[0]

    @property
    def _record(self) -> _PreLiveSessionRecoveryRecord | None:
        return self._journal[1]

    def _deposit(self, record: _PreLiveSessionRecoveryRecord) -> None:
        self._require_thread()
        with self._lock:
            self._require_thread()
            phase, retained = self._journal
            if phase == "new" and retained is None:
                self._journal = ("proof_deposited", record)
                return
            if phase != "proof_deposited" or retained is not record:
                raise RuntimeError(_RECOVERY_UNAVAILABLE) from None

    def _claim_record(self) -> _PreLiveSessionRecoveryRecord:
        self._require_thread()
        with self._lock:
            self._require_thread()
            phase, record = self._journal
            if phase != "proof_deposited" or type(record) is not _PreLiveSessionRecoveryRecord:
                raise RuntimeError(_RECOVERY_UNAVAILABLE) from None
            return record

    def _abandon_uncommitted(self) -> None:
        self._require_thread()
        with self._lock:
            self._require_thread()
            phase, record = self._journal
            if phase == "abandoned":
                self._journal = ("abandoned", None)
                return
            if phase != "new" or record is not None:
                raise RuntimeError(_RECOVERY_UNAVAILABLE) from None
            self._journal = ("abandoned", None)

    def _require_thread(self) -> None:
        if (
            getpid() != self._owner_process_id
            or current_thread() is not self._owner_thread
            or get_ident() != self._owner_thread_id
        ):
            raise RuntimeError(_RECOVERY_UNAVAILABLE) from None

    def __copy__(self) -> NoReturn:
        raise TypeError(_RECOVERY_UNAVAILABLE) from None

    def __deepcopy__(self, _memo: object) -> NoReturn:
        raise TypeError(_RECOVERY_UNAVAILABLE) from None

    def __reduce__(self) -> NoReturn:
        raise TypeError(_RECOVERY_UNAVAILABLE) from None

    def __reduce_ex__(self, _protocol: int) -> NoReturn:
        raise TypeError(_RECOVERY_UNAVAILABLE) from None

    def __getstate__(self) -> NoReturn:
        raise TypeError(_RECOVERY_UNAVAILABLE) from None

    def __repr__(self) -> str:
        return "<selected v2 pre-live recovery aggregate content-free>"


def _open_pre_live_session_recovery_aggregate(
    *,
    handoff: object,
    terminal_projection: object,
) -> _SequentialResponseConstructionPreLiveRecoveryAggregate:
    return _SequentialResponseConstructionPreLiveRecoveryAggregate(
        handoff=handoff,
        terminal_projection=terminal_projection,
    )


def _deposit_pre_live_session_recovery_record(
    handoff: object,
    *,
    app_home: object,
    challenge: object,
    currentness: object,
    receipt: object,
    job: object,
    run: object,
    delegation: object,
    initiator: object,
    binding: object,
    authority_scope: object,
    storage_provider: object,
    expected_history: object,
) -> None:
    handoff._require_thread()  # type: ignore[attr-defined]
    proof = (
        app_home,
        challenge,
        receipt,
        job,
        run,
        delegation,
        initiator,
        binding,
        authority_scope,
        storage_provider,
        expected_history,
    )
    with handoff._lock:  # type: ignore[attr-defined]
        handoff._require_thread()  # type: ignore[attr-defined]
        aggregate = handoff._pre_live_recovery  # type: ignore[attr-defined]
        destination = handoff._approved_destination  # type: ignore[attr-defined]
        terminal = handoff._terminal_projection  # type: ignore[attr-defined]
        transition = handoff._transition  # type: ignore[attr-defined]
    if type(aggregate) is not _SequentialResponseConstructionPreLiveRecoveryAggregate:
        raise RuntimeError(_RECOVERY_UNAVAILABLE) from None
    aggregate._require_thread()
    with aggregate._lock:
        aggregate._require_thread()
        retained = aggregate._record
    if retained is None:
        record = _PreLiveSessionRecoveryRecord(
            approved_destination=destination,
            commit_proof=proof,
            currentness=currentness,
            terminal_projection=terminal,
            transition=transition,
            lineage_receipt=_PreLiveSessionLineageReceipt(_commit_proof_identity(proof)),
        )
    elif _record_matches_exact_values(
        retained,
        destination=destination,
        proof=proof,
        currentness=currentness,
        terminal=terminal,
        transition=transition,
    ):
        record = retained
    else:
        raise RuntimeError(_RECOVERY_UNAVAILABLE) from None
    aggregate._deposit(record)


def _record_matches_exact_values(
    record: object,
    *,
    destination: object,
    proof: tuple[object, ...],
    currentness: object,
    terminal: object,
    transition: object,
) -> bool:
    return (
        type(record) is _PreLiveSessionRecoveryRecord
        and record.approved_destination is destination
        and len(record.commit_proof) == len(proof)
        and all(
            retained is value for retained, value in zip(record.commit_proof, proof, strict=True)
        )
        and record.currentness is currentness
        and record.terminal_projection is terminal
        and record.transition is transition
    )


def _commit_proof_identity(proof: tuple[object, ...]) -> tuple[str, ...]:
    challenge = proof[1]
    return (
        challenge.challenge_id,
        challenge.payload["invocation_id"],
        proof[3].id,
        proof[4].id,
        proof[5].delegation_id,
        proof[7].payload["memory_mode"],
    )


__all__: tuple[str, ...] = ()
