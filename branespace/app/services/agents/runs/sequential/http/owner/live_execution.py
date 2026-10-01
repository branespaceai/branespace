"""Production live-execution bridge for one consumed ADR-123 HTTP Run."""

from __future__ import annotations

from contextlib import closing, suppress
from dataclasses import dataclass
from pathlib import Path
from threading import Condition, Lock
from time import monotonic

from branespace.app.services.agents.runs.sequential.callbacks.computer.approval.approval import (
    SequentialComputerOperationApprovalOwnerIdentity,
    SequentialComputerOperationApprovalUnavailable,
)
from branespace.app.services.agents.runs.sequential.callbacks.computer.approval.web_presenter import (
    SequentialWebComputerOperationApprovalPresenter,
    _SequentialWebComputerOperationInspectionAttestation,
    build_sequential_web_computer_operation_approval_presenter,
)
from branespace.app.services.agents.runs.sequential.execution.coordinator.preparation import (
    _SequentialPreparedExecution,
)
from branespace.app.services.agents.runs.sequential.execution.foreground.activity import (
    _require_sequential_agent_activity_sink,
    _SequentialAgentActivitySink,
)
from branespace.app.services.agents.runs.sequential.execution.foreground.artifact_handoff import (
    SequentialGeneratedArtifactHandoff,
)
from branespace.app.services.agents.runs.sequential.execution.foreground.command_projection import (
    project_sequential_execution_start_result,
)
from branespace.app.services.agents.runs.sequential.execution.foreground.execution import (
    _execute_consumed_sequential_agent_run_foreground,
    _open_sequential_http_live_execution_slot,
)
from branespace.app.services.agents.runs.sequential.execution.lifecycle.cancellation import (
    SequentialCancellationResult,
)
from branespace.app.services.agents.runs.sequential.execution.lifecycle.live_cancellation import (
    _SequentialAgentRunLiveCancellationControl,
)
from branespace.app.services.agents.runs.sequential.http.challenge.contracts import (
    HTTP_OWNER_UNAVAILABLE,
    SEQUENTIAL_HTTP_CHALLENGE_SHUTDOWN_WAIT_SECONDS,
    SequentialHttpCancellationCommand,
    SequentialHttpOperationApprovalDecisionCommand,
    SequentialHttpOperationApprovalDecisionResult,
    SequentialHttpOperationApprovalDecisionState,
    SequentialHttpOperationApprovalQueryResult,
    SequentialHttpOperationApprovalQueryState,
    canonical_uuid,
)
from branespace.app.services.agents.runs.sequential.http.challenge.live_control import (
    SequentialHttpLiveControlPublication,
)
from branespace.app.services.agents.runs.sequential.http.commands.metadata import (
    SequentialHttpDurableMetadataClassifier,
    SequentialHttpMetadataReadPurpose,
)
from branespace.app.services.agents.runs.sequential.http.commands.projections import (
    project_sequential_http_cancellation_control_result,
    project_sequential_http_outcome_unknown,
)
from branespace.app.services.agents.runs.sequential.preparation.initial.currentness import (
    SequentialRunConsumedLiveCustody,
)
from branespace.app.services.computer_executions.custody.gates import (
    ComputerExecutionProcessGates,
)
from branespace.bootstrap.home.paths import resolve_home
from branespace.data_layer.sqlite.agents.delegations.computer_operation_approvals import (
    SQLiteSequentialComputerOperationApprovalStore,
)
from branespace.data_layer.sqlite.agents.delegations.store import (
    SQLiteSequentialRunDelegationStore,
)
from branespace.data_layer.sqlite.database.manager import (
    connect_existing_database,
    database_path,
)
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
from branespace.kernel.domain.agents.construction.sequential_response_construction_command_results import (
    AgentRunSequentialResponseConstructionCommandResult,
    AgentRunSequentialResponseConstructionCommandResultState,
    revalidate_agent_run_sequential_response_construction_command_result,
)
from branespace.kernel.domain.agents.sequential.admission.sequential_command_results import (
    AgentRunSequentialCommandNamespace,
    AgentRunSequentialCommandResult,
    AgentRunSequentialCommandResultState,
    revalidate_agent_run_sequential_command_result,
)
from branespace.kernel.domain.agents.sequential.admission.sequential_http_idempotency import (
    SequentialHttpCancelIdempotencyInput,
)
from branespace.kernel.domain.agents.sequential.admission.sequential_run_delegations import (
    SequentialRunDelegation,
    SequentialRunDelegationState,
)
from branespace.kernel.domain.agents.sequential.computer.sequential_computer_operation_approvals import (
    SequentialComputerOperationApproval,
    SequentialComputerOperationApprovalInvalidationCode,
    SequentialComputerOperationApprovalState,
)

