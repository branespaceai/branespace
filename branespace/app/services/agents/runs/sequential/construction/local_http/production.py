"""Exact per-lane selected-v2 local.http production executor."""

from __future__ import annotations

from contextlib import suppress
from pathlib import Path
from typing import NoReturn

from branespace.app.services.agents.runs.sequential.construction.initial.challenge_contracts import (
    ApprovedSequentialRunResponseConstructionInitialChallenge,
)
from branespace.app.services.agents.runs.sequential.construction.production.thread_guard import (
    _open_sequential_response_construction_production_lock,
    _open_sequential_response_construction_production_thread_guard,
)
from branespace.app.services.agents.runs.sequential.construction.session.cleanup import (
    SequentialResponseConstructionSessionInitializationHandoff,
    SequentialRunResponseConstructionSessionCleanupCustody,
)
from branespace.app.services.agents.runs.sequential.construction.session.failure_cleanup import (
    _SequentialRunResponseConstructionPreLiveSessionCleanupCustody,
)
from branespace.app.services.agents.runs.sequential.construction.session.initialization import (
    SequentialResponseConstructionAgentSessionInitializationResult,
    _initialize_approved_sequential_response_construction_agent_session,
)
from branespace.app.services.agents.runs.sequential.execution.foreground.execution import (
    _open_sequential_agent_foreground_execution_owner,
    _open_sequential_http_live_execution_slot,
)
from branespace.app.services.agents.runs.sequential.http.challenge.live_control import (
    SequentialHttpLiveControlPublication,
)
from branespace.app.services.agents.runs.sequential.http.commands.metadata import (
    SequentialHttpDurableMetadataClassifier,
)
from branespace.app.services.agents.runs.sequential.http.construction.idempotency import (
    _KNOWN_FAILURE_STATES,
)
from branespace.app.services.agents.runs.sequential.http.construction.release_custody import (
    _SequentialHttpResponseConstructionStartReleaseCustody,
)
from branespace.app.services.agents.runs.sequential.http.construction.transport_destination import (
    _SequentialHttpResponseConstructionLaneProducer,
)
from branespace.app.services.agents.runs.sequential.http.owner.authority_scope import (
    authority_scope_resolves_to_home,
)
from branespace.app.services.agents.runs.sequential.http.owner.live_execution import (
    _TerminalSettlement,
)
from branespace.app.services.agents.runs.sequential.http.owner.production_owner import (
    SequentialHttpConsumedRunIdentity,
)
from branespace.app.services.computer_executions.custody.gates import (
    ComputerExecutionProcessGates,
)
from branespace.bootstrap.home.paths import resolve_home
from branespace.kernel.domain.agents.construction.sequential_response_construction_command_results import (
    AgentRunSequentialResponseConstructionCommandResult,
    AgentRunSequentialResponseConstructionCommandResultState,
)
from branespace.kernel.domain.agents.sequential.admission.sequential_http_idempotency import (
    SequentialHttpConstructionStartIdempotencyInput,
)

from .destination import (
    _open_local_http_response_construction_destination,
)
from .live_control import (
    _open_local_http_response_construction_live_control_hooks,
)
from .production_cleanup import (
    _settle_local_http_response_construction_control,
    _settle_local_http_response_construction_executor,
)
from .terminal import (
    _mark_local_http_terminal_resource_quarantined,
    _publish_local_http_known_terminal_result,
    _publish_local_http_outcome_unknown,
    _publish_local_http_session_terminal_outcome_unknown,
    _utc_now,
)

_EXECUTOR_GUARD = object()
_UNAVAILABLE = "selected v2 local.http production executor is unavailable."


