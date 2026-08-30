"""Process-local manager for challenge-affine HTTP sequential owner lanes.

The request pool indexes only opaque challenge/job identifiers to dedicated
owner lanes. Sensitive packets are returned once and never enter an index,
durable record, log, or duplicate response. The closed lane vocabulary lives
in :mod:`http_challenge_lane`; the sole callable custody is an exact redacted
process-local wrapper for optional Core-owned transient activity.
"""

from __future__ import annotations

import math
from collections.abc import Mapping
from threading import Event, Lock
from time import monotonic
from typing import Any, NoReturn

from branespace.app.services.agent_runs.sequential.http_challenge_contracts import (
    HTTP_OWNER_UNAVAILABLE,
    SEQUENTIAL_HTTP_CHALLENGE_OWNER_ABANDON_RETRY_SECONDS,
    SEQUENTIAL_HTTP_CHALLENGE_OWNER_MAX_PRESTART_SECONDS,
    SEQUENTIAL_HTTP_CHALLENGE_OWNER_MAX_WAKE_SECONDS,
    SEQUENTIAL_HTTP_CHALLENGE_OWNER_SETTLEMENT_MAX_ATTEMPTS,
    SEQUENTIAL_HTTP_CHALLENGE_SHUTDOWN_WAIT_SECONDS,
    SequentialHttpCancellationCommand,
    SequentialHttpCancellationDurablePreflightReader,
    SequentialHttpCancellationDurablePreflightResult,
    SequentialHttpCancellationDurablePreflightState,
    SequentialHttpChallengeAbandonReason,
    SequentialHttpChallengeCancellationDisposition,
    SequentialHttpChallengeCancellationError,
    SequentialHttpChallengeLaneState,
    SequentialHttpChallengeOwnershipDisposition,
    SequentialHttpChallengeOwnerShutdownError,
    SequentialHttpChallengeOwnerUnavailableError,
    SequentialHttpChallengePreparationResult,
    SequentialHttpChallengeShutdownEvidence,
    SequentialHttpChallengeStartDisposition,
    SequentialHttpChallengeStartError,
    SequentialHttpInitialApprovalCommand,
    SequentialHttpInitialApprovalOutcome,
    SequentialHttpLiveRunControl,
    SequentialHttpOperationApprovalDecisionCommand,
    SequentialHttpOperationApprovalDecisionResult,
    SequentialHttpOperationApprovalDecisionState,
    SequentialHttpOperationApprovalQueryResult,
    SequentialHttpOperationApprovalQueryState,
    SequentialHttpResponseConstructionChallengePreparationResult,
    SequentialHttpResponseConstructionInitialApprovalCommand,
    SequentialHttpResponseConstructionStartCommand,
    SequentialHttpStartCommand,
    bounded_seconds,
    canonical_uuid,
    default_utc_now,
    revalidate_command_result,
    revalidate_prepare_request,
    revalidate_response_construction_challenge_preparation,
    revalidate_response_construction_prepare_request,
    unavailable_sequential_http_initial_approval_result,
)
from branespace.app.services.agent_runs.sequential.http_challenge_idempotency_gates import (
    SequentialHttpCancellationPreflight,
    SequentialHttpResponseConstructionStartPreflight,
    SequentialHttpStartPreflight,
    _new_cancellation_preflight,
    _validated_response_construction_start_key,
    _validated_start_key,
)
from branespace.app.services.agent_runs.sequential.http_challenge_lane import (
    SequentialHttpChallengeOwner,
    SequentialHttpChallengeOwnerFactory,
    _SequentialHttpChallengeLane,
    _TypedReply,
)
from branespace.app.services.agent_runs.sequential.http_challenge_lane_contracts import (
    _SequentialHttpConversationPreparation,
)
from branespace.app.services.agent_runs.sequential.http_challenge_live_control import (
    SequentialHttpLiveControlPublication,
)
from branespace.app.services.agent_runs.sequential.http_command_idempotency import (
    SequentialHttpIdempotencyCoordinator,
    SequentialHttpIdempotencyReservationEvidence,
    validate_sequential_http_idempotency_key,
)
from branespace.app.services.agent_runs.sequential.http_live_inspection import (
    SQLiteSequentialHttpLiveInspector,
)
from branespace.app.services.agent_runs.sequential.http_response_construction_idempotency import (
    SequentialHttpConstructionIdempotencyReservationEvidence,
)
from branespace.app.services.agent_runs.sequential.http_response_construction_transport_destination import (
    _SequentialHttpResponseConstructionLaneProducer,
)
from branespace.app.services.agent_runs.sequential.inspection import (
    SequentialAgentRunInspection,
)
from branespace.app.services.agent_runs.sequential.transient_activity import (
    _require_sequential_agent_activity_sink,
    _SequentialAgentActivitySink,
)
from branespace.kernel.domain.agents.sequential_command_results import (
    AgentRunSequentialCommandNamespace,
    AgentRunSequentialCommandResult,
)
from branespace.kernel.domain.agents.sequential_http_idempotency import (
    SequentialHttpConstructionStartIdempotencyInput,
)
from branespace.kernel.domain.agents.sequential_response_construction_challenge_plans import (
    SequentialRunResponseConstructionPrepareRequest,
)
from branespace.kernel.domain.agents.sequential_run_challenges import (
    SequentialRunApprovalDecisionResult,
    SequentialRunPrepareRequest,
)