from .authority_scope import (
    authority_scope_resolves_to_home,
    constant_time_text_equal,
)
from .live_inspection import (
    SequentialHttpLiveInspectionProbe,
    _mint_sequential_http_live_inspection_probe,
)
from .production_owner import (
    SequentialHttpConsumedRunIdentity,
)

_LOCAL_HTTP_ORIGIN = "local.http"
_NO_EFFECT_RESULT_STATES = frozenset(
    {"already_terminal", "cancellation_in_progress", "revision_conflict", "unavailable"}
)


@dataclass(frozen=True, slots=True)
class _TerminalOutcome:
    state: (
        AgentRunSequentialCommandResultState
        | AgentRunSequentialResponseConstructionCommandResultState
    )
    job_id: str | None
    run_id: str | None
    delegation_id: str | None
    reason_code: str | None


class _TerminalSettlement:
    """Content-free owner settlement shared with a single live control."""

    __slots__ = ("_condition", "_outcome", "_settled")

    def __init__(self) -> None:
        self._condition = Condition()
        self._outcome: _TerminalOutcome | None = None
        self._settled = False

    def publish(self, result: AgentRunSequentialCommandResult) -> None:
        exact = revalidate_agent_run_sequential_command_result(result)
        if exact.command_namespace is not AgentRunSequentialCommandNamespace.START:
            raise ValueError(HTTP_OWNER_UNAVAILABLE)
        outcome = _TerminalOutcome(
            state=exact.state,
            job_id=exact.job_id,
            run_id=exact.run_id,
            delegation_id=exact.delegation_id,
            reason_code=exact.reason_code,
        )
        with self._condition:
            if self._settled:
                raise RuntimeError(HTTP_OWNER_UNAVAILABLE)
            self._outcome = outcome
            self._settled = True
            self._condition.notify_all()

    def _publish_response_construction(
        self,
        result: AgentRunSequentialResponseConstructionCommandResult,
        *,
        identity: SequentialHttpConsumedRunIdentity,
    ) -> None:
        """Settle from exact v2 input while retaining metadata only."""

        outcome: _TerminalOutcome | None = None
        exact: AgentRunSequentialResponseConstructionCommandResult | None = None
        failed = False
        try:
            if (
                type(result) is not AgentRunSequentialResponseConstructionCommandResult
                or type(identity) is not SequentialHttpConsumedRunIdentity
            ):
                raise ValueError
            exact = revalidate_agent_run_sequential_response_construction_command_result(result)
            if (
                not exact.lifecycle_present
                or exact.challenge_id != identity.challenge_id
                or exact.invocation_id != identity.invocation_id
                or exact.job_id != identity.job_id
                or exact.run_id != identity.run_id
                or exact.delegation_id != identity.delegation_id
            ):
                raise ValueError
            outcome = _TerminalOutcome(
                state=(
                    AgentRunSequentialCommandResultState.CANCELLED
                    if exact.state
                    is AgentRunSequentialResponseConstructionCommandResultState.CANCELLED
                    else exact.state
                ),
                job_id=exact.job_id,
                run_id=exact.run_id,
                delegation_id=exact.delegation_id,
                reason_code=exact.reason_code,
            )
        except BaseException:
            failed = True
        result = identity = exact = None  # type: ignore[assignment]
        if failed or outcome is None:
            outcome = None
            raise ValueError(HTTP_OWNER_UNAVAILABLE) from None
        with self._condition:
            if self._settled:
                outcome = None
                raise RuntimeError(HTTP_OWNER_UNAVAILABLE) from None
            self._outcome = outcome
            self._settled = True
            self._condition.notify_all()

    def close_unproven(self) -> None:
        with self._condition:
            if self._settled:
                return
            self._settled = True
            self._condition.notify_all()

    def wait(self) -> _TerminalOutcome | None:
        deadline = monotonic() + SEQUENTIAL_HTTP_CHALLENGE_SHUTDOWN_WAIT_SECONDS
        with self._condition:
            while not self._settled:
                remaining = deadline - monotonic()
                if remaining <= 0:
                    return None
                self._condition.wait(timeout=remaining)
            return self._outcome