class ProductionSequentialHttpResponseConstructionExecutor:
    """One lane-thread owner from exact approval through response publication."""

    __slots__ = (
        "_app_home",
        "_authority_scope",
        "_classifier",
        "_command_input",
        "_destination",
        "_execution",
        "_foreground",
        "_foreground_admission",
        "_gates",
        "_model_input_capture",
        "_identity",
        "_launch",
        "_launch_cleanup_transferred",
        "_live",
        "_live_hooks",
        "_live_slot",
        "_lock",
        "_operation",
        "_pending_result",
        "_pending_unknown",
        "_production_cleanup",
        "_projection_custody",
        "_release_custody",
        "_resource_quarantined",
        "_response_producer",
        "_session_cleanup",
        "_session_cleanup_acknowledged",
        "_session_cleanup_required_pending",
        "_session_cleanup_settled",
        "_session_approved",
        "_session_handoff",
        "_session_initialized_pending",
        "_session_live_control",
        "_session_pre_lifecycle_abandon_pending",
        "_session_reconciliation_pending",
        "_session_terminal_published",
        "_session_terminal_result",
        "_settlement",
        "_state",
        "_terminal_attempted",
        "_terminal_status",
        "_thread_guard",
    )
    __hash__ = None

    def __init__(
        self,
        *,
        _guard: object,
        app_home: Path,
        authority_scope: str,
        gates: ComputerExecutionProcessGates,
        classifier: SequentialHttpDurableMetadataClassifier,
        model_input_capture=None,
    ) -> None:
        if (
            _guard is not _EXECUTOR_GUARD
            or not isinstance(app_home, Path)
            or not authority_scope_resolves_to_home(
                authority_scope,
                app_home=resolve_home(app_home),
            )
            or type(gates) is not ComputerExecutionProcessGates
            or not all(
                callable(getattr(classifier, name, None))
                for name in ("classify_start", "classify_cancellation")
            )
        ):
            del _guard, app_home, authority_scope, gates, classifier
            raise TypeError(_UNAVAILABLE) from None
        self._thread_guard = _open_sequential_response_construction_production_thread_guard()
        self._lock = _open_sequential_response_construction_production_lock(
            thread_guard=self._thread_guard,
            reentrant=True,
        )
        self._app_home = resolve_home(app_home)
        self._authority_scope = authority_scope
        self._gates = gates
        self._classifier = classifier
        self._model_input_capture = model_input_capture
        self._state = "new"
        self._destination = None
        self._execution = None
        self._session_handoff = None
        self._session_initialized_pending = False
        self._session_approved = None
        self._session_live_control = None
        self._session_cleanup = None
        self._session_cleanup_acknowledged = False
        self._session_cleanup_required_pending = False
        self._session_cleanup_settled = False
        self._session_pre_lifecycle_abandon_pending = False
        self._session_reconciliation_pending = False
        self._session_terminal_result = None
        self._session_terminal_published = False
        self._live = None
        self._identity = None
        self._foreground = None
        self._foreground_admission = None
        self._launch = None
        self._launch_cleanup_transferred = False
        self._projection_custody = None
        self._production_cleanup = None
        self._live_slot = None
        self._live_hooks = None
        self._settlement = None
        self._response_producer = None
        self._command_input = None
        self._release_custody = None
        self._operation = None
        self._pending_result = None
        self._pending_unknown = False
        self._terminal_attempted = False
        self._terminal_status = None
        self._resource_quarantined = False

    def start(
        self,
        *,
        approved: ApprovedSequentialRunResponseConstructionInitialChallenge,
        command_input: SequentialHttpConstructionStartIdempotencyInput,
        release_custody: _SequentialHttpResponseConstructionStartReleaseCustody,
        live_control: SequentialHttpLiveControlPublication,
        response_producer: _SequentialHttpResponseConstructionLaneProducer,
    ) -> None:
        """Consume one exact approval and publish only into the preopened response lane."""

        invalid = False
        try:
            _require_start_inputs(
                self,
                approved=approved,
                command_input=command_input,
                release_custody=release_custody,
                live_control=live_control,
                response_producer=response_producer,
            )
        except BaseException:
            invalid = True
        if invalid:
            self = approved = command_input = release_custody = None  # type: ignore[assignment]
            live_control = response_producer = None  # type: ignore[assignment]
            raise TypeError(_UNAVAILABLE) from None
        destination = None
        destination_failed = False
        try:
            destination = _open_local_http_response_construction_destination(
                command_input=command_input,
                release_custody=release_custody,
                response_producer=response_producer,
            )
            destination._bind_source(source=self)
        except BaseException:
            destination_failed = True
        if destination_failed or destination is None:
            with suppress(BaseException):
                _publish_local_http_outcome_unknown(
                    command_input=command_input,
                    producer=response_producer,
                )
            approved = command_input = release_custody = None  # type: ignore[assignment]
            live_control = response_producer = destination = None  # type: ignore[assignment]
            return
        with self._lock:
            self._thread_guard.require_current()
            if self._state != "new":
                raise RuntimeError(_UNAVAILABLE) from None
            self._destination = destination
            self._command_input = command_input
            self._release_custody = release_custody
            self._response_producer = response_producer
            self._state = "starting"
        failed = False
        try:
            _start_approved_executor(
                self,
                approved=approved,
                live_control=live_control,
            )
        except BaseException:
            failed = True
        approved = live_control = None  # type: ignore[assignment]
        if failed:
            with self._lock:
                self._pending_unknown = (
                    self._session_handoff is None and self._terminal_status is None
                )
                self._state = "settling"
        try:
            _drive_executor_settlement(self)
        except BaseException:
            with self._lock:
                self._state = "settling"

    def abandon(self) -> None:
        closed = _close_executor_attempt(self)
        self = None  # type: ignore[assignment]
        if not closed:
            raise RuntimeError(_UNAVAILABLE) from None

    def close(self) -> None:
        closed = _close_executor_attempt(self)
        self = None  # type: ignore[assignment]
        if not closed:
            raise RuntimeError(_UNAVAILABLE) from None

    def __copy__(self) -> NoReturn:
        raise TypeError(_UNAVAILABLE) from None

    def __deepcopy__(self, _memo: object) -> NoReturn:
        raise TypeError(_UNAVAILABLE) from None

    def __reduce__(self) -> NoReturn:
        raise TypeError(_UNAVAILABLE) from None

    def __reduce_ex__(self, _protocol: int) -> NoReturn:
        raise TypeError(_UNAVAILABLE) from None

    def __repr__(self) -> str:
        return "<selected v2 local.http production executor material=redacted>"


