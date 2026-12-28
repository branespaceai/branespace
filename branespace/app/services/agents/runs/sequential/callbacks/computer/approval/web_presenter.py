"""Process-local Web presenter bridge for ADR-123 operation approval T0."""

from __future__ import annotations

from contextlib import nullcontext
from dataclasses import dataclass, field
from datetime import UTC, datetime
from enum import StrEnum
from functools import partial
from threading import Condition, get_ident
from typing import Any, NoReturn

from branespace.app.runtime.plugins.snapshot_imports import plugin_runtime_callback_gate
from branespace.app.services.agents.runs.sequential.callbacks.computer.execution.resource_profile import (
    SequentialRunComputerResourcePreparation,
    _SequentialRunWebPresenterContext,
)
from branespace.app.services.agents.runs.sequential.execution.currentness.transactions import (
    runtime_currentness_transaction,
)
from branespace.app.services.agents.runs.sequential.http.challenge.contracts import (
    SequentialHttpOperationApprovalDecisionCommand,
    SequentialHttpOperationApprovalDecisionResult,
    SequentialHttpOperationApprovalDecisionState,
    SequentialHttpOperationApprovalQueryResult,
    SequentialHttpOperationApprovalQueryState,
)
from branespace.app.services.governance.local_access.web_shell_presenter import (
    WebShellPresenterProofRejectedError,
    WebShellPresenterProofTarget,
    WebShellPresenterSessionBinding,
    WebShellPresenterUnavailableError,
    WebShellPresenterValidationError,
)
from branespace.kernel.domain.agents.sequential.admission.sequential_run_challenges import (
    SequentialRunApprovalDecisionValue,
)
from branespace.kernel.domain.agents.sequential.admission.sequential_run_delegations import (
    SequentialRunDelegation,
    SequentialRunDelegationState,
)
from branespace.kernel.domain.agents.sequential.computer.sequential_computer_operation_approvals import (
    SequentialComputerOperationApproval,
    SequentialComputerOperationApprovalInvalidationCode,
    SequentialComputerOperationApprovalPacket,
    SequentialComputerOperationApprovalState,
    approve_sequential_computer_operation_approval,
    deny_sequential_computer_operation_approval,
    validate_sequential_computer_operation_approval_packet_record,
)
from branespace.kernel.domain.agents.sequential.contracts.sequential_worker_contracts import (
    AgentRunSequentialComputerPlan,
)
from branespace.kernel.domain.substrate.events import Event
from branespace.kernel.domain.substrate.storage import CoreHistoryAdmission
from branespace.kernel.ports.agents.conversation_storage import ConversationStorageProvider

from .approval import (
    SequentialComputerOperationApprovalOutcomeUnknown,
    SequentialComputerOperationApprovalOwnerIdentity,
    SequentialComputerOperationApprovalUnavailable,
    _SequentialComputerOperationApprovalClassificationRequired,
)
from .folder_listing import reviewed_listing_folder
from .inspection import (
    _INSPECTION_ATTESTATION_GUARD,
    _SequentialWebComputerOperationInspectionAttestation,
)
from .request_consent import (
    FOLDER_TARGET,
    REQUEST_TARGET,
    RequestCommandConsents,
    append_command_consent,
    require_consumed_consent,
)
from .validation import presenter_utc_snapshot, require_timestamp, require_uuid, utc_timestamp


class _PresenterWake(StrEnum):
    WAITING = "waiting"
    APPROVED = "approved"
    DENIED = "denied"
    CLASSIFY = "classify"
    OUTCOME_UNKNOWN = "outcome_unknown"


@dataclass(frozen=True, slots=True, repr=False)
class _PendingApproval:
    packet: SequentialComputerOperationApprovalPacket = field(repr=False)
    can_remember: bool


@dataclass(frozen=True, slots=True, repr=False)
class _DurableDecision:
    result_state: SequentialHttpOperationApprovalDecisionState
    approval: SequentialComputerOperationApproval = field(repr=False)
    consent_event: Event | None = field(default=None, repr=False)


@dataclass(frozen=True, slots=True, repr=False)
class _SettledApproval:
    approval: SequentialComputerOperationApproval = field(repr=False)
    target_kind: str = "computer_operation"

    def target(
        self,
        *,
        session: WebShellPresenterSessionBinding,
        shell_origin: str,
        decision: SequentialRunApprovalDecisionValue,
    ) -> WebShellPresenterProofTarget:
        record = self.approval.payload
        return WebShellPresenterProofTarget(
            presenter_session_id=session.presenter_session_id,
            target_kind=self.target_kind,
            target_id=record["approval_id"],
            decision=decision.value,
            target_commitment=record["approval_plan_commitment"],
            fingerprint=record["fingerprint"],
            actor_id=session.actor_id,
            authority_scope=session.authority_scope,
            shell_origin=shell_origin,
            presenter_nonce=record["presenter_nonce"],
            issued_at=record["issued_at"],
            expires_at=record["expires_at"],
        )