_MAX_NONLIVE_CANCELLATION_PREFLIGHTS = 256


class SequentialHttpChallengeCustodyManager:
    """Bounded process-local registry of one dedicated lane per challenge."""

    __slots__ = (
        "_abandon_retry_seconds",
        "_admitting",
        "_challenges",
        "_cancellation_preflight_reader",
        "_factory",
        "_jobs",
        "_lanes",
        "_lanes_closed",
        "_lanes_started",
        "_lock",
        "_max_wake_seconds",
        "_monotonic_now",
        "_nonlive_cancellation_preflights",
        "_response_construction_factory",
        "_settlement_failures",
        "_settled_lanes",
        "_settlement_max_attempts",
        "_shutdown_wait_seconds",
        "_shutdown_event",
        "_utc_now",
    )

    def __init__(
        self,
        *,
        owner_factory: SequentialHttpChallengeOwnerFactory,
        response_construction_owner_factory: SequentialHttpChallengeOwnerFactory | None = None,
        cancellation_preflight_reader: SequentialHttpCancellationDurablePreflightReader,
        utc_now: Any | None = None,
        monotonic_now: Any = monotonic,
        max_wake_seconds: float = SEQUENTIAL_HTTP_CHALLENGE_OWNER_MAX_WAKE_SECONDS,
        abandon_retry_seconds: float = SEQUENTIAL_HTTP_CHALLENGE_OWNER_ABANDON_RETRY_SECONDS,
        settlement_max_attempts: int = (SEQUENTIAL_HTTP_CHALLENGE_OWNER_SETTLEMENT_MAX_ATTEMPTS),
        shutdown_wait_seconds: float = SEQUENTIAL_HTTP_CHALLENGE_SHUTDOWN_WAIT_SECONDS,
    ) -> None:
        if not callable(getattr(owner_factory, "create_owner", None)):
            raise TypeError(HTTP_OWNER_UNAVAILABLE)
        if response_construction_owner_factory is not None and not callable(
            getattr(response_construction_owner_factory, "create_owner", None)
        ):
            raise TypeError(HTTP_OWNER_UNAVAILABLE)
        if not callable(getattr(cancellation_preflight_reader, "preflight_cancellation", None)):
            raise TypeError(HTTP_OWNER_UNAVAILABLE)
        self._factory = owner_factory
        self._response_construction_factory = response_construction_owner_factory
        self._cancellation_preflight_reader = cancellation_preflight_reader
        self._utc_now = default_utc_now if utc_now is None else utc_now
        self._monotonic_now = monotonic_now
        if not callable(self._utc_now) or not callable(self._monotonic_now):
            raise TypeError(HTTP_OWNER_UNAVAILABLE)
        self._max_wake_seconds = bounded_seconds(
            "max_wake_seconds",
            max_wake_seconds,
            maximum=SEQUENTIAL_HTTP_CHALLENGE_OWNER_MAX_WAKE_SECONDS,
        )
        self._abandon_retry_seconds = bounded_seconds(
            "abandon_retry_seconds",
            abandon_retry_seconds,
            maximum=SEQUENTIAL_HTTP_CHALLENGE_OWNER_MAX_WAKE_SECONDS,
        )
        if (
            type(settlement_max_attempts) is not int
            or settlement_max_attempts < 1
            or settlement_max_attempts > 10
        ):
            raise ValueError(HTTP_OWNER_UNAVAILABLE)
        self._settlement_max_attempts = settlement_max_attempts
        self._shutdown_wait_seconds = bounded_seconds(
            "shutdown_wait_seconds",
            shutdown_wait_seconds,
            maximum=SEQUENTIAL_HTTP_CHALLENGE_SHUTDOWN_WAIT_SECONDS,
        )
        self._lock = Lock()
        self._admitting = True
        self._lanes: set[_SequentialHttpChallengeLane] = set()
        self._challenges: dict[str, _SequentialHttpChallengeLane] = {}
        self._jobs: dict[str, _SequentialHttpChallengeLane] = {}
        self._nonlive_cancellation_preflights: set[SequentialHttpCancellationPreflight] = set()
        self._lanes_started = 0
        self._lanes_closed = 0
        self._settlement_failures = 0
        self._settled_lanes: dict[_SequentialHttpChallengeLane, bool] = {}
        self._shutdown_event = Event()

    def prepare(
        self,
        request: SequentialRunPrepareRequest,
    ) -> SequentialHttpChallengePreparationResult:
        """Create a lane and return sensitive preparation material exactly once."""

        return self._prepare_initial(revalidate_prepare_request(request))

    def prepare_conversation(
        self,
        request: SequentialRunPrepareRequest,
        *,
        artifact_inputs: tuple[Mapping[str, Any], ...] = (),
    ) -> SequentialHttpChallengePreparationResult:
        """Create a lane through the process-local session-owned request route."""

        return self._prepare_initial(
            _SequentialHttpConversationPreparation(
                request=revalidate_prepare_request(request),
                artifact_inputs=artifact_inputs,
            )
        )

    def _prepare_initial(
        self,
        request: SequentialRunPrepareRequest | _SequentialHttpConversationPreparation,
    ) -> SequentialHttpChallengePreparationResult:
        reply: _TypedReply[SequentialHttpChallengePreparationResult] = _TypedReply()
        lane = _SequentialHttpChallengeLane(
            manager=self,
            factory=self._factory,
            request=request,
            preparation_reply=reply,
            utc_now=self._utc_now,
            max_wake_seconds=self._max_wake_seconds,
            abandon_retry_seconds=self._abandon_retry_seconds,
            settlement_max_attempts=self._settlement_max_attempts,
        )
        with self._lock:
            self._require_admitting_locked()
            self._reap_dead_lanes_locked()
            self._lanes.add(lane)
            self._lanes_started += 1
        try:
            lane.start()
        except BaseException:
            with self._lock:
                self._lanes.discard(lane)
                self._lanes_started -= 1
            raise
        return self._take_reply(reply)

    def prepare_response_construction(
        self,
        request: SequentialRunResponseConstructionPrepareRequest,
    ) -> SequentialHttpResponseConstructionChallengePreparationResult:
        """Create one exact selected-v2 lane; v1 preparation remains separate."""

        exact_request = revalidate_response_construction_prepare_request(request)
        factory = self._response_construction_factory
        if factory is None:
            raise SequentialHttpChallengeOwnerUnavailableError(HTTP_OWNER_UNAVAILABLE)
        reply: _TypedReply[SequentialHttpResponseConstructionChallengePreparationResult] = (
            _TypedReply()
        )
        lane = _SequentialHttpChallengeLane(
            manager=self,
            factory=factory,
            request=exact_request,
            preparation_reply=reply,
            utc_now=self._utc_now,
            max_wake_seconds=self._max_wake_seconds,
            abandon_retry_seconds=self._abandon_retry_seconds,
            settlement_max_attempts=self._settlement_max_attempts,
        )
        with self._lock:
            self._require_admitting_locked()
            self._reap_dead_lanes_locked()
            self._lanes.add(lane)
            self._lanes_started += 1
        try:
            lane.start()
        except BaseException:
            with self._lock:
                self._lanes.discard(lane)
                self._lanes_started -= 1
            raise
        return revalidate_response_construction_challenge_preparation(self._take_reply(reply))

    def decide_initial_approval(
        self,
        *,
        challenge_id: str,
        command: SequentialHttpInitialApprovalCommand,
    ) -> SequentialRunApprovalDecisionResult:
        exact_id = canonical_uuid("challenge_id", challenge_id)
        if type(command) is not SequentialHttpInitialApprovalCommand:
            raise TypeError(HTTP_OWNER_UNAVAILABLE)
        if command.challenge_packet.challenge_id != exact_id:
            raise ValueError(HTTP_OWNER_UNAVAILABLE)
        return self._take_reply(self._challenge_lane(exact_id).submit_initial_approval(command))

    def decide_response_construction_initial_approval(
        self,
        *,
        challenge_id: str,
        command: SequentialHttpResponseConstructionInitialApprovalCommand,
    ) -> SequentialRunApprovalDecisionResult:
        exact_id = canonical_uuid("challenge_id", challenge_id)
        if type(command) is not SequentialHttpResponseConstructionInitialApprovalCommand:
            raise TypeError(HTTP_OWNER_UNAVAILABLE)
        if command.challenge_packet.challenge_id != exact_id:
            raise ValueError(HTTP_OWNER_UNAVAILABLE)
        return self._take_reply(
            self._challenge_lane(exact_id).submit_response_construction_initial_approval(command)
        )

    def classify_initial_approval(
        self,
        *,
        challenge_id: str,
    ) -> SequentialRunApprovalDecisionResult:
        """Classify, but never perform, a standalone CLI approval CAS."""

        exact_id = canonical_uuid("challenge_id", challenge_id)
        return self._take_reply(
            self._challenge_lane(exact_id).submit_initial_approval_classification()
        )

    def classify_response_construction_initial_approval(
        self,
        *,
        challenge_id: str,
    ) -> SequentialRunApprovalDecisionResult:
        exact_id = canonical_uuid("challenge_id", challenge_id)
        return self._take_reply(
            self._challenge_lane(
                exact_id
            ).submit_response_construction_initial_approval_classification()
        )

    def preflight_start(
        self,
        *,
        command: SequentialHttpStartCommand,
        verified_authority_scope: str,
        idempotency_key: str,
    ) -> SequentialHttpStartPreflight:
        if type(command) is not SequentialHttpStartCommand:
            raise TypeError(HTTP_OWNER_UNAVAILABLE)
        exact_key = _validated_start_key(command, idempotency_key)
        lane = self._challenge_lane(command.challenge_packet.challenge_id)
        return self._take_reply(
            lane.submit_start_preflight(
                command,
                verified_authority_scope=verified_authority_scope,
                idempotency_key=exact_key,
            )
        )

    def preflight_response_construction_start(
        self,
        *,
        command: SequentialHttpResponseConstructionStartCommand,
        verified_authority_scope: str,
        idempotency_key: str,
        expected_idempotency_input: SequentialHttpConstructionStartIdempotencyInput,
    ) -> SequentialHttpResponseConstructionStartPreflight:
        if (
            type(command) is not SequentialHttpResponseConstructionStartCommand
            or type(expected_idempotency_input)
            is not SequentialHttpConstructionStartIdempotencyInput
        ):
            raise TypeError(HTTP_OWNER_UNAVAILABLE)
        exact_key = _validated_response_construction_start_key(command, idempotency_key)
        lane = self._challenge_lane(command.challenge_packet.challenge_id)
        return self._take_reply(
            lane.submit_response_construction_start_preflight(
                command,
                verified_authority_scope=verified_authority_scope,
                idempotency_key=exact_key,
                expected_idempotency_input=expected_idempotency_input,
            )
        )

    def start_run(
        self,
        *,
        preflight: SequentialHttpStartPreflight,
        reservation: SequentialHttpIdempotencyReservationEvidence,
        activity_sink: _SequentialAgentActivitySink | None = None,
    ) -> AgentRunSequentialCommandResult:
        if type(preflight) is not SequentialHttpStartPreflight:
            raise TypeError(HTTP_OWNER_UNAVAILABLE)
        try:
            exact_activity_sink = _require_sequential_agent_activity_sink(activity_sink)
        except TypeError:
            raise TypeError(HTTP_OWNER_UNAVAILABLE) from None
        try:
            lane = self._challenge_lane(preflight.idempotency_input.challenge_id)
            reply = lane.submit_start(
                preflight,
                reservation,
                activity_sink=exact_activity_sink,
            )
        except SequentialHttpChallengeOwnerUnavailableError:
            raise SequentialHttpChallengeStartError(
                SequentialHttpChallengeStartDisposition.CLASSIFY_DURABLE_STATE
            ) from None
        try:
            result = self._take_reply(reply)
        except SequentialHttpChallengeOwnerUnavailableError:
            raise SequentialHttpChallengeStartError(
                SequentialHttpChallengeStartDisposition.OUTCOME_UNKNOWN
            ) from None
        return revalidate_command_result(
            result,
            namespace=AgentRunSequentialCommandNamespace.START,
        )

    def start_response_construction(
        self,
        *,
        preflight: SequentialHttpResponseConstructionStartPreflight,
        reservation: SequentialHttpConstructionIdempotencyReservationEvidence,
        idempotency_coordinator: SequentialHttpIdempotencyCoordinator,
        response_producer: _SequentialHttpResponseConstructionLaneProducer,
    ) -> None:
        if (
            type(preflight) is not SequentialHttpResponseConstructionStartPreflight
            or type(response_producer) is not _SequentialHttpResponseConstructionLaneProducer
            or not response_producer._admits_command_input(preflight.idempotency_input)
        ):
            raise TypeError(HTTP_OWNER_UNAVAILABLE)
        try:
            lane = self._challenge_lane(preflight.idempotency_input.challenge_id)
            reply = lane.submit_response_construction_start(
                preflight,
                reservation,
                idempotency_coordinator,
                response_producer,
            )
        except SequentialHttpChallengeOwnerUnavailableError:
            raise SequentialHttpChallengeStartError(
                SequentialHttpChallengeStartDisposition.CLASSIFY_DURABLE_STATE
            ) from None
        try:
            settled = self._take_reply(reply)
        except SequentialHttpChallengeOwnerUnavailableError:
            raise SequentialHttpChallengeStartError(
                SequentialHttpChallengeStartDisposition.OUTCOME_UNKNOWN
            ) from None
        if settled is not True:
            raise SequentialHttpChallengeStartError(
                SequentialHttpChallengeStartDisposition.OUTCOME_UNKNOWN
            ) from None

    def get_computer_operation_approval(
        self,
        *,
        challenge_id: str,
        presenter_session_id: str,
    ) -> SequentialHttpOperationApprovalQueryResult:
        lane = self._challenge_lane(canonical_uuid("challenge_id", challenge_id))
        return lane.get_computer_operation_approval(
            presenter_session_id=canonical_uuid(
                "presenter_session_id",
                presenter_session_id,
            )
        )

    def decide_computer_operation_approval(
        self,
        *,
        challenge_id: str,
        command: SequentialHttpOperationApprovalDecisionCommand,
    ) -> SequentialHttpOperationApprovalDecisionResult:
        if type(command) is not SequentialHttpOperationApprovalDecisionCommand:
            raise TypeError(HTTP_OWNER_UNAVAILABLE)
        lane = self._challenge_lane(canonical_uuid("challenge_id", challenge_id))
        return lane.decide_computer_operation_approval(command)

    def inspect_live_sequential_run(
        self,
        *,
        inspector: SQLiteSequentialHttpLiveInspector,
        job_id: str,
        after_sequence: int,
        page_limit: int,
    ) -> SequentialAgentRunInspection | None:
        """Inspect only while this generation's exact job lane holds custody."""

        exact_job_id = canonical_uuid("job_id", job_id)
        if type(inspector) is not SQLiteSequentialHttpLiveInspector:
            raise TypeError(HTTP_OWNER_UNAVAILABLE)
        with self._lock:
            if not self._admitting:
                return None
            lane = self._jobs.get(exact_job_id)
        if lane is None:
            return None
        try:
            result = lane.inspect_live_run(
                inspector=inspector,
                job_id=exact_job_id,
                after_sequence=after_sequence,
                page_limit=page_limit,
            )
        except SequentialHttpChallengeOwnerUnavailableError:
            return None
        with self._lock:
            if not self._admitting or self._jobs.get(exact_job_id) is not lane:
                return None
        return result

    def preflight_cancellation(
        self,
        *,
        command: SequentialHttpCancellationCommand,
        verified_authority_scope: str,
        idempotency_key: str,
    ) -> SequentialHttpCancellationPreflight:
        if type(command) is not SequentialHttpCancellationCommand:
            raise TypeError(HTTP_OWNER_UNAVAILABLE)
        exact_key = validate_sequential_http_idempotency_key(idempotency_key)
        with self._lock:
            self._require_admitting_locked()
        durable = self._read_cancellation_preflight(
            command,
            verified_authority_scope=verified_authority_scope,
        )
        if durable.state is SequentialHttpCancellationDurablePreflightState.UNAVAILABLE:
            raise SequentialHttpChallengeOwnerUnavailableError(HTTP_OWNER_UNAVAILABLE)
        expected = durable.idempotency_input
        if expected is None:  # pragma: no cover - closed result invariant
            raise SequentialHttpChallengeOwnerUnavailableError(HTTP_OWNER_UNAVAILABLE)
        with self._lock:
            self._require_admitting_locked()
            lane = (
                self._jobs.get(command.job_id)
                if durable.state is SequentialHttpCancellationDurablePreflightState.LIVE_OWNER
                else None
            )
        if lane is not None:
            try:
                return lane.preflight_cancellation(
                    command,
                    verified_authority_scope=verified_authority_scope,
                    idempotency_key=exact_key,
                    expected_idempotency_input=expected,
                )
            except SequentialHttpChallengeOwnerUnavailableError:
                durable_state = SequentialHttpCancellationDurablePreflightState.OUTCOME_UNKNOWN
        elif durable.state is SequentialHttpCancellationDurablePreflightState.LIVE_OWNER:
            durable_state = SequentialHttpCancellationDurablePreflightState.OUTCOME_UNKNOWN
        else:
            durable_state = durable.state
        preflight = _new_cancellation_preflight(
            command=command,
            idempotency_input=expected,
            expected_idempotency_input=expected,
            idempotency_key=exact_key,
            verified_authority_scope=verified_authority_scope,
            durable_state=durable_state,
        )
        with self._lock:
            self._require_admitting_locked()
            if len(self._nonlive_cancellation_preflights) >= _MAX_NONLIVE_CANCELLATION_PREFLIGHTS:
                raise SequentialHttpChallengeOwnerUnavailableError(HTTP_OWNER_UNAVAILABLE)
            self._nonlive_cancellation_preflights.add(preflight)
        return preflight

    def cancel_run(
        self,
        *,
        preflight: SequentialHttpCancellationPreflight,
        reservation: SequentialHttpIdempotencyReservationEvidence,
    ) -> AgentRunSequentialCommandResult:
        if type(preflight) is not SequentialHttpCancellationPreflight:
            raise TypeError(HTTP_OWNER_UNAVAILABLE)
        try:
            preflight._require_fresh_reservation(reservation)
        except Exception:
            raise SequentialHttpChallengeCancellationError(
                SequentialHttpChallengeCancellationDisposition.CLASSIFY_DURABLE_STATE
            ) from None
        if (
            preflight.durable_state
            is not SequentialHttpCancellationDurablePreflightState.LIVE_OWNER
        ):
            try:
                with self._lock:
                    self._require_admitting_locked()
                    if preflight not in self._nonlive_cancellation_preflights:
                        raise SequentialHttpChallengeOwnerUnavailableError(HTTP_OWNER_UNAVAILABLE)
                    self._nonlive_cancellation_preflights.remove(preflight)
            except SequentialHttpChallengeOwnerUnavailableError:
                raise SequentialHttpChallengeCancellationError(
                    SequentialHttpChallengeCancellationDisposition.CLASSIFY_DURABLE_STATE
                ) from None
            disposition = (
                SequentialHttpChallengeCancellationDisposition.CLASSIFY_DURABLE_STATE
                if preflight.durable_state
                is SequentialHttpCancellationDurablePreflightState.ALREADY_TERMINAL
                else SequentialHttpChallengeCancellationDisposition.OUTCOME_UNKNOWN
            )
            raise SequentialHttpChallengeCancellationError(disposition)
        try:
            with self._lock:
                self._require_admitting_locked()
                lane = self._jobs.get(preflight.idempotency_input.job_id)
        except SequentialHttpChallengeOwnerUnavailableError:
            raise SequentialHttpChallengeCancellationError(
                SequentialHttpChallengeCancellationDisposition.CLASSIFY_DURABLE_STATE
            ) from None
        if lane is None:
            raise SequentialHttpChallengeCancellationError(
                SequentialHttpChallengeCancellationDisposition.OUTCOME_UNKNOWN
            )
        return lane.cancel(preflight, reservation)

    def begin_shutdown(self) -> None:
        """Idempotently fence admission and request destructive lane settlement."""

        with self._lock:
            self._reap_dead_lanes_locked()
            self._admitting = False
            self._shutdown_event.set()
            self._nonlive_cancellation_preflights.clear()
            lanes = tuple(self._lanes)
        for lane in lanes:
            lane.request_host_shutdown()

    def finish_shutdown(self) -> SequentialHttpChallengeShutdownEvidence:
        """Drive live controls and return proof only after every owner settles."""

        with self._lock:
            if self._admitting:
                raise SequentialHttpChallengeOwnerUnavailableError(HTTP_OWNER_UNAVAILABLE)
            self._reap_dead_lanes_locked()
            lanes = tuple(self._lanes)

        try:
            deadline = self._monotonic_snapshot() + self._shutdown_wait_seconds
        except SequentialHttpChallengeOwnerShutdownError:
            raise
        remaining = set(lanes)
        while remaining:
            for lane in tuple(remaining):
                lane.drive_host_shutdown_control()
                if not lane.is_alive():
                    remaining.discard(lane)
            if not remaining:
                break
            wait = deadline - self._monotonic_snapshot()
            if wait <= 0.0:
                raise SequentialHttpChallengeOwnerShutdownError(self._shutdown_evidence())
            next(iter(remaining)).join(min(wait, 0.05))

        evidence = self._shutdown_evidence()
        if not evidence.complete:
            raise SequentialHttpChallengeOwnerShutdownError(evidence)
        return evidence

    def close(self) -> SequentialHttpChallengeShutdownEvidence:
        """Convenience shutdown that fences and then settles every owner."""

        self.begin_shutdown()
        return self.finish_shutdown()

    def _register_prepared(
        self,
        *,
        challenge_id: str,
        lane: _SequentialHttpChallengeLane,
    ) -> bool:
        with self._lock:
            if not self._admitting or lane not in self._lanes or challenge_id in self._challenges:
                return False
            self._challenges[challenge_id] = lane
            return True

    def _register_live_control(
        self,
        *,
        challenge_id: str,
        job_id: str,
        lane: _SequentialHttpChallengeLane,
    ) -> None:
        with self._lock:
            if (
                lane not in self._lanes
                or self._challenges.get(challenge_id) is not lane
                or (job_id in self._jobs and self._jobs[job_id] is not lane)
            ):
                raise RuntimeError(HTTP_OWNER_UNAVAILABLE)
            self._jobs[job_id] = lane

    def _lane_closed(
        self,
        *,
        challenge_id: str | None,
        job_id: str | None,
        lane: _SequentialHttpChallengeLane,
        settlement_failed: bool,
    ) -> None:
        with self._lock:
            if challenge_id is not None and self._challenges.get(challenge_id) is lane:
                self._challenges.pop(challenge_id, None)
            if job_id is not None and self._jobs.get(job_id) is lane:
                self._jobs.pop(job_id, None)
            if lane in self._lanes:
                self._settled_lanes[lane] = settlement_failed

    def _challenge_lane(self, challenge_id: str) -> _SequentialHttpChallengeLane:
        with self._lock:
            self._require_admitting_locked()
            lane = self._challenges.get(challenge_id)
        if lane is None:
            raise SequentialHttpChallengeOwnerUnavailableError(HTTP_OWNER_UNAVAILABLE)
        return lane

    def _require_admitting_locked(self) -> None:
        if not self._admitting:
            raise SequentialHttpChallengeOwnerUnavailableError(HTTP_OWNER_UNAVAILABLE)

    def _shutdown_evidence(self) -> SequentialHttpChallengeShutdownEvidence:
        with self._lock:
            self._reap_dead_lanes_locked()
            return SequentialHttpChallengeShutdownEvidence(
                admission_fenced=not self._admitting,
                owner_lanes_observed=self._lanes_started,
                owner_threads_closed=self._lanes_closed,
                destructive_settlement_failures=self._settlement_failures,
            )

    def _reap_dead_lanes_locked(self) -> None:
        for lane, settlement_failed in tuple(self._settled_lanes.items()):
            if lane.is_alive():
                continue
            self._settled_lanes.pop(lane, None)
            self._lanes.discard(lane)
            self._lanes_closed += 1
            if settlement_failed:
                self._settlement_failures += 1

    def _take_reply[T](self, reply: _TypedReply[T]) -> T:
        return reply.take(
            abort_event=self._shutdown_event,
            max_wake_seconds=self._max_wake_seconds,
        )

    def _read_cancellation_preflight(
        self,
        command: SequentialHttpCancellationCommand,
        *,
        verified_authority_scope: str,
    ) -> SequentialHttpCancellationDurablePreflightResult:
        try:
            result = self._cancellation_preflight_reader.preflight_cancellation(
                command,
                verified_authority_scope=verified_authority_scope,
            )
        except Exception:
            raise SequentialHttpChallengeOwnerUnavailableError(HTTP_OWNER_UNAVAILABLE) from None
        if type(result) is not SequentialHttpCancellationDurablePreflightResult:
            raise SequentialHttpChallengeOwnerUnavailableError(HTTP_OWNER_UNAVAILABLE)
        try:
            result.__post_init__()
            value = result.idempotency_input
            if result.state is not SequentialHttpCancellationDurablePreflightState.UNAVAILABLE and (
                value is None
                or value.authority_scope != verified_authority_scope
                or value.job_id != command.job_id
                or value.run_id != command.run_id
                or value.expected_delegation_revision != command.expected_delegation_revision
            ):
                raise ValueError(HTTP_OWNER_UNAVAILABLE)
        except TypeError, ValueError:
            raise SequentialHttpChallengeOwnerUnavailableError(HTTP_OWNER_UNAVAILABLE) from None
        return result

    def _monotonic_snapshot(self) -> float:
        value = self._monotonic_now()
        if type(value) not in {int, float} or isinstance(value, bool) or not math.isfinite(value):
            raise SequentialHttpChallengeOwnerShutdownError(self._shutdown_evidence())
        return float(value)

    def __enter__(self) -> SequentialHttpChallengeCustodyManager:
        return self

    def __exit__(self, _kind: object, _value: object, _traceback: object) -> None:
        self.close()

    def __repr__(self) -> str:
        return "<SequentialHttpChallengeCustodyManager material=redacted>"

    def __copy__(self) -> NoReturn:
        raise TypeError(HTTP_OWNER_UNAVAILABLE)

    def __deepcopy__(self, _memo: object) -> NoReturn:
        raise TypeError(HTTP_OWNER_UNAVAILABLE)

    def __reduce__(self) -> NoReturn:
        raise TypeError(HTTP_OWNER_UNAVAILABLE)

    def __reduce_ex__(self, _protocol: int) -> NoReturn:
        raise TypeError(HTTP_OWNER_UNAVAILABLE)