def _open_production_sequential_http_response_construction_executor(
    *,
    app_home: Path,
    verified_authority_scope: str,
    computer_process_gates: ComputerExecutionProcessGates,
    metadata_classifier: SequentialHttpDurableMetadataClassifier,
    model_input_capture=None,
) -> ProductionSequentialHttpResponseConstructionExecutor:
    owner = None
    failed = False
    try:
        owner = ProductionSequentialHttpResponseConstructionExecutor(
            _guard=_EXECUTOR_GUARD,
            app_home=app_home,
            authority_scope=verified_authority_scope,
            gates=computer_process_gates,
            classifier=metadata_classifier,
            model_input_capture=model_input_capture,
        )
    except BaseException:
        failed = True
    del app_home, verified_authority_scope, computer_process_gates, metadata_classifier
    if failed or owner is None:
        raise TypeError(_UNAVAILABLE) from None
    return owner


def _close_executor_attempt(
    owner: ProductionSequentialHttpResponseConstructionExecutor,
) -> bool:
    try:
        owner._thread_guard.require_current()
        with owner._lock:
            owner._thread_guard.require_current()
            if owner._state == "closed":
                return True
            if owner._state == "new":
                owner._state = "closed"
                _scrub_closed_executor(owner)
                return True
        _drive_executor_settlement(owner)
        with owner._lock:
            owner._thread_guard.require_current()
            return owner._state == "closed"
    except BaseException:
        return False


