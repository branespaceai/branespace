"""Command admission methods for the sequential HTTP challenge lane."""

from __future__ import annotations

from branespace.app.services.agent_runs.sequential.http_challenge_contracts import (
    HTTP_OWNER_UNAVAILABLE,
    SequentialHttpChallengeAbandonReason,
    SequentialHttpChallengeOwnerUnavailableError,
    SequentialHttpInitialApprovalCommand,
    SequentialHttpResponseConstructionInitialApprovalCommand,
    SequentialHttpResponseConstructionStartCommand,
    SequentialHttpStartCommand,
)
from branespace.app.services.agent_runs.sequential.http_challenge_idempotency_gates import (
    SequentialHttpResponseConstructionStartPreflight,
    SequentialHttpStartPreflight,
)
from branespace.app.services.agent_runs.sequential.http_challenge_lane_contracts import (
    _AbandonEnvelope,
    _InitialApprovalClassificationEnvelope,
    _InitialApprovalEnvelope,
    _ResponseConstructionInitialApprovalClassificationEnvelope,
    _ResponseConstructionInitialApprovalEnvelope,
    _ResponseConstructionStartEnvelope,
    _ResponseConstructionStartPreflightEnvelope,
    _StartEnvelope,
    _StartPreflightEnvelope,
    _TypedReply,
)
from branespace.app.services.agent_runs.sequential.http_command_idempotency import (
    SequentialHttpIdempotencyCoordinator,
    SequentialHttpIdempotencyReservationEvidence,
)
from branespace.app.services.agent_runs.sequential.http_response_construction_idempotency import (
    SequentialHttpConstructionIdempotencyReservationEvidence,
)
from branespace.app.services.agent_runs.sequential.http_response_construction_transport_destination import (
    _SequentialHttpResponseConstructionLaneProducer,
)
from branespace.app.services.agent_runs.sequential.transient_activity import (
    _require_sequential_agent_activity_sink,
    _SequentialAgentActivitySink,
)
from branespace.kernel.domain.agents.sequential_command_results import (
    AgentRunSequentialCommandResult,
)
from branespace.kernel.domain.agents.sequential_http_idempotency import (
    SequentialHttpConstructionStartIdempotencyInput,
)
from branespace.kernel.domain.agents.sequential_run_challenges import (
    SequentialRunApprovalDecisionResult,
)

_MAX_PENDING_IDEMPOTENCY_PREFLIGHTS = 16