class SequentialWebComputerOperationApprovalPresenter:
    """Own one Run's transient Web packets and proof-gated decision bridge."""

    __slots__ = (
        "_storage_provider",
        "_history",
        "_challenge_id",
        "_closed",
        "_condition",
        "_context",
        "_identity",
        "_inspection_uncertainty_recorded",
        "_owner_thread_id",
        "_pending",
        "_settled",
        "_command_consents",
        "_folder_source",
        "_timestamp_now",
        "_utc_now",
        "_wake",
    )

    def __init__(
        self,
        *,
        storage_provider: ConversationStorageProvider,
        expected_history: CoreHistoryAdmission | None,
        computer_plan: AgentRunSequentialComputerPlan,
        challenge_id: str,
        identity: SequentialComputerOperationApprovalOwnerIdentity,
        context: _SequentialRunWebPresenterContext,
        timestamp_now: Any | None = None,
        utc_now: Any | None = None,
    ) -> None:
        if (
            type(identity) is not SequentialComputerOperationApprovalOwnerIdentity
            or type(context) is not _SequentialRunWebPresenterContext
            or not callable(getattr(storage_provider, "session", None))
            or expected_history is not None
            and type(expected_history) is not CoreHistoryAdmission
        ):
            raise TypeError("Web computer operation presenter affinity is invalid.")
        self._storage_provider = storage_provider
        self._history = expected_history
        self._challenge_id = require_uuid("challenge_id", challenge_id)
        self._identity = identity
        self._context = context
        self._timestamp_now = utc_timestamp if timestamp_now is None else timestamp_now
        self._utc_now = _default_utc_now if utc_now is None else utc_now
        if not callable(self._timestamp_now) or not callable(self._utc_now):
            raise TypeError("Web computer operation presenter clocks are invalid.")
        self._owner_thread_id = get_ident()
        self._condition = Condition()
        self._pending: _PendingApproval | None = None
        self._command_consents = RequestCommandConsents(computer_plan)
        self._folder_source = None
        self._settled: dict[str, _SettledApproval] = {}
        self._wake = _PresenterWake.WAITING
        self._inspection_uncertainty_recorded = False
        self._closed = False

    @property
    def challenge_id(self) -> str:
        return self._challenge_id

    @property
    def job_id(self) -> str:
        return self._identity.job_id

    @property
    def run_id(self) -> str:
        return self._identity.run_id

    @property
    def delegation_id(self) -> str:
        return self._identity.delegation_id

    @property
    def presenter_session_id(self) -> str:
        return self._context.session.presenter_session_id

    def bind_folder_source(self, source):
        if self._folder_source is not None or self._closed or get_ident() != self._owner_thread_id:
            raise ValueError("Folder source is unavailable.")
        self._folder_source = source

    def folder_read_consent(self, path, source, *, storage_session=None):
        with self._condition:
            if (
                self._closed
                or self._inspection_uncertainty_recorded
                or source != self._folder_source
                or not self._command_consents.has_folder_for_read(path)
            ):
                return None
        # A successor may have signed for the original Run. Resolve it outside the lock.
        current = self._current_session(storage_session=storage_session)
        with self._condition:
            if current is None or self._closed or self._inspection_uncertainty_recorded:
                return None
            choice = self._command_consents.folder_for(path, presenter=current)
            return choice if choice is not None and choice.folder != path else None

    def require_folder_read(
        self, storage, path, *, consent, source, run_id, job_id, worker_generation
    ):
        if (
            consent is None
            or self.folder_read_consent(path, source, storage_session=storage) != consent
        ):
            raise ValueError("Folder authorization changed.")
        event = consent.event
        record = storage.sequential_computer_approvals.get_by_id(event.payload["approval_id"])
        if (
            event.payload.get("target_kind") != FOLDER_TARGET
            or event.payload["decision"] != "remember"
            or event.payload["presenter_session_id"] != consent.presenter.presenter_session_id
            or storage.events.get_event(event.id) != event
            or record is None
            or record.state is not SequentialComputerOperationApprovalState.CONSUMED
            or record.payload["approval_plan_commitment"]
            != event.payload["approval_plan_commitment"]
            or (
                record.payload["job_id"],
                record.payload["run_id"],
                record.payload["worker_generation_id"],
                record.payload["presenter_session_id"],
                record.payload["delegation_id"],
            )
            != (
                job_id,
                run_id,
                worker_generation,
                self.presenter_session_id,
                self.delegation_id,
            )
        ):
            raise ValueError("The folder approval could not be confirmed.")

    def present(self, packet: SequentialComputerOperationApprovalPacket) -> bool:
        """Publish only to the bound session and park the sole owner callback."""

        exact = _revalidate_packet(packet)
        self._require_packet_owner(exact)
        session = self._current_session()
        if session is None:
            raise SequentialComputerOperationApprovalUnavailable(
                "Web computer operation presenter session is unavailable."
            )
        pending = _PendingApproval(exact, self._command_consents.can_remember(exact))
        expires_at = _timestamp("expires_at", exact.plan.payload["expires_at"])
        with self._condition:
            consent = self._command_consents.find(exact, presenter=session)
        # Only a remembered approval can open a writer at this point.
        gate = nullcontext() if consent is None else plugin_runtime_callback_gate()
        with gate, self._condition:
            if get_ident() != self._owner_thread_id or self._closed or self._pending is not None:
                raise SequentialComputerOperationApprovalOutcomeUnknown(
                    "Web computer operation presenter owner is unavailable."
                )
            if consent is not None and not self._inspection_uncertainty_recorded:
                try:
                    outcome = self._context.registry.apply_while_command_presenter_active(
                        session=session,
                        approval_cas=partial(
                            self._decide_pending,
                            exact,
                            SequentialRunApprovalDecisionValue.APPROVE,
                            presenter=session,
                            source=consent,
                        ),
                    )
                except Exception:
                    self._inspection_uncertainty_recorded = True
                    raise SequentialComputerOperationApprovalOutcomeUnknown(
                        "The repeated command approval could not be confirmed."
                    ) from None
                if outcome is not None:
                    self._settled[outcome.approval.approval_id] = _SettledApproval(outcome.approval)
                    if (
                        outcome.result_state
                        is SequentialHttpOperationApprovalDecisionState.APPROVED
                    ):
                        return True
                    raise _SequentialComputerOperationApprovalClassificationRequired
            self._pending = pending
            self._wake = _PresenterWake.WAITING
        # Wake state retains decisions made before the owner starts waiting here.
        with self._condition:
            try:
                while self._wake is _PresenterWake.WAITING:
                    now = presenter_utc_snapshot(self._utc_now)
                    remaining = (expires_at - now).total_seconds()
                    if remaining <= 0:
                        self._wake = _PresenterWake.CLASSIFY
                        break
                    self._condition.wait(timeout=remaining)
                wake = self._wake
            finally:
                if self._pending is pending:
                    self._pending = None
                self._wake = _PresenterWake.WAITING
        if wake is _PresenterWake.APPROVED:
            return True
        if wake is _PresenterWake.DENIED:
            return False
        if wake is _PresenterWake.CLASSIFY:
            raise _SequentialComputerOperationApprovalClassificationRequired
        raise SequentialComputerOperationApprovalOutcomeUnknown(
            "Web computer operation presenter outcome is uncertain."
        )

    def get_computer_operation_approval(
        self,
        *,
        presenter_session_id: str,
    ) -> SequentialHttpOperationApprovalQueryResult:
        """Return the sole live packet only to its exact session selector."""

        try:
            exact_session_id = require_uuid("presenter_session_id", presenter_session_id)
        except TypeError, ValueError:
            return _query_result(SequentialHttpOperationApprovalQueryState.UNAVAILABLE)
        try:
            current_session = self._current_session(preliminary=True)
        except Exception:
            return _query_result(SequentialHttpOperationApprovalQueryState.OUTCOME_UNKNOWN)
        with self._condition:
            if self._closed or current_session is None:
                return _query_result(SequentialHttpOperationApprovalQueryState.UNAVAILABLE)
            pending = self._pending
            other_presenter = exact_session_id != current_session.presenter_session_id
            if other_presenter:
                if pending is not None or self._inspection_uncertainty_recorded:
                    return _query_result(SequentialHttpOperationApprovalQueryState.UNAVAILABLE)
            elif pending is None or self._wake is not _PresenterWake.WAITING:
                return _query_result(SequentialHttpOperationApprovalQueryState.NONE)

        # Binding verification can need storage. Release the condition, then
        # check that this exact pending review still belongs to the presenter.
        try:
            if other_presenter:
                admitted = self._context.registry.resolve_session(
                    presenter_session_id=exact_session_id,
                    shell_origin=self._context.shell_origin,
                    actor_id=current_session.actor_id,
                    authority_scope=current_session.authority_scope,
                    host_generation_id=current_session.host_generation_id,
                    preliminary=True,
                )
            else:
                admitted = self._current_session()
        except Exception:
            return _query_result(SequentialHttpOperationApprovalQueryState.OUTCOME_UNKNOWN)
        with self._condition:
            if (
                self._closed
                or admitted is None
                or admitted.presenter_session_id != exact_session_id
            ):
                return _query_result(SequentialHttpOperationApprovalQueryState.UNAVAILABLE)
            if other_presenter:
                if self._pending is not None or self._inspection_uncertainty_recorded:
                    return _query_result(SequentialHttpOperationApprovalQueryState.UNAVAILABLE)
                return _query_result(SequentialHttpOperationApprovalQueryState.NONE)
            if self._pending is not pending or self._wake is not _PresenterWake.WAITING:
                return _query_result(SequentialHttpOperationApprovalQueryState.NONE)
            packet = pending.packet
            return SequentialHttpOperationApprovalQueryResult(
                state=SequentialHttpOperationApprovalQueryState.PENDING,
                approval_id=packet.plan.payload["approval_id"],
                packet=packet,
                can_remember_for_request=pending.can_remember,
                folder=(
                    reviewed_listing_folder(packet.plan.payload["request"])
                    if pending.can_remember and self._folder_source
                    else None
                ),
            )

    def _inspection_attestation(
        self,
    ) -> _SequentialWebComputerOperationInspectionAttestation | None:
        """Snapshot only content-free affinity while the exact Web packet is live."""

        try:
            current_session = self._current_session()
        except Exception:
            return None
        if current_session is None:
            return None
        with self._condition:
            if self._closed:
                return None
            pending = self._pending
            if self._inspection_uncertainty_recorded:
                approval_id = None
                approval_state = None
            elif pending is None:
                return None
            else:
                plan = pending.packet.plan.payload
                approval_id = plan["approval_id"]
                settled = self._settled.get(approval_id)
                if (
                    settled is not None
                    and settled.approval.state is SequentialComputerOperationApprovalState.APPROVED
                ):
                    approval_state = "approved"
                elif self._wake is _PresenterWake.WAITING:
                    approval_state = "prepared"
                else:
                    return None
            return _SequentialWebComputerOperationInspectionAttestation(
                challenge_id=self._challenge_id,
                invocation_id=self._identity.invocation_id,
                job_id=self._identity.job_id,
                run_id=self._identity.run_id,
                delegation_id=self._identity.delegation_id,
                approval_id=approval_id,
                approval_state=approval_state,
                worker_generation_id=self._identity.worker_generation_id,
                presenter_session_id=current_session.presenter_session_id,
                prior_effect_or_commit_uncertainty_recorded=(self._inspection_uncertainty_recorded),
                _guard=_INSPECTION_ATTESTATION_GUARD,
            )

    def decide_computer_operation_approval(
        self,
        command: SequentialHttpOperationApprovalDecisionCommand,
    ) -> SequentialHttpOperationApprovalDecisionResult:
        """Verify one Web proof, perform only its durable CAS/readback, then wake."""

        if type(command) is not SequentialHttpOperationApprovalDecisionCommand:
            raise TypeError("Web computer operation decision is not exact.")
        with plugin_runtime_callback_gate(), self._condition:
            if self._closed:
                return _decision_result(
                    command.approval_id,
                    SequentialHttpOperationApprovalDecisionState.UNAVAILABLE,
                )
            pending = self._pending if self._wake is _PresenterWake.WAITING else None
            settled = self._settled.get(command.approval_id)
            current_session = self._current_session()
            if current_session is None:
                return _decision_result(
                    command.approval_id,
                    SequentialHttpOperationApprovalDecisionState.UNAVAILABLE,
                )
            if (
                pending is not None
                and settled is None
                and (pending.packet.plan.payload["approval_id"] == command.approval_id)
            ):
                wakes_current_pending = True
                packet = pending.packet
                if packet.approval_plan_commitment != command.approval_plan_commitment or (
                    command.presenter_proof.target_kind in (REQUEST_TARGET, FOLDER_TARGET)
                    and not pending.can_remember
                ):
                    return _decision_result(
                        command.approval_id,
                        SequentialHttpOperationApprovalDecisionState.UNAVAILABLE,
                    )
                if command.presenter_proof.target_kind == FOLDER_TARGET and (
                    self._folder_source is None
                    or reviewed_listing_folder(packet.plan.payload["request"]) is None
                ):
                    return _decision_result(
                        command.approval_id,
                        SequentialHttpOperationApprovalDecisionState.UNAVAILABLE,
                    )
                target = _target_from_packet(
                    packet,
                    session=current_session,
                    shell_origin=self._context.shell_origin,
                    decision=command.decision,
                    target_kind=command.presenter_proof.target_kind,
                )
                durable = partial(
                    self._decide_pending,
                    packet,
                    command.decision,
                    presenter=current_session
                    if target.target_kind in (REQUEST_TARGET, FOLDER_TARGET)
                    else None,
                    target_kind=target.target_kind,
                )
            elif settled is not None and (
                settled.approval.payload["approval_plan_commitment"]
                == command.approval_plan_commitment
            ):
                wakes_current_pending = False
                target = settled.target(
                    session=current_session,
                    shell_origin=self._context.shell_origin,
                    decision=command.decision,
                )
                durable = partial(self._classify_replay, settled)
            else:
                return _decision_result(
                    command.approval_id,
                    SequentialHttpOperationApprovalDecisionState.UNAVAILABLE,
                )
            try:
                outcome = self._context.registry.apply_verified_proof(
                    proof=command.presenter_proof,
                    target=target,
                    host_generation_id=self._context.session.host_generation_id,
                    approval_cas=durable,
                )
            except (
                WebShellPresenterProofRejectedError,
                WebShellPresenterUnavailableError,
                WebShellPresenterValidationError,
            ):
                return _decision_result(
                    command.approval_id,
                    SequentialHttpOperationApprovalDecisionState.UNAVAILABLE,
                )
            except Exception:
                if wakes_current_pending:
                    self._inspection_uncertainty_recorded = True
                    self._wake = _PresenterWake.OUTCOME_UNKNOWN
                    self._condition.notify_all()
                return _decision_result(
                    command.approval_id,
                    SequentialHttpOperationApprovalDecisionState.OUTCOME_UNKNOWN,
                )
            if type(outcome) is not _DurableDecision:
                if wakes_current_pending:
                    self._inspection_uncertainty_recorded = True
                    self._wake = _PresenterWake.OUTCOME_UNKNOWN
                    self._condition.notify_all()
                return _decision_result(
                    command.approval_id,
                    SequentialHttpOperationApprovalDecisionState.OUTCOME_UNKNOWN,
                )
            if wakes_current_pending:
                self._settled[command.approval_id] = _SettledApproval(
                    outcome.approval, target.target_kind
                )
                if outcome.consent_event is not None:
                    self._command_consents.remember(
                        packet, presenter=current_session, event=outcome.consent_event
                    )
                wake = _wake_from_approval(outcome.approval)
                if wake is _PresenterWake.OUTCOME_UNKNOWN:
                    self._inspection_uncertainty_recorded = True
                self._wake = wake
                self._condition.notify_all()
            return _decision_result(command.approval_id, outcome.result_state)

    def notify_durable_run_cancellation(
        self,
        *,
        expected_delegation_revision: int,
    ) -> None:
        """Wake after, and only after, exact cancellation invalidation readback."""

        query = self.get_computer_operation_approval(presenter_session_id=self.presenter_session_id)
        if query.state is SequentialHttpOperationApprovalQueryState.NONE:
            return
        if (
            query.state is not SequentialHttpOperationApprovalQueryState.PENDING
            or query.approval_id is None
            or type(expected_delegation_revision) is not int
        ):
            raise SequentialComputerOperationApprovalOutcomeUnknown(
                "Web computer operation cancellation is uncertain."
            )
        with self._storage_provider.session(readonly=True) as storage, storage.read_snapshot():
            self._require_history(storage)
            exact = storage.sequential_computer_approvals.get_by_id(query.approval_id)
            delegation = storage.sequential_delegations.get(self.delegation_id)
            self._require_history(storage)
        if not _exact_run_cancellation(
            approval=exact,
            delegation=delegation,
            identity=self._identity,
            expected_revision=expected_delegation_revision,
        ):
            raise SequentialComputerOperationApprovalOutcomeUnknown(
                "Web computer operation cancellation readback is uncertain."
            )
        assert exact is not None
        with self._condition:
            pending = self._pending
            if pending is None:
                return
            validate_sequential_computer_operation_approval_packet_record(
                exact,
                packet=pending.packet,
            )
            self._settled[exact.approval_id] = _SettledApproval(exact)
            self._wake = _PresenterWake.CLASSIFY
            self._condition.notify_all()

    def close(self) -> None:
        """Drop every transient packet and wake a parked owner fail closed."""

        with self._condition:
            if self._closed:
                return
            self._closed = True
            self._command_consents.clear()
            if self._wake not in {
                _PresenterWake.DENIED,
                _PresenterWake.CLASSIFY,
            }:
                self._wake = _PresenterWake.OUTCOME_UNKNOWN
            self._condition.notify_all()

    def request_host_shutdown(self) -> None:
        """Wake a parked presenter when host shutdown cannot preserve live custody."""

        self.close()

    def _decide_pending(
        self,
        packet: SequentialComputerOperationApprovalPacket,
        decision: SequentialRunApprovalDecisionValue,
        *,
        presenter=None,
        source=None,
        target_kind=REQUEST_TARGET,
    ) -> _DurableDecision:
        approval_id = packet.plan.payload["approval_id"]
        event = None
        with plugin_runtime_callback_gate(), self._storage_provider.session() as storage:
            approvals = storage.sequential_computer_approvals
            replacement: SequentialComputerOperationApproval | None = None
            transitioned = False
            with runtime_currentness_transaction(storage) as scope:
                self._require_history(storage, scope=scope)
                transitioned_at = require_timestamp("transitioned_at", self._timestamp_now())
                current = approvals.access_by_id(
                    scope=scope,
                    approval_id=approval_id,
                    observed_at=transitioned_at,
                )
                if current is None:
                    raise RuntimeError("operation approval disappeared during decision.")
                validate_sequential_computer_operation_approval_packet_record(
                    current,
                    packet=packet,
                )
                if current.state is SequentialComputerOperationApprovalState.PREPARED:
                    if source is not None:
                        require_consumed_consent(
                            storage,
                            source,
                            packet,
                            plan_presenter_expiry=self._context.session.expires_at,
                        )
                    replacement = (
                        approve_sequential_computer_operation_approval(
                            current,
                            approval_id=approval_id,
                            approval_plan_commitment=packet.approval_plan_commitment,
                            presenter_nonce=packet.plan.payload["presenter_nonce"],
                            transitioned_at=transitioned_at,
                        )
                        if decision is SequentialRunApprovalDecisionValue.APPROVE
                        else deny_sequential_computer_operation_approval(
                            current,
                            approval_id=approval_id,
                            approval_plan_commitment=packet.approval_plan_commitment,
                            presenter_nonce=packet.plan.payload["presenter_nonce"],
                            transitioned_at=transitioned_at,
                        )
                    )
                    if (
                        approvals.compare_and_set(
                            scope=scope,
                            expected=current,
                            replacement=replacement,
                        )
                        != replacement
                    ):
                        raise RuntimeError("operation approval decision CAS is uncertain.")
                    if presenter is not None:
                        event = append_command_consent(
                            storage,
                            scope,
                            packet,
                            presenter=presenter,
                            source=source,
                            target_kind=target_kind,
                        )
                    transitioned = True
                else:
                    replacement = current
                self._require_history(storage, scope=scope)
            with storage.read_snapshot():
                self._require_history(storage)
                if event is not None and storage.events.get_event(event.id) != event:
                    raise RuntimeError("Command consent readback is uncertain.")
                if replacement is None or approvals.get_by_id(approval_id) != replacement:
                    raise RuntimeError("operation approval decision readback is uncertain.")
                self._require_history(storage)
            return _DurableDecision(
                result_state=_decision_state(replacement, transitioned=transitioned),
                approval=replacement,
                consent_event=event,
            )

    def _classify_replay(self, settled: _SettledApproval) -> _DurableDecision:
        expected = settled.approval
        with self._storage_provider.session(readonly=True) as storage, storage.read_snapshot():
            self._require_history(storage)
            approvals = storage.sequential_computer_approvals
            current = approvals.get_by_id(expected.approval_id)
            readback = approvals.get_by_id(expected.approval_id)
            self._require_history(storage)
        if (
            current is None
            or readback != current
            or not _approval_identity_matches(current, expected)
        ):
            raise RuntimeError("operation approval replay readback is uncertain.")
        return _DurableDecision(
            result_state=_decision_state(current, transitioned=False),
            approval=current,
        )

    def _require_history(self, storage, *, scope=None) -> None:
        if self._history is not None:
            storage.history.require_current(self._history, scope=scope)

    def _require_packet_owner(
        self,
        packet: SequentialComputerOperationApprovalPacket,
    ) -> None:
        plan = packet.plan.payload
        identity = self._identity
        session = self._context.session
        if (
            plan["invocation_id"] != identity.invocation_id
            or plan["job_id"] != identity.job_id
            or plan["run_id"] != identity.run_id
            or plan["delegation_id"] != identity.delegation_id
            or plan["worker_generation_id"] != identity.worker_generation_id
            or plan["presenter_session_id"] != session.presenter_session_id
        ):
            raise SequentialComputerOperationApprovalUnavailable(
                "Web computer operation packet owner changed."
            )

    def _current_session(
        self, *, preliminary=False, storage_session=None
    ) -> WebShellPresenterSessionBinding | None:
        session = self._context.session
        return self._context.registry.resolve_active_successor(
            presenter_session_id=session.presenter_session_id,
            shell_origin=self._context.shell_origin,
            actor_id=session.actor_id,
            authority_scope=session.authority_scope,
            host_generation_id=session.host_generation_id,
            preliminary=preliminary,
            storage_session=storage_session,
        )

    def __repr__(self) -> str:
        return "<SequentialWebComputerOperationApprovalPresenter material=redacted>"

    def __copy__(self) -> NoReturn:
        raise TypeError("Web computer operation presenter is noncopyable.")

    def __deepcopy__(self, memo: object) -> NoReturn:
        del memo
        raise TypeError("Web computer operation presenter is noncopyable.")

    def __reduce__(self) -> NoReturn:
        raise TypeError("Web computer operation presenter is nonserializable.")

    def __reduce_ex__(self, protocol: int) -> NoReturn:
        del protocol
        raise TypeError("Web computer operation presenter is nonserializable.")