def _start_approved_executor(
    owner: ProductionSequentialHttpResponseConstructionExecutor,
    *,
    approved: ApprovedSequentialRunResponseConstructionInitialChallenge,
    live_control: SequentialHttpLiveControlPublication,
) -> None:
    handoff = SequentialResponseConstructionSessionInitializationHandoff()
    with owner._lock:
        owner._session_handoff = handoff
        owner._session_approved = approved
        owner._session_live_control = live_control
        owner._session_reconciliation_pending = True
    _reconcile_retained_session_initialization(owner)


def _reconcile_retained_session_initialization(
    owner: ProductionSequentialHttpResponseConstructionExecutor,
) -> None:
    with owner._lock:
        owner._thread_guard.require_current()
        if not owner._session_reconciliation_pending:
            return
        approved = owner._session_approved
        handoff = owner._session_handoff
    if (
        type(approved) is not ApprovedSequentialRunResponseConstructionInitialChallenge
        or type(handoff) is not SequentialResponseConstructionSessionInitializationHandoff
    ):
        raise RuntimeError(_UNAVAILABLE) from None
    result = _initialize_approved_sequential_response_construction_agent_session(
        approved=approved,
        handoff=handoff,
    )
    _apply_session_initialization_result(owner, result=result)


def _apply_session_initialization_result(
    owner: ProductionSequentialHttpResponseConstructionExecutor,
    *,
    result: SequentialResponseConstructionAgentSessionInitializationResult,
) -> None:
    if type(result) is not SequentialResponseConstructionAgentSessionInitializationResult:
        raise RuntimeError(_UNAVAILABLE) from None
    handoff = owner._session_handoff
    if result.state == "initialized":
        live_control = owner._session_live_control
        if (
            type(handoff) is not SequentialResponseConstructionSessionInitializationHandoff
            or type(live_control) is not SequentialHttpLiveControlPublication
        ):
            raise RuntimeError(_UNAVAILABLE) from None
        with owner._lock:
            owner._session_reconciliation_pending = False
            owner._session_initialized_pending = True
            owner._session_approved = None
        return
    if result.state == "cleanup_required":
        with owner._lock:
            owner._session_reconciliation_pending = False
            owner._session_cleanup_required_pending = True
            owner._session_approved = None
            owner._session_live_control = None
            owner._state = "settling"
        _adopt_retained_session_cleanup_required(owner)
        return
    if result.state == "invalidated":
        from branespace.app.services.agents.runs.sequential.construction.production.command_projection import (
            project_sequential_response_construction_pre_lifecycle_result,
        )

        owner._pending_result = project_sequential_response_construction_pre_lifecycle_result(
            state=AgentRunSequentialResponseConstructionCommandResultState.APPROVAL_DENIED,
            challenge=result.invalidated_challenge,
        )
        owner._session_reconciliation_pending = False
        owner._session_approved = None
        owner._session_live_control = None
    elif result.state == "unavailable":
        from branespace.app.services.agents.runs.sequential.construction.production.command_projection import (
            project_sequential_response_construction_pre_lifecycle_result,
        )

        owner._pending_result = project_sequential_response_construction_pre_lifecycle_result(
            state=AgentRunSequentialResponseConstructionCommandResultState.UNAVAILABLE,
        )
        owner._session_reconciliation_pending = False
        owner._session_pre_lifecycle_abandon_pending = True
        owner._session_live_control = None
    else:
        # A generic initialization uncertainty may hide a committed lifecycle.
        # Retain the exact handoff and publish nothing until recovery classifies it.
        owner._pending_unknown = False
    if result.state == "invalidated":
        owner._session_handoff = None
    owner._state = "settling"