class _ProductionSequentialHttpLiveRunControl:
    """Serialized exact cancellation plus the optional Run-owned Web presenter."""

    __slots__ = (
        "_app_home",
        "_authority_scope",
        "_classifier",
        "_condition",
        "_control",
        "_effect_outcome_unknown",
        "_effect_state",
        "_identity",
        "_presenter",
        "_settlement",
    )

    def __init__(
        self,
        *,
        app_home: Path,
        verified_authority_scope: str,
        identity: SequentialHttpConsumedRunIdentity,
        control: _SequentialAgentRunLiveCancellationControl,
        presenter: SequentialWebComputerOperationApprovalPresenter | None,
        metadata_classifier: SequentialHttpDurableMetadataClassifier,
        settlement: _TerminalSettlement,
    ) -> None:
        if (
            type(identity) is not SequentialHttpConsumedRunIdentity
            or type(control) is not _SequentialAgentRunLiveCancellationControl
            or (
                presenter is not None
                and type(presenter) is not SequentialWebComputerOperationApprovalPresenter
            )
            or type(settlement) is not _TerminalSettlement
            or not callable(getattr(metadata_classifier, "classify_cancellation", None))
        ):
            raise TypeError(HTTP_OWNER_UNAVAILABLE)
        self._identity = identity
        self._app_home = resolve_home(app_home)
        if not authority_scope_resolves_to_home(
            verified_authority_scope,
            app_home=self._app_home,
        ):
            raise TypeError(HTTP_OWNER_UNAVAILABLE)
        self._authority_scope = verified_authority_scope
        self._control = control
        if (
            control.app_home != self._app_home
            or control.job_id != identity.job_id
            or control.run_id != identity.run_id
            or control.delegation_id != identity.delegation_id
            or (
                presenter is not None
                and (
                    presenter.challenge_id != identity.challenge_id
                    or presenter.job_id != identity.job_id
                    or presenter.run_id != identity.run_id
                    or presenter.delegation_id != identity.delegation_id
                )
            )
        ):
            raise TypeError(HTTP_OWNER_UNAVAILABLE)
        self._presenter = presenter
        self._classifier = metadata_classifier
        self._settlement = settlement
        self._condition = Condition(Lock())
        self._effect_state = "open"
        self._effect_outcome_unknown = False

    @property
    def challenge_id(self) -> str:
        return self._identity.challenge_id

    @property
    def job_id(self) -> str:
        return self._identity.job_id

    @property
    def run_id(self) -> str:
        return self._identity.run_id

    @property
    def delegation_id(self) -> str:
        return self._identity.delegation_id

    def inspection_probe(self) -> SequentialHttpLiveInspectionProbe:
        host_uncertainty = self._control.prior_effect_or_commit_uncertainty_recorded()
        if type(host_uncertainty) is not bool:
            raise RuntimeError(HTTP_OWNER_UNAVAILABLE)
        with self._condition:
            control_uncertainty = self._effect_outcome_unknown or self._effect_state in {
                "operator_in_flight",
                "shutdown_in_flight",
            }
        prior_uncertainty = host_uncertainty or control_uncertainty
        attestation = None if self._presenter is None else self._presenter._inspection_attestation()
        if attestation is not None:
            if type(attestation) is not _SequentialWebComputerOperationInspectionAttestation:
                raise RuntimeError(HTTP_OWNER_UNAVAILABLE)
            try:
                attestation._revalidate()
            except Exception as exc:
                raise RuntimeError(HTTP_OWNER_UNAVAILABLE) from exc
            if (
                attestation.challenge_id != self.challenge_id
                or attestation.invocation_id != self._identity.invocation_id
                or attestation.job_id != self.job_id
                or attestation.run_id != self.run_id
                or attestation.delegation_id != self.delegation_id
                or attestation.worker_generation_id != self._control.worker_generation_id
                or attestation.presenter_session_id != self._presenter.presenter_session_id
            ):
                raise RuntimeError(HTTP_OWNER_UNAVAILABLE)
        presenter_uncertainty = (
            attestation is not None and attestation.prior_effect_or_commit_uncertainty_recorded
        )
        prior_uncertainty = prior_uncertainty or presenter_uncertainty
        pending_attestation = None if prior_uncertainty else attestation
        return _mint_sequential_http_live_inspection_probe(
            challenge_id=self.challenge_id,
            invocation_id=self._identity.invocation_id,
            job_id=self.job_id,
            run_id=self.run_id,
            delegation_id=self.delegation_id,
            authority_scope=self._authority_scope,
            host_generation_id=self._control.host_generation_id,
            worker_generation_id=self._control.worker_generation_id,
            prior_effect_or_commit_uncertainty_recorded=prior_uncertainty,
            live_web_presenter_session_id=(
                None if attestation is None else attestation.presenter_session_id
            ),
            pending_computer_approval_id=(
                None if pending_attestation is None else pending_attestation.approval_id
            ),
            pending_computer_approval_state=(
                None if pending_attestation is None else pending_attestation.approval_state
            ),
            pending_computer_approval_worker_generation_id=(
                None if pending_attestation is None else pending_attestation.worker_generation_id
            ),
            pending_computer_approval_presenter_session_id=(
                None if pending_attestation is None else pending_attestation.presenter_session_id
            ),
        )

    def get_computer_operation_approval(
        self,
        *,
        presenter_session_id: str,
    ) -> SequentialHttpOperationApprovalQueryResult:
        presenter = self._presenter
        if presenter is None:
            try:
                canonical_uuid("presenter_session_id", presenter_session_id)
            except TypeError, ValueError:
                return _query_result(SequentialHttpOperationApprovalQueryState.UNAVAILABLE)
            return _query_result(SequentialHttpOperationApprovalQueryState.NONE)
        try:
            return presenter.get_computer_operation_approval(
                presenter_session_id=presenter_session_id
            )
        except Exception:
            return _query_result(SequentialHttpOperationApprovalQueryState.OUTCOME_UNKNOWN)

    def decide_computer_operation_approval(
        self,
        command: SequentialHttpOperationApprovalDecisionCommand,
    ) -> SequentialHttpOperationApprovalDecisionResult:
        if type(command) is not SequentialHttpOperationApprovalDecisionCommand:
            raise TypeError(HTTP_OWNER_UNAVAILABLE)
        presenter = self._presenter
        if presenter is None:
            return _decision_result(
                command.approval_id,
                SequentialHttpOperationApprovalDecisionState.UNAVAILABLE,
            )
        try:
            return presenter.decide_computer_operation_approval(command)
        except Exception:
            return _decision_result(
                command.approval_id,
                SequentialHttpOperationApprovalDecisionState.OUTCOME_UNKNOWN,
            )

    def preflight_cancellation(
        self,
        command: SequentialHttpCancellationCommand,
        *,
        verified_authority_scope: str,
    ) -> SequentialHttpCancelIdempotencyInput:
        if (
            type(command) is not SequentialHttpCancellationCommand
            or type(verified_authority_scope) is not str
            or not constant_time_text_equal(
                verified_authority_scope,
                self._authority_scope,
            )
            or command.job_id != self.job_id
            or command.run_id != self.run_id
        ):
            raise ValueError(HTTP_OWNER_UNAVAILABLE)
        return SequentialHttpCancelIdempotencyInput(
            {
                "command_origin": _LOCAL_HTTP_ORIGIN,
                "authority_scope": self._authority_scope,
                "job_id": self.job_id,
                "run_id": self.run_id,
                "delegation_id": self.delegation_id,
                "expected_delegation_revision": command.expected_delegation_revision,
            }
        )

    def cancel(
        self,
        command: SequentialHttpCancellationCommand,
    ) -> AgentRunSequentialCommandResult:
        value = self.preflight_cancellation(
            command,
            verified_authority_scope=self._authority_scope,
        )
        if not self._claim_operator_effect():
            return self._project(
                value,
                state="unavailable",
                reason_code="cancellation_control_already_used",
            )
        state = "outcome_unknown"
        try:
            try:
                raw = self._control.cancel(
                    reason_code="operator_cancelled",
                    expected_delegation_revision=command.expected_delegation_revision,
                )
            except Exception:
                raw = SequentialCancellationResult(
                    state="outcome_unknown",
                    reason_code="outcome_unknown",
                )
            state, reason_code = self._settle_raw(
                raw,
                requested_reason="operator_cancelled",
            )
            return self._project(value, state=state, reason_code=reason_code)
        finally:
            self._finish_effect(
                no_effect=state in _NO_EFFECT_RESULT_STATES,
                outcome_unknown=state == "outcome_unknown",
            )

    def request_host_shutdown(self) -> None:
        if not self._claim_shutdown_effect():
            return
        state = "outcome_unknown"
        try:
            try:
                raw = self._control.cancel(reason_code="host_shutdown")
            except Exception:
                raw = SequentialCancellationResult(
                    state="outcome_unknown",
                    reason_code="outcome_unknown",
                )
            if type(raw) is SequentialCancellationResult and raw.state == "revoked":
                state = "revoked"
                try:
                    self._notify_run_cancelled(raw)
                except Exception:
                    presenter = self._presenter
                    if presenter is not None:
                        with suppress(Exception):
                            presenter.close()
            else:
                state, _reason_code = self._settle_raw(
                    raw,
                    requested_reason="host_shutdown",
                )
                presenter = self._presenter
                if presenter is not None:
                    with suppress(Exception):
                        presenter.request_host_shutdown()
        finally:
            self._finish_effect(
                no_effect=state in _NO_EFFECT_RESULT_STATES,
                outcome_unknown=state == "outcome_unknown",
            )

    def _claim_operator_effect(self) -> bool:
        with self._condition:
            if self._effect_state != "open":
                return False
            self._effect_state = "operator_in_flight"
            return True

    def _claim_shutdown_effect(self) -> bool:
        with self._condition:
            if self._effect_state != "open":
                return False
            self._effect_state = "shutdown_in_flight"
            return True

    def _finish_effect(self, *, no_effect: bool, outcome_unknown: bool) -> None:
        with self._condition:
            if outcome_unknown:
                self._effect_outcome_unknown = True
            self._effect_state = "open" if no_effect else "consumed"
            self._condition.notify_all()

    def _settle_raw(
        self,
        raw: object,
        *,
        requested_reason: str,
    ) -> tuple[str, str]:
        if type(raw) is not SequentialCancellationResult:
            return "outcome_unknown", "outcome_unknown"
        if raw.state == "revoked":
            notification_proven = True
            try:
                self._notify_run_cancelled(raw)
            except Exception:
                notification_proven = False
                presenter = self._presenter
                if presenter is not None:
                    with suppress(Exception):
                        presenter.close()
            outcome = self._settlement.wait()
            if (
                notification_proven
                and outcome is not None
                and outcome.state is AgentRunSequentialCommandResultState.CANCELLED
                and outcome.job_id == self.job_id
                and outcome.run_id == self.run_id
                and outcome.delegation_id == self.delegation_id
                and outcome.reason_code == requested_reason
            ):
                return "cancelled", requested_reason
            return "outcome_unknown", "outcome_unknown"
        if (
            raw.state
            in {
                "cancelled",
                "cancellation_in_progress",
                "revision_conflict",
                "already_terminal",
                "unavailable",
                "outcome_unknown",
            }
            and type(raw.reason_code) is str
            and raw.reason_code
        ):
            return raw.state, raw.reason_code
        return "outcome_unknown", "outcome_unknown"

    def _notify_run_cancelled(self, raw: SequentialCancellationResult) -> None:
        presenter = self._presenter
        if presenter is None:
            return
        query = presenter.get_computer_operation_approval(
            presenter_session_id=presenter.presenter_session_id
        )
        if query.state is SequentialHttpOperationApprovalQueryState.NONE:
            return
        if (
            query.state is not SequentialHttpOperationApprovalQueryState.PENDING
            or query.approval_id is None
            or type(raw.delegation_revision) is not int
        ):
            raise RuntimeError(HTTP_OWNER_UNAVAILABLE)
        with closing(connect_existing_database(database_path(self._app_home))) as connection:
            approval = SQLiteSequentialComputerOperationApprovalStore(connection).get_by_id(
                query.approval_id
            )
            delegation = SQLiteSequentialRunDelegationStore(connection).get(self.delegation_id)
        if not _exact_run_cancellation(
            approval=approval,
            delegation=delegation,
            identity=self._identity,
            expected_revision=raw.delegation_revision,
        ):
            raise RuntimeError(HTTP_OWNER_UNAVAILABLE)
        assert approval is not None
        presenter.notify_durable_run_cancellation(approval)

    def _project(
        self,
        value: SequentialHttpCancelIdempotencyInput,
        *,
        state: str,
        reason_code: str,
    ) -> AgentRunSequentialCommandResult:
        try:
            evidence = self._classifier.classify_cancellation(
                value=value,
                purpose=SequentialHttpMetadataReadPurpose.FRESH_CLASSIFICATION,
            )
            return project_sequential_http_cancellation_control_result(
                command_input=value,
                evidence=evidence,
                state=state,
                reason_code=reason_code,
            )
        except Exception:
            return project_sequential_http_outcome_unknown(
                command_input=value,
                evidence=None,
            )