def build_sequential_web_computer_operation_approval_presenter(
    *,
    challenge_id: str,
    identity: SequentialComputerOperationApprovalOwnerIdentity,
    computer: SequentialRunComputerResourcePreparation,
    computer_plan: AgentRunSequentialComputerPlan,
    timestamp_now: Any | None = None,
    utc_now: Any | None = None,
) -> SequentialWebComputerOperationApprovalPresenter:
    """Bind the presenter only from retained Run-owned Web session custody."""

    if (
        type(computer) is not SequentialRunComputerResourcePreparation
        or type(computer_plan) is not AgentRunSequentialComputerPlan
        or computer_plan.payload["safe_resource_descriptor"] != computer.safe_resource_descriptor
    ):
        raise TypeError("Web computer operation preparation is not exact.")
    context = computer._web_presenter_context_for_operation_approval()
    if type(context) is not _SequentialRunWebPresenterContext:
        raise SequentialComputerOperationApprovalUnavailable(
            "Web computer operation presenter session is unavailable."
        )
    return SequentialWebComputerOperationApprovalPresenter(
        storage_provider=computer._storage_provider,
        expected_history=computer._storage_history,
        computer_plan=computer_plan,
        challenge_id=challenge_id,
        identity=identity,
        context=context,
        timestamp_now=timestamp_now,
        utc_now=utc_now,
    )