def _adopt_retained_session_cleanup_required(
    owner: ProductionSequentialHttpResponseConstructionExecutor,
) -> None:
    with owner._lock:
        owner._thread_guard.require_current()
        if not owner._session_cleanup_required_pending:
            return
        handoff = owner._session_handoff
    if type(handoff) is not SequentialResponseConstructionSessionInitializationHandoff:
        raise RuntimeError(_UNAVAILABLE) from None
    cleanup = handoff.claim_cleanup_required()
    if type(cleanup) not in {
        SequentialRunResponseConstructionSessionCleanupCustody,
        _SequentialRunResponseConstructionPreLiveSessionCleanupCustody,
    }:
        raise RuntimeError(_UNAVAILABLE) from None
    with owner._lock:
        if owner._session_cleanup is None:
            owner._session_cleanup = cleanup
        elif owner._session_cleanup is not cleanup:
            raise RuntimeError(_UNAVAILABLE) from None
    handoff.acknowledge_cleanup_required(cleanup)
    with owner._lock:
        if owner._session_cleanup is cleanup and owner._session_handoff is handoff:
            owner._session_cleanup_acknowledged = True
            owner._session_cleanup_required_pending = False


def _adopt_initialized_live(
    owner: ProductionSequentialHttpResponseConstructionExecutor,
    *,
    handoff: SequentialResponseConstructionSessionInitializationHandoff,
    live_control: SequentialHttpLiveControlPublication,
) -> None:
    destination = owner._destination
    if owner._live is None:
        live = handoff.claim_initialized()
        destination._deposit_initialized_live(source=owner, live=live)
        destination._publish_initialized_live(source=owner)
        live = destination._claim_initialized_live(source=owner)
        live._require_command_origin_for_production_owner(expected="local.http")
        facts = live._claim_identity_facts()
        identity = SequentialHttpConsumedRunIdentity(
            challenge_id=facts.challenge_id,
            invocation_id=facts.invocation_id,
            job_id=facts.job_id,
            run_id=facts.run_id,
            delegation_id=facts.delegation_id,
            memory_mode=facts.memory_mode,
        )
        if (
            facts.command_origin != "local.http"
            or identity.challenge_id != owner._command_input.challenge_id
            or identity.invocation_id != owner._command_input.invocation_id
        ):
            raise RuntimeError(_UNAVAILABLE) from None
        with owner._lock:
            owner._live = live
            owner._identity = identity
    live = owner._live
    identity = owner._identity
    if owner._live_slot is None:
        slot = _open_sequential_http_live_execution_slot()
        settlement = _TerminalSettlement()
        with owner._lock:
            owner._live_slot = slot
            owner._settlement = settlement
    slot = owner._live_slot
    settlement = owner._settlement
    if (slot is None) != (settlement is None):
        raise RuntimeError(_UNAVAILABLE) from None
    if owner._live_hooks is None:
        hooks = _open_local_http_response_construction_live_control_hooks(
            app_home=owner._app_home,
            authority_scope=owner._authority_scope,
            identity=identity,
            classifier=owner._classifier,
            settlement=settlement,
            live_publication=live_control,
        )
        with owner._lock:
            owner._live_hooks = hooks
    hooks = owner._live_hooks
    if owner._foreground is None:
        foreground = _open_sequential_agent_foreground_execution_owner(
            cancellation_slot=slot,
            approval_presenter_factory=hooks.approval_presenter_factory,
            live_control_ready=hooks.live_control_ready,
            model_input_capture=owner._model_input_capture,
        )
        with owner._lock:
            owner._foreground = foreground
    if owner._launch is None:
        from branespace.app.services.agents.runs.sequential.construction.production.launch_owner import (
            _open_sequential_response_construction_production_launch_owner,
        )

        launch = _open_sequential_response_construction_production_launch_owner()
        with owner._lock:
            owner._launch = launch
    destination._bind(
        source=owner,
        live=live,
        identity=identity,
        foreground=owner._foreground,
        launch=owner._launch,
        settlement=owner._settlement,
    )
    with owner._lock:
        owner._foreground_admission = destination._foreground_admission(
            foreground=owner._foreground,
        )
        owner._state = "active"
    if handoff._state != "acknowledged":
        handoff.acknowledge_initialized(live)
    destination._acknowledge_initialized_live(source=owner, live=live)
    with owner._lock:
        if owner._session_handoff is handoff:
            owner._session_handoff = None
            owner._session_live_control = None