__all__ = (
    "SEQUENTIAL_HTTP_CHALLENGE_OWNER_MAX_PRESTART_SECONDS",
    "SEQUENTIAL_HTTP_CHALLENGE_OWNER_MAX_WAKE_SECONDS",
    "SequentialHttpCancellationCommand",
    "SequentialHttpCancellationDurablePreflightReader",
    "SequentialHttpCancellationDurablePreflightResult",
    "SequentialHttpCancellationDurablePreflightState",
    "SequentialHttpChallengeAbandonReason",
    "SequentialHttpChallengeCancellationDisposition",
    "SequentialHttpChallengeCancellationError",
    "SequentialHttpChallengeCustodyManager",
    "SequentialHttpChallengeLaneState",
    "SequentialHttpChallengeOwner",
    "SequentialHttpChallengeOwnerFactory",
    "SequentialHttpChallengeOwnerShutdownError",
    "SequentialHttpChallengeOwnerUnavailableError",
    "SequentialHttpChallengeOwnershipDisposition",
    "SequentialHttpChallengePreparationResult",
    "SequentialHttpChallengeShutdownEvidence",
    "SequentialHttpChallengeStartDisposition",
    "SequentialHttpChallengeStartError",
    "SequentialHttpCancellationPreflight",
    "SequentialHttpInitialApprovalCommand",
    "SequentialHttpInitialApprovalOutcome",
    "SequentialHttpLiveControlPublication",
    "SequentialHttpLiveRunControl",
    "SequentialHttpOperationApprovalDecisionCommand",
    "SequentialHttpOperationApprovalDecisionResult",
    "SequentialHttpOperationApprovalDecisionState",
    "SequentialHttpOperationApprovalQueryResult",
    "SequentialHttpOperationApprovalQueryState",
    "SequentialHttpResponseConstructionStartCommand",
    "SequentialHttpResponseConstructionStartPreflight",
    "SequentialHttpStartCommand",
    "SequentialHttpStartPreflight",
    "unavailable_sequential_http_initial_approval_result",
)