def _exact_run_cancellation(*, approval, delegation, identity, expected_revision) -> bool:
    if (
        type(approval) is not SequentialComputerOperationApproval
        or type(delegation) is not SequentialRunDelegation
        or approval.state is not SequentialComputerOperationApprovalState.INVALIDATED
        or approval.invalidation_code
        is not SequentialComputerOperationApprovalInvalidationCode.RUN_CANCELLED
        or delegation.state is not SequentialRunDelegationState.REVOKED
        or delegation.revision != expected_revision
    ):
        return False
    record = approval.payload
    return (
        record["invocation_id"] == identity.invocation_id
        and record["job_id"] == identity.job_id
        and record["run_id"] == identity.run_id
        and record["delegation_id"] == identity.delegation_id
        and delegation.scope.invocation_id == identity.invocation_id
        and delegation.scope.job_id == identity.job_id
        and delegation.scope.run_id == identity.run_id
        and delegation.delegation_id == identity.delegation_id
    )


def _target_from_packet(
    packet: SequentialComputerOperationApprovalPacket,
    *,
    session: WebShellPresenterSessionBinding,
    shell_origin: str,
    decision: SequentialRunApprovalDecisionValue,
    target_kind: str = "computer_operation",
) -> WebShellPresenterProofTarget:
    plan = packet.plan.payload
    return WebShellPresenterProofTarget(
        presenter_session_id=session.presenter_session_id,
        target_kind=target_kind,
        target_id=plan["approval_id"],
        decision=decision.value,
        target_commitment=packet.approval_plan_commitment,
        fingerprint=packet.fingerprint,
        actor_id=session.actor_id,
        authority_scope=session.authority_scope,
        shell_origin=shell_origin,
        presenter_nonce=plan["presenter_nonce"],
        issued_at=plan["issued_at"],
        expires_at=plan["expires_at"],
    )