class _SequentialHttpChallengeSubmissionMixin:
    __slots__ = ()

    def submit_initial_approval(
        self,
        command: SequentialHttpInitialApprovalCommand,
    ) -> _TypedReply[SequentialRunApprovalDecisionResult]:
        reply: _TypedReply[SequentialRunApprovalDecisionResult] = _TypedReply()
        with self._lock:  # type: ignore[attr-defined]
            self._require_prepared_command_locked()  # type: ignore[attr-defined]
            self._commands.put(_InitialApprovalEnvelope(command, reply))  # type: ignore[attr-defined]
        return reply

    def submit_response_construction_initial_approval(
        self,
        command: SequentialHttpResponseConstructionInitialApprovalCommand,
    ) -> _TypedReply[SequentialRunApprovalDecisionResult]:
        reply: _TypedReply[SequentialRunApprovalDecisionResult] = _TypedReply()
        with self._lock:  # type: ignore[attr-defined]
            self._require_prepared_command_locked(selected=True)  # type: ignore[attr-defined]
            self._commands.put(  # type: ignore[attr-defined]
                _ResponseConstructionInitialApprovalEnvelope(command, reply)
            )
        return reply

    def submit_start_preflight(
        self,
        command: SequentialHttpStartCommand,
        *,
        verified_authority_scope: str,
        idempotency_key: str,
    ) -> _TypedReply[SequentialHttpStartPreflight]:
        reply: _TypedReply[SequentialHttpStartPreflight] = _TypedReply()
        with self._lock:  # type: ignore[attr-defined]
            self._require_prepared_command_locked()  # type: ignore[attr-defined]
            if (
                self._start_preflight_pending + len(self._start_preflights)  # type: ignore[attr-defined]
                >= _MAX_PENDING_IDEMPOTENCY_PREFLIGHTS
            ):
                raise SequentialHttpChallengeOwnerUnavailableError(HTTP_OWNER_UNAVAILABLE)
            self._start_preflight_pending += 1  # type: ignore[attr-defined]
            self._commands.put(  # type: ignore[attr-defined]
                _StartPreflightEnvelope(
                    command,
                    verified_authority_scope,
                    idempotency_key,
                    reply,
                )
            )
        return reply

    def submit_response_construction_start_preflight(
        self,
        command: SequentialHttpResponseConstructionStartCommand,
        *,
        verified_authority_scope: str,
        idempotency_key: str,
        expected_idempotency_input: SequentialHttpConstructionStartIdempotencyInput,
    ) -> _TypedReply[SequentialHttpResponseConstructionStartPreflight]:
        reply: _TypedReply[SequentialHttpResponseConstructionStartPreflight] = _TypedReply()
        with self._lock:  # type: ignore[attr-defined]
            self._require_prepared_command_locked(selected=True)  # type: ignore[attr-defined]
            if (
                self._start_preflight_pending  # type: ignore[attr-defined]
                + len(
                    self._response_construction_release_state.start_preflights  # type: ignore[attr-defined]
                )
                >= _MAX_PENDING_IDEMPOTENCY_PREFLIGHTS
            ):
                raise SequentialHttpChallengeOwnerUnavailableError(HTTP_OWNER_UNAVAILABLE)
            self._start_preflight_pending += 1  # type: ignore[attr-defined]
            self._commands.put(  # type: ignore[attr-defined]
                _ResponseConstructionStartPreflightEnvelope(
                    command,
                    verified_authority_scope,
                    idempotency_key,
                    expected_idempotency_input,
                    reply,
                )
            )
        return reply

    def submit_start(
        self,
        preflight: SequentialHttpStartPreflight,
        reservation: SequentialHttpIdempotencyReservationEvidence,
        *,
        activity_sink: _SequentialAgentActivitySink | None = None,
    ) -> _TypedReply[AgentRunSequentialCommandResult]:
        try:
            if type(preflight) is not SequentialHttpStartPreflight:
                raise TypeError(HTTP_OWNER_UNAVAILABLE)
            preflight._require_fresh_reservation(reservation)
            exact_activity_sink = _require_sequential_agent_activity_sink(activity_sink)
        except Exception:
            raise SequentialHttpChallengeOwnerUnavailableError(HTTP_OWNER_UNAVAILABLE) from None
        reply: _TypedReply[AgentRunSequentialCommandResult] = _TypedReply()
        with self._lock:  # type: ignore[attr-defined]
            self._require_prepared_command_locked()  # type: ignore[attr-defined]
            if preflight not in self._start_preflights:  # type: ignore[attr-defined]
                raise SequentialHttpChallengeOwnerUnavailableError(HTTP_OWNER_UNAVAILABLE)
            self._start_preflights.clear()  # type: ignore[attr-defined]
            self._start_reserved = True  # type: ignore[attr-defined]
            self._commands.put(  # type: ignore[attr-defined]
                _StartEnvelope(preflight, reply, exact_activity_sink)
            )
        return reply

    def submit_response_construction_start(
        self,
        preflight: SequentialHttpResponseConstructionStartPreflight,
        reservation: SequentialHttpConstructionIdempotencyReservationEvidence,
        idempotency_coordinator: SequentialHttpIdempotencyCoordinator,
        response_producer: _SequentialHttpResponseConstructionLaneProducer,
    ) -> _TypedReply[bool]:
        reply: _TypedReply[bool] = _TypedReply()
        try:
            if (
                type(response_producer) is not _SequentialHttpResponseConstructionLaneProducer
                or not response_producer._admits_command_input(preflight.idempotency_input)
            ):
                raise TypeError
            release_custody = self._mint_response_construction_start_release_custody(  # type: ignore[attr-defined]
                preflight=preflight,
                reservation=reservation,
                idempotency_coordinator=idempotency_coordinator,
            )
            self._commands.put(  # type: ignore[attr-defined]
                _ResponseConstructionStartEnvelope(
                    preflight,
                    release_custody,
                    response_producer,
                    reply,
                )
            )
        except BaseException:
            reply.set_exception(
                SequentialHttpChallengeOwnerUnavailableError(HTTP_OWNER_UNAVAILABLE)
            )
            with self._lock:  # type: ignore[attr-defined]
                release_claimed = (
                    self._response_construction_release_state.start_preflight  # type: ignore[attr-defined]
                    is preflight
                    and self._response_construction_release_state.release_custody  # type: ignore[attr-defined]
                    is not None
                )
            if release_claimed:
                self._commands.put(  # type: ignore[attr-defined]
                    _AbandonEnvelope(SequentialHttpChallengeAbandonReason.START_OUTCOME_UNKNOWN)
                )
            raise SequentialHttpChallengeOwnerUnavailableError(HTTP_OWNER_UNAVAILABLE) from None
        return reply

    def submit_initial_approval_classification(
        self,
    ) -> _TypedReply[SequentialRunApprovalDecisionResult]:
        reply: _TypedReply[SequentialRunApprovalDecisionResult] = _TypedReply()
        with self._lock:  # type: ignore[attr-defined]
            self._require_prepared_command_locked()  # type: ignore[attr-defined]
            self._commands.put(_InitialApprovalClassificationEnvelope(reply))  # type: ignore[attr-defined]
        return reply

    def submit_response_construction_initial_approval_classification(
        self,
    ) -> _TypedReply[SequentialRunApprovalDecisionResult]:
        reply: _TypedReply[SequentialRunApprovalDecisionResult] = _TypedReply()
        with self._lock:  # type: ignore[attr-defined]
            self._require_prepared_command_locked(selected=True)  # type: ignore[attr-defined]
            self._commands.put(  # type: ignore[attr-defined]
                _ResponseConstructionInitialApprovalClassificationEnvelope(reply)
            )
        return reply


__all__ = ()