def _drive_executor_settlement(
    owner: ProductionSequentialHttpResponseConstructionExecutor,
) -> None:
    owner._thread_guard.require_current()
    from .execution import (
        _resume_retained_initialized_local_http_response_construction,
        _settle_retained_local_http_operation,
    )

    _adopt_retained_session_cleanup_required(owner)
    _reconcile_retained_session_initialization(owner)
    _resume_retained_initialized_local_http_response_construction(owner)
    _settle_retained_local_http_operation(owner)
    resources_settled = _settle_local_http_response_construction_executor(owner)
    if not resources_settled:
        with owner._lock:
            owner._state = "settling"
        return
    _publish_pending_terminal(owner)
    if owner._terminal_status is None and owner._pending_unknown:
        _publish_unknown_terminal(owner)
    if not _acknowledge_session_cleanup_projection(owner):
        with owner._lock:
            owner._state = "settling"
        return
    if not _settle_local_http_response_construction_control(owner):
        with owner._lock:
            owner._state = "settling"
        return
    with owner._lock:
        owner._state = "closed"
        _scrub_closed_executor(owner)


def _publish_pending_terminal(
    owner: ProductionSequentialHttpResponseConstructionExecutor,
) -> None:
    if owner._session_cleanup_settled and owner._session_handoff is not None:
        if owner._session_terminal_result is None:
            owner._session_terminal_result = (
                owner._session_handoff.claim_cleanup_terminal_projection()
            )
        _publish_session_cleanup_terminal_projection(owner)
        return
    result = owner._pending_result
    if type(result) is not AgentRunSequentialResponseConstructionCommandResult:
        return
    if owner._resource_quarantined and not result.resource_quarantined:
        result = _mark_local_http_terminal_resource_quarantined(result)
        owner._pending_result = result
    state = result.state
    if state is AgentRunSequentialResponseConstructionCommandResultState.OUTCOME_UNKNOWN:
        owner._pending_result = None
        owner._pending_unknown = True
        return
    if state not in _KNOWN_FAILURE_STATES:
        owner._pending_result = None
        owner._pending_unknown = True
        return
    owner._terminal_attempted = True
    try:
        status = _publish_local_http_known_terminal_result(
            result=result,
            command_input=owner._command_input,
            release_custody=owner._release_custody,
            producer=owner._response_producer,
            now=_utc_now(),
            identity=owner._identity if result.lifecycle_present else None,
            settlement=owner._settlement if result.lifecycle_present else None,
        )
    except BaseException:
        status = AgentRunSequentialResponseConstructionCommandResultState.OUTCOME_UNKNOWN
    owner._terminal_status = status
    owner._pending_result = None


def _publish_session_cleanup_terminal_projection(
    owner: ProductionSequentialHttpResponseConstructionExecutor,
) -> None:
    result = owner._session_terminal_result
    if (
        owner._session_terminal_published
        or type(result) is not AgentRunSequentialResponseConstructionCommandResult
    ):
        return
    status: AgentRunSequentialResponseConstructionCommandResultState | None = None
    if (
        result.state is AgentRunSequentialResponseConstructionCommandResultState.OUTCOME_UNKNOWN
        and result.lifecycle_present
    ):
        try:
            status = _publish_local_http_session_terminal_outcome_unknown(
                result=result,
                command_input=owner._command_input,
                producer=owner._response_producer,
            )
        except BaseException:
            return
    elif not result.lifecycle_present and result.state in _KNOWN_FAILURE_STATES:
        owner._terminal_attempted = True
        try:
            status = _publish_local_http_known_terminal_result(
                result=result,
                command_input=owner._command_input,
                release_custody=owner._release_custody,
                producer=owner._response_producer,
                now=_utc_now(),
            )
        except BaseException:
            return
    if type(status) is not AgentRunSequentialResponseConstructionCommandResultState:
        return
    with owner._lock:
        if owner._session_terminal_result is result:
            owner._terminal_status = status
            owner._session_terminal_published = True