def _decision_state(
    approval: SequentialComputerOperationApproval,
    *,
    transitioned: bool,
) -> SequentialHttpOperationApprovalDecisionState:
    if approval.state is SequentialComputerOperationApprovalState.APPROVED:
        return (
            SequentialHttpOperationApprovalDecisionState.APPROVED
            if transitioned
            else SequentialHttpOperationApprovalDecisionState.ALREADY_DECIDED
        )
    if approval.state is SequentialComputerOperationApprovalState.EXPIRED:
        return SequentialHttpOperationApprovalDecisionState.EXPIRED
    if approval.state is SequentialComputerOperationApprovalState.CONSUMED:
        return SequentialHttpOperationApprovalDecisionState.ALREADY_DECIDED
    if approval.state is SequentialComputerOperationApprovalState.INVALIDATED:
        if (
            approval.invalidation_code
            is SequentialComputerOperationApprovalInvalidationCode.PRESENTER_DENIED
        ):
            return (
                SequentialHttpOperationApprovalDecisionState.DENIED
                if transitioned
                else SequentialHttpOperationApprovalDecisionState.ALREADY_DECIDED
            )
        return SequentialHttpOperationApprovalDecisionState.UNAVAILABLE
    return SequentialHttpOperationApprovalDecisionState.OUTCOME_UNKNOWN