class ProductionSequentialHttpConsumedRunExecutor:
    """Execute consumed HTTP custody and publish its live control before work."""

    __slots__ = (
        "_app_home",
        "_authority_scope",
        "_classifier",
        "_computer_process_gates",
        "_generated_artifact_handoff",
        "_model_input_capture",
    )

    def __init__(
        self,
        *,
        app_home: Path,
        verified_authority_scope: str,
        computer_process_gates: ComputerExecutionProcessGates,
        metadata_classifier: SequentialHttpDurableMetadataClassifier,
        generated_artifact_handoff: SequentialGeneratedArtifactHandoff,
        model_input_capture=None,
    ) -> None:
        if (
            not isinstance(app_home, Path)
            or not authority_scope_resolves_to_home(
                verified_authority_scope,
                app_home=resolve_home(app_home),
            )
            or type(computer_process_gates) is not ComputerExecutionProcessGates
            or not callable(getattr(metadata_classifier, "classify_cancellation", None))
            or type(generated_artifact_handoff) is not SequentialGeneratedArtifactHandoff
        ):
            raise TypeError(HTTP_OWNER_UNAVAILABLE)
        self._app_home = resolve_home(app_home)
        self._authority_scope = verified_authority_scope
        self._computer_process_gates = computer_process_gates
        self._classifier = metadata_classifier
        self._generated_artifact_handoff = generated_artifact_handoff
        self._model_input_capture = model_input_capture

    def execute_consumed_run(
        self,
        *,
        identity: SequentialHttpConsumedRunIdentity,
        live_custody: SequentialRunConsumedLiveCustody,
        live_control: SequentialHttpLiveControlPublication,
        activity_sink: _SequentialAgentActivitySink | None = None,
    ) -> AgentRunSequentialCommandResult:
        if (
            type(identity) is not SequentialHttpConsumedRunIdentity
            or type(live_custody) is not SequentialRunConsumedLiveCustody
            or type(live_control) is not SequentialHttpLiveControlPublication
        ):
            raise TypeError(HTTP_OWNER_UNAVAILABLE)
        try:
            exact_activity_sink = _require_sequential_agent_activity_sink(activity_sink)
        except TypeError:
            raise TypeError(HTTP_OWNER_UNAVAILABLE) from None
        cancellation_slot = _open_sequential_http_live_execution_slot()
        settlement = _TerminalSettlement()
        presenter: SequentialWebComputerOperationApprovalPresenter | None = None
        result: AgentRunSequentialCommandResult | None = None

        def approval_presenter_factory(
            prepared: _SequentialPreparedExecution,
            approval_identity: SequentialComputerOperationApprovalOwnerIdentity,
        ) -> SequentialWebComputerOperationApprovalPresenter | None:
            nonlocal presenter
            try:
                presenter = build_sequential_web_computer_operation_approval_presenter(
                    app_home=self._app_home,
                    challenge_id=identity.challenge_id,
                    identity=approval_identity,
                    computer=prepared.computer,
                )
            except SequentialComputerOperationApprovalUnavailable:
                presenter = None
            return presenter

        def publish_live_control(control: object, selected_presenter: object) -> None:
            if selected_presenter is not presenter:
                raise RuntimeError(HTTP_OWNER_UNAVAILABLE)
            if type(control) is not _SequentialAgentRunLiveCancellationControl:
                raise RuntimeError(HTTP_OWNER_UNAVAILABLE)
            composite = _ProductionSequentialHttpLiveRunControl(
                app_home=self._app_home,
                verified_authority_scope=self._authority_scope,
                identity=identity,
                control=control,
                presenter=presenter,
                metadata_classifier=self._classifier,
                settlement=settlement,
            )
            live_control.publish(composite)

        try:
            with closing(connect_existing_database(database_path(self._app_home))) as connection:
                operation_workspace = self._generated_artifact_handoff.expected_operation_workspace(
                    invocation_id=identity.invocation_id,
                )
                execution = _execute_consumed_sequential_agent_run_foreground(
                    live_custody=live_custody,
                    computer_process_gates=self._computer_process_gates,
                    event_reader=SQLiteEventStore(connection),
                    cancellation_slot=cancellation_slot,
                    approval_presenter_factory=approval_presenter_factory,
                    live_control_ready=publish_live_control,
                    activity_sink=exact_activity_sink,
                    output_workspace=operation_workspace,
                    model_input_capture=self._model_input_capture,
                )
            if execution.job_id != identity.job_id or execution.run_id != identity.run_id:
                raise RuntimeError(HTTP_OWNER_UNAVAILABLE)
            projected = project_sequential_execution_start_result(
                app_home=self._app_home,
                challenge_id=identity.challenge_id,
                invocation_id=identity.invocation_id,
                memory_mode=identity.memory_mode,
                execution=execution,
            )
            if projected.state is AgentRunSequentialCommandResultState.SUCCEEDED:
                self._generated_artifact_handoff.publish_proven_success(
                    invocation_id=identity.invocation_id,
                    job_id=identity.job_id,
                    run_id=identity.run_id,
                    artifacts=execution.generated_artifacts,
                )
            else:
                self._generated_artifact_handoff.abandon(
                    invocation_id=identity.invocation_id,
                )
            result = projected
            settlement.publish(result)
            return result
        finally:
            if result is None:
                settlement.close_unproven()
            if presenter is not None:
                with suppress(Exception):
                    presenter.close()
            with suppress(Exception):
                cancellation_slot._close_from_owner()


def _exact_run_cancellation(
    *,
    approval: SequentialComputerOperationApproval | None,
    delegation: SequentialRunDelegation | None,
    identity: SequentialHttpConsumedRunIdentity,
    expected_revision: int,
) -> bool:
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
        record["job_id"] == identity.job_id
        and record["run_id"] == identity.run_id
        and record["delegation_id"] == identity.delegation_id
        and delegation.scope.job_id == identity.job_id
        and delegation.scope.run_id == identity.run_id
        and delegation.delegation_id == identity.delegation_id
    )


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


__all__ = ("ProductionSequentialHttpConsumedRunExecutor",)