def _publish_unknown_terminal(
    owner: ProductionSequentialHttpResponseConstructionExecutor,
) -> None:
    owner._terminal_attempted = True
    try:
        status = _publish_local_http_outcome_unknown(
            command_input=owner._command_input,
            producer=owner._response_producer,
        )
    except BaseException:
        status = AgentRunSequentialResponseConstructionCommandResultState.OUTCOME_UNKNOWN
    owner._terminal_status = status
    owner._pending_unknown = False


def _acknowledge_session_cleanup_projection(
    owner: ProductionSequentialHttpResponseConstructionExecutor,
) -> bool:
    if owner._session_terminal_result is not None and owner._session_handoff is not None:
        if not owner._session_terminal_published:
            return False
        try:
            owner._session_handoff.acknowledge_cleanup_terminal_projection(
                owner._session_terminal_result,
            )
        except BaseException:
            return False
        owner._session_terminal_result = None
        owner._session_handoff = None
        owner._session_cleanup = None
        owner._session_cleanup_acknowledged = False
        owner._session_cleanup_required_pending = False
        owner._session_cleanup_settled = False
        owner._session_terminal_published = False
    return True


def _require_start_inputs(
    owner: object,
    *,
    approved: object,
    command_input: object,
    release_custody: object,
    live_control: object,
    response_producer: object,
) -> None:
    if (
        type(owner) is not ProductionSequentialHttpResponseConstructionExecutor
        or type(approved) is not ApprovedSequentialRunResponseConstructionInitialChallenge
        or type(command_input) is not SequentialHttpConstructionStartIdempotencyInput
        or type(release_custody) is not _SequentialHttpResponseConstructionStartReleaseCustody
        or type(live_control) is not SequentialHttpLiveControlPublication
        or type(response_producer) is not _SequentialHttpResponseConstructionLaneProducer
        or not approved._admits_local_http_start(
            app_home=owner._app_home,
            command_input=command_input,
        )
        or not release_custody._admits_response_construction_operation(command_input)
        or not response_producer._admits_command_input(command_input)
    ):
        raise TypeError(_UNAVAILABLE) from None
    owner._thread_guard.require_current()
    with owner._lock:
        owner._thread_guard.require_current()
        if owner._state != "new":
            raise RuntimeError(_UNAVAILABLE) from None


def _scrub_closed_executor(
    owner: ProductionSequentialHttpResponseConstructionExecutor,
) -> None:
    owner._app_home = None
    owner._authority_scope = None
    owner._gates = None
    owner._classifier = None
    owner._command_input = None
    owner._release_custody = None
    owner._response_producer = None
    owner._session_handoff = None
    owner._session_initialized_pending = False
    owner._session_approved = None
    owner._session_live_control = None
    owner._session_cleanup = None
    owner._session_cleanup_acknowledged = False
    owner._session_cleanup_required_pending = False
    owner._session_cleanup_settled = False
    owner._session_pre_lifecycle_abandon_pending = False
    owner._session_reconciliation_pending = False
    owner._session_terminal_result = None
    owner._session_terminal_published = False
    owner._live = None
    owner._identity = None
    owner._foreground = None
    owner._foreground_admission = None
    owner._launch = None
    owner._launch_cleanup_transferred = False
    owner._projection_custody = None
    owner._production_cleanup = None
    owner._live_slot = None
    owner._live_hooks = None
    owner._settlement = None
    owner._destination = None
    owner._execution = None
    owner._operation = None
    owner._pending_result = None
    owner._pending_unknown = False


__all__: tuple[str, ...] = ()