def _wake_from_approval(approval: SequentialComputerOperationApproval) -> _PresenterWake:
    if approval.state is SequentialComputerOperationApprovalState.APPROVED:
        return _PresenterWake.APPROVED
    if (
        approval.state is SequentialComputerOperationApprovalState.INVALIDATED
        and approval.invalidation_code
        is SequentialComputerOperationApprovalInvalidationCode.PRESENTER_DENIED
    ):
        return _PresenterWake.DENIED
    if approval.state is SequentialComputerOperationApprovalState.EXPIRED or (
        approval.state is SequentialComputerOperationApprovalState.INVALIDATED
        and approval.invalidation_code
        is SequentialComputerOperationApprovalInvalidationCode.RUN_CANCELLED
    ):
        return _PresenterWake.CLASSIFY
    return _PresenterWake.OUTCOME_UNKNOWN


def _approval_identity_matches(
    current: SequentialComputerOperationApproval,
    expected: SequentialComputerOperationApproval,
) -> bool:
    mutable = frozenset(
        {
            "state",
            "state_changed_at",
            "approved_at",
            "consumed_at",
            "invalidation_code",
        }
    )
    return all(
        current.payload[field_name] == expected.payload[field_name]
        for field_name in expected.payload
        if field_name not in mutable
    )


def _revalidate_packet(value: object) -> SequentialComputerOperationApprovalPacket:
    if type(value) is not SequentialComputerOperationApprovalPacket:
        raise TypeError("Web computer operation packet is not exact.")
    snapshot = SequentialComputerOperationApprovalPacket.from_payload(
        value.payload,
        contract_id=value.plan.contract_id,
    )
    if snapshot != value:
        raise ValueError("Web computer operation packet is invalid.")
    return value


def _query_result(
    state: SequentialHttpOperationApprovalQueryState,
) -> SequentialHttpOperationApprovalQueryResult:
    return SequentialHttpOperationApprovalQueryResult(state=state)


def _decision_result(
    approval_id: str,
    state: SequentialHttpOperationApprovalDecisionState,
) -> SequentialHttpOperationApprovalDecisionResult:
    return SequentialHttpOperationApprovalDecisionResult(
        approval_id=approval_id,
        state=state,
    )


def _timestamp(field_name: str, value: object) -> datetime:
    exact = require_timestamp(field_name, value)
    return datetime.strptime(exact, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=UTC)


def _default_utc_now() -> datetime:
    return datetime.now(UTC).replace(microsecond=0)


__all__ = (
    "SequentialWebComputerOperationApprovalPresenter",
    "build_sequential_web_computer_operation_approval_presenter",
)
