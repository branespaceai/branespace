"""Transport-neutral ADR-123 HTTP start and cancellation coordination."""

from __future__ import annotations

import hmac
from collections.abc import Callable, Mapping
from datetime import UTC, datetime
from typing import Any

from branespace.app.services.agent_runs.sequential.http_challenge_contracts import (
    SequentialHttpCancellationCommand,
    SequentialHttpCancellationDurablePreflightReader,
    SequentialHttpCancellationDurablePreflightResult,
    SequentialHttpCancellationDurablePreflightState,
    SequentialHttpChallengeCancellationDisposition,
    SequentialHttpChallengeCancellationError,
    SequentialHttpChallengeStartDisposition,
    SequentialHttpChallengeStartError,
    SequentialHttpStartCommand,
)
from branespace.app.services.agent_runs.sequential.http_challenge_custody import (
    SequentialHttpChallengeCustodyManager,
)
from branespace.app.services.agent_runs.sequential.http_challenge_idempotency_gates import (
    SequentialHttpCancellationPreflight,
    SequentialHttpStartPreflight,
)
from branespace.app.services.agent_runs.sequential.http_command_idempotency import (
    SequentialHttpCancellationFreshOutcome,
    SequentialHttpFreshRowDisposition,
    SequentialHttpIdempotencyCoordinator,
    SequentialHttpIdempotencyFinalizationEvidence,
    SequentialHttpIdempotencyReservationEvidence,
    SequentialHttpStartFreshOutcome,
    sequential_http_cancellation_fresh_row_disposition,
    sequential_http_start_fresh_row_disposition,
    validate_sequential_http_idempotency_key,
)
from branespace.app.services.agent_runs.sequential.http_command_metadata import (
    SequentialHttpDurableMetadataClassifier,
    SequentialHttpDurableMetadataEvidence,
    SequentialHttpMetadataReadPurpose,
    revalidate_sequential_http_durable_metadata,
)
from branespace.app.services.agent_runs.sequential.http_command_projections import (
    project_sequential_http_fresh_classification,
    project_sequential_http_outcome_unknown,
    project_sequential_http_reservation,
    revalidate_sequential_http_fresh_result,
    sequential_http_outcome_unknown_from_result,
    sequential_http_unavailable_result,
)
from branespace.app.services.agent_runs.sequential.http_start_preflight import (
    SequentialHttpStartDurablePreflightReader,
    revalidate_sequential_http_start_durable_preflight,
)
from branespace.app.services.agent_runs.sequential.transient_activity import (
    _bind_sequential_agent_activity_sink,
    _SequentialAgentActivitySink,
)
from branespace.kernel.domain.agents.sequential_command_results import (
    AgentRunSequentialCommandNamespace,
    AgentRunSequentialCommandResult,
    AgentRunSequentialCommandResultState,
)
from branespace.kernel.domain.agents.sequential_http_idempotency import (
    SequentialHttpCancelIdempotencyInput,
    SequentialHttpStartIdempotencyInput,
)
from branespace.kernel.domain.governance.command_idempotency import (
    CommandIdempotencyReservationState,
)


class SequentialHttpAgentRunCommandCoordinator:
    """Order preflight, idempotency, live effect, readback, and finalization."""

    __slots__ = (
        "_classifier",
        "_cancellation_preflight_reader",
        "_custody",
        "_idempotency",
        "_start_preflight_reader",
        "_timestamp_now",
    )

    def __init__(
        self,
        *,
        custody_manager: SequentialHttpChallengeCustodyManager,
        idempotency_coordinator: SequentialHttpIdempotencyCoordinator,
        metadata_classifier: SequentialHttpDurableMetadataClassifier,
        start_preflight_reader: SequentialHttpStartDurablePreflightReader,
        cancellation_preflight_reader: SequentialHttpCancellationDurablePreflightReader,
        timestamp_now: Callable[[], str] | None = None,
    ) -> None:
        _require_methods(
            custody_manager,
            (
                "preflight_start",
                "start_run",
                "preflight_cancellation",
                "cancel_run",
            ),
        )
        _require_methods(
            idempotency_coordinator,
            (
                "reserve_start",
                "finalize_start",
                "reserve_cancellation",
                "finalize_cancellation",
            ),
        )
        _require_methods(metadata_classifier, ("classify_start", "classify_cancellation"))
        _require_methods(start_preflight_reader, ("preflight_start",))
        _require_methods(cancellation_preflight_reader, ("preflight_cancellation",))
        clock = _default_timestamp_now if timestamp_now is None else timestamp_now
        if not callable(clock):
            raise TypeError("sequential HTTP timestamp clock is incomplete.")
        self._custody = custody_manager
        self._idempotency = idempotency_coordinator
        self._classifier = metadata_classifier
        self._start_preflight_reader = start_preflight_reader
        self._cancellation_preflight_reader = cancellation_preflight_reader
        self._timestamp_now = clock

    def start(
        self,
        *,
        command: SequentialHttpStartCommand,
        verified_authority_scope: str,
        idempotency_key: str,
        activity_sink: Callable[[str, Mapping[str, Any]], None] | None = None,
    ) -> AgentRunSequentialCommandResult:
        """Execute one HTTP start; only a fresh reservation reaches the owner."""

        try:
            if activity_sink is not None and not callable(activity_sink):
                raise TypeError
            exact_key = _validated_start_idempotency_key(command, idempotency_key)
            raw_input = self._start_preflight_reader.preflight_start(
                command,
                verified_authority_scope=verified_authority_scope,
                idempotency_key=exact_key,
            )
            value = revalidate_sequential_http_start_durable_preflight(
                raw_input,
                command=command,
                verified_authority_scope=verified_authority_scope,
            )
        except Exception:
            return sequential_http_unavailable_result(AgentRunSequentialCommandNamespace.START)
        try:
            now = self._now()
        except Exception:
            return sequential_http_unavailable_result(AgentRunSequentialCommandNamespace.START)
        try:
            reservation = self._idempotency.reserve_start(
                value=value,
                idempotency_key=exact_key,
                now=now,
            )
        except Exception:
            return sequential_http_unavailable_result(AgentRunSequentialCommandNamespace.START)
        if not _reservation_matches(
            reservation,
            namespace=AgentRunSequentialCommandNamespace.START,
            command_input=value,
        ):
            return project_sequential_http_outcome_unknown(
                command_input=value,
                evidence=None,
            )
        if not reservation.is_fresh:
            return self._project_nonfresh(reservation, command_input=value)
        bound_activity_sink = _bind_sequential_agent_activity_sink(activity_sink)
        result = self._perform_fresh_start(
            command=command,
            verified_authority_scope=verified_authority_scope,
            idempotency_key=exact_key,
            durable_input=value,
            reservation=reservation,
            activity_sink=bound_activity_sink,
        )
        return self._finalize_start(reservation, result)

    def cancel(
        self,
        *,
        command: SequentialHttpCancellationCommand,
        verified_authority_scope: str,
        idempotency_key: str,
    ) -> AgentRunSequentialCommandResult:
        """Execute one HTTP cancellation; duplicates never signal again."""

        try:
            exact_key = validate_sequential_http_idempotency_key(idempotency_key)
            raw_durable = self._cancellation_preflight_reader.preflight_cancellation(
                command,
                verified_authority_scope=verified_authority_scope,
            )
            durable = _revalidate_cancellation_durable_preflight(
                raw_durable,
                command=command,
                verified_authority_scope=verified_authority_scope,
            )
        except Exception:
            return sequential_http_unavailable_result(
                AgentRunSequentialCommandNamespace.CANCELLATION
            )
        if durable.state is SequentialHttpCancellationDurablePreflightState.UNAVAILABLE:
            return sequential_http_unavailable_result(
                AgentRunSequentialCommandNamespace.CANCELLATION
            )
        value = durable.idempotency_input
        if value is None:  # pragma: no cover - exact durable result invariant
            return sequential_http_unavailable_result(
                AgentRunSequentialCommandNamespace.CANCELLATION
            )
        try:
            now = self._now()
        except Exception:
            return sequential_http_unavailable_result(
                AgentRunSequentialCommandNamespace.CANCELLATION
            )
        try:
            reservation = self._idempotency.reserve_cancellation(
                value=value,
                idempotency_key=exact_key,
                now=now,
            )
        except Exception:
            return sequential_http_unavailable_result(
                AgentRunSequentialCommandNamespace.CANCELLATION
            )
        if not _reservation_matches(
            reservation,
            namespace=AgentRunSequentialCommandNamespace.CANCELLATION,
            command_input=value,
        ):
            return project_sequential_http_outcome_unknown(
                command_input=value,
                evidence=None,
            )
        if not reservation.is_fresh:
            return self._project_nonfresh(reservation, command_input=value)
        result = self._perform_fresh_cancellation(
            command=command,
            verified_authority_scope=verified_authority_scope,
            idempotency_key=exact_key,
            durable_input=value,
            reservation=reservation,
        )
        return self._finalize_cancellation(reservation, result)

    def _project_nonfresh(
        self,
        reservation: SequentialHttpIdempotencyReservationEvidence,
        *,
        command_input: SequentialHttpStartIdempotencyInput | SequentialHttpCancelIdempotencyInput,
    ) -> AgentRunSequentialCommandResult:
        purpose = {
            CommandIdempotencyReservationState.DUPLICATE_IN_PROGRESS: (
                SequentialHttpMetadataReadPurpose.DUPLICATE_IN_PROGRESS
            ),
            CommandIdempotencyReservationState.DUPLICATE_COMPLETED: (
                SequentialHttpMetadataReadPurpose.DUPLICATE_COMPLETED
            ),
        }.get(reservation.state)
        evidence = (
            None
            if purpose is None
            else self._classify(command_input=command_input, purpose=purpose)
        )
        return project_sequential_http_reservation(
            reservation_state=reservation.state,
            command_input=command_input,
            evidence=evidence,
        )

    def _perform_fresh_start(
        self,
        *,
        command: SequentialHttpStartCommand,
        verified_authority_scope: str,
        idempotency_key: str,
        durable_input: SequentialHttpStartIdempotencyInput,
        reservation: SequentialHttpIdempotencyReservationEvidence,
        activity_sink: _SequentialAgentActivitySink | None,
    ) -> AgentRunSequentialCommandResult:
        try:
            preflight = self._custody.preflight_start(
                command=command,
                verified_authority_scope=verified_authority_scope,
                idempotency_key=idempotency_key,
            )
            if (
                type(preflight) is not SequentialHttpStartPreflight
                or preflight.idempotency_input != durable_input
            ):
                raise ValueError("live owner start preflight drifted.")
        except Exception:
            evidence = self._classify(
                command_input=durable_input,
                purpose=SequentialHttpMetadataReadPurpose.FRESH_CLASSIFICATION,
            )
            return _classified_or_unknown(durable_input, evidence)
        value = durable_input
        try:
            if activity_sink is None:
                raw = self._custody.start_run(preflight=preflight, reservation=reservation)
            else:
                raw = self._custody.start_run(
                    preflight=preflight,
                    reservation=reservation,
                    activity_sink=activity_sink,
                )
        except SequentialHttpChallengeStartError as exc:
            purpose = (
                SequentialHttpMetadataReadPurpose.FRESH_CLASSIFICATION
                if exc.disposition is SequentialHttpChallengeStartDisposition.CLASSIFY_DURABLE_STATE
                else SequentialHttpMetadataReadPurpose.FRESH_OUTCOME_UNKNOWN
            )
            evidence = self._classify(command_input=value, purpose=purpose)
            if purpose is SequentialHttpMetadataReadPurpose.FRESH_CLASSIFICATION:
                return _classified_or_unknown(value, evidence)
            return project_sequential_http_outcome_unknown(
                command_input=value,
                evidence=evidence,
            )
        except Exception:
            evidence = self._classify(
                command_input=value,
                purpose=SequentialHttpMetadataReadPurpose.FRESH_OUTCOME_UNKNOWN,
            )
            return project_sequential_http_outcome_unknown(
                command_input=value,
                evidence=evidence,
            )
        try:
            return revalidate_sequential_http_fresh_result(raw, command_input=value)
        except TypeError, ValueError:
            evidence = self._classify(
                command_input=value,
                purpose=SequentialHttpMetadataReadPurpose.FRESH_OUTCOME_UNKNOWN,
            )
            return project_sequential_http_outcome_unknown(
                command_input=value,
                evidence=evidence,
            )

    def _perform_fresh_cancellation(
        self,
        *,
        command: SequentialHttpCancellationCommand,
        verified_authority_scope: str,
        idempotency_key: str,
        durable_input: SequentialHttpCancelIdempotencyInput,
        reservation: SequentialHttpIdempotencyReservationEvidence,
    ) -> AgentRunSequentialCommandResult:
        try:
            preflight = self._custody.preflight_cancellation(
                command=command,
                verified_authority_scope=verified_authority_scope,
                idempotency_key=idempotency_key,
            )
            if (
                type(preflight) is not SequentialHttpCancellationPreflight
                or preflight.idempotency_input != durable_input
            ):
                raise ValueError("live cancellation preflight drifted.")
        except Exception:
            evidence = self._classify(
                command_input=durable_input,
                purpose=SequentialHttpMetadataReadPurpose.FRESH_CLASSIFICATION,
            )
            return _classified_or_unknown(durable_input, evidence)
        value = durable_input
        try:
            raw = self._custody.cancel_run(preflight=preflight, reservation=reservation)
        except SequentialHttpChallengeCancellationError as exc:
            purpose = (
                SequentialHttpMetadataReadPurpose.FRESH_CLASSIFICATION
                if exc.disposition
                is SequentialHttpChallengeCancellationDisposition.CLASSIFY_DURABLE_STATE
                else SequentialHttpMetadataReadPurpose.FRESH_OUTCOME_UNKNOWN
            )
            evidence = self._classify(command_input=value, purpose=purpose)
            if purpose is SequentialHttpMetadataReadPurpose.FRESH_CLASSIFICATION:
                return _classified_or_unknown(value, evidence)
            return project_sequential_http_outcome_unknown(
                command_input=value,
                evidence=evidence,
            )
        except Exception:
            evidence = self._classify(
                command_input=value,
                purpose=SequentialHttpMetadataReadPurpose.FRESH_OUTCOME_UNKNOWN,
            )
            return project_sequential_http_outcome_unknown(
                command_input=value,
                evidence=evidence,
            )
        try:
            return revalidate_sequential_http_fresh_result(raw, command_input=value)
        except TypeError, ValueError:
            evidence = self._classify(
                command_input=value,
                purpose=SequentialHttpMetadataReadPurpose.FRESH_OUTCOME_UNKNOWN,
            )
            return project_sequential_http_outcome_unknown(
                command_input=value,
                evidence=evidence,
            )

    def _finalize_start(
        self,
        reservation: SequentialHttpIdempotencyReservationEvidence,
        result: AgentRunSequentialCommandResult,
    ) -> AgentRunSequentialCommandResult:
        outcome = _start_outcome(result.state)
        expected = sequential_http_start_fresh_row_disposition(outcome)
        try:
            evidence = self._idempotency.finalize_start(
                reservation=reservation,
                outcome=outcome,
                now=self._now(),
            )
        except Exception:
            return sequential_http_outcome_unknown_from_result(result)
        if not _finalization_matches(
            evidence,
            namespace=AgentRunSequentialCommandNamespace.START,
            expected=expected,
        ):
            return sequential_http_outcome_unknown_from_result(result)
        if expected is SequentialHttpFreshRowDisposition.IN_PROGRESS:
            return sequential_http_outcome_unknown_from_result(result)
        return result

    def _finalize_cancellation(
        self,
        reservation: SequentialHttpIdempotencyReservationEvidence,
        result: AgentRunSequentialCommandResult,
    ) -> AgentRunSequentialCommandResult:
        outcome = _cancellation_outcome(result.state)
        expected = sequential_http_cancellation_fresh_row_disposition(outcome)
        try:
            evidence = self._idempotency.finalize_cancellation(
                reservation=reservation,
                outcome=outcome,
                now=self._now(),
            )
        except Exception:
            return sequential_http_outcome_unknown_from_result(result)
        if not _finalization_matches(
            evidence,
            namespace=AgentRunSequentialCommandNamespace.CANCELLATION,
            expected=expected,
        ):
            return sequential_http_outcome_unknown_from_result(result)
        if expected is SequentialHttpFreshRowDisposition.IN_PROGRESS:
            return sequential_http_outcome_unknown_from_result(result)
        return result

    def _classify(
        self,
        *,
        command_input: SequentialHttpStartIdempotencyInput | SequentialHttpCancelIdempotencyInput,
        purpose: SequentialHttpMetadataReadPurpose,
    ) -> SequentialHttpDurableMetadataEvidence | None:
        try:
            if type(command_input) is SequentialHttpStartIdempotencyInput:
                raw = self._classifier.classify_start(value=command_input, purpose=purpose)
            else:
                raw = self._classifier.classify_cancellation(
                    value=command_input,
                    purpose=purpose,
                )
            return revalidate_sequential_http_durable_metadata(
                raw,
                command_input=command_input,
                purpose=purpose,
            )
        except Exception:
            return None

    def _now(self) -> str:
        value = self._timestamp_now()
        if type(value) is not str:
            raise RuntimeError("sequential HTTP timestamp is unavailable.")
        return value

    def __repr__(self) -> str:
        return "<SequentialHttpAgentRunCommandCoordinator material=redacted>"


def _classified_or_unknown(
    command_input: SequentialHttpStartIdempotencyInput | SequentialHttpCancelIdempotencyInput,
    evidence: SequentialHttpDurableMetadataEvidence | None,
) -> AgentRunSequentialCommandResult:
    if evidence is None:
        return project_sequential_http_outcome_unknown(
            command_input=command_input,
            evidence=None,
        )
    try:
        return project_sequential_http_fresh_classification(
            command_input=command_input,
            evidence=evidence,
        )
    except TypeError, ValueError:
        return project_sequential_http_outcome_unknown(
            command_input=command_input,
            evidence=None,
        )


def _reservation_matches(
    value: object,
    *,
    namespace: AgentRunSequentialCommandNamespace,
    command_input: SequentialHttpStartIdempotencyInput | SequentialHttpCancelIdempotencyInput,
) -> bool:
    if type(value) is not SequentialHttpIdempotencyReservationEvidence:
        return False
    try:
        value.__post_init__()
    except TypeError, ValueError:
        return False
    return value.namespace is namespace and value.command_input == command_input


def _revalidate_cancellation_durable_preflight(
    value: object,
    *,
    command: SequentialHttpCancellationCommand,
    verified_authority_scope: str,
) -> SequentialHttpCancellationDurablePreflightResult:
    if (
        type(command) is not SequentialHttpCancellationCommand
        or type(verified_authority_scope) is not str
        or type(value) is not SequentialHttpCancellationDurablePreflightResult
    ):
        raise ValueError("sequential HTTP durable cancellation preflight is unavailable.")
    try:
        command.__post_init__()
        snapshot = SequentialHttpCancellationDurablePreflightResult(
            state=value.state,
            idempotency_input=value.idempotency_input,
        )
    except (TypeError, ValueError) as exc:
        raise ValueError("sequential HTTP durable cancellation preflight is unavailable.") from exc
    if snapshot != value:
        raise ValueError("sequential HTTP durable cancellation preflight drifted.")
    exact = value.idempotency_input
    if value.state is SequentialHttpCancellationDurablePreflightState.UNAVAILABLE:
        return value
    if exact is None or (
        exact.authority_scope != verified_authority_scope
        or exact.job_id != command.job_id
        or exact.run_id != command.run_id
        or exact.expected_delegation_revision != command.expected_delegation_revision
    ):
        raise ValueError("sequential HTTP durable cancellation preflight is uncorrelated.")
    return value


def _finalization_matches(
    value: object,
    *,
    namespace: AgentRunSequentialCommandNamespace,
    expected: SequentialHttpFreshRowDisposition,
) -> bool:
    if type(value) is not SequentialHttpIdempotencyFinalizationEvidence:
        return False
    try:
        value.__post_init__()
    except TypeError, ValueError:
        return False
    if value.namespace is not namespace or value.requested_disposition is not expected:
        return False
    if expected is SequentialHttpFreshRowDisposition.IN_PROGRESS:
        return (
            value.disposition is expected
            and not value.finalization_proven
            and not value.registry_write_attempted
            and value.record is None
        )
    return (
        value.disposition is expected
        and value.finalization_proven
        and value.registry_write_attempted
        and value.record is not None
    )


def _start_outcome(
    state: AgentRunSequentialCommandResultState,
) -> SequentialHttpStartFreshOutcome:
    try:
        return {
            AgentRunSequentialCommandResultState.SUCCEEDED: (
                SequentialHttpStartFreshOutcome.SUCCEEDED
            ),
            AgentRunSequentialCommandResultState.FAILED: SequentialHttpStartFreshOutcome.FAILED,
            AgentRunSequentialCommandResultState.CANCELLED: (
                SequentialHttpStartFreshOutcome.CANCELLED
            ),
            AgentRunSequentialCommandResultState.ALREADY_RUNNING: (
                SequentialHttpStartFreshOutcome.ALREADY_RUNNING
            ),
            AgentRunSequentialCommandResultState.ALREADY_TERMINAL: (
                SequentialHttpStartFreshOutcome.ALREADY_TERMINAL
            ),
            AgentRunSequentialCommandResultState.CHALLENGE_EXPIRED: (
                SequentialHttpStartFreshOutcome.CHALLENGE_EXPIRED
            ),
            AgentRunSequentialCommandResultState.UNAVAILABLE: (
                SequentialHttpStartFreshOutcome.UNAVAILABLE
            ),
            AgentRunSequentialCommandResultState.OUTCOME_UNKNOWN: (
                SequentialHttpStartFreshOutcome.OUTCOME_UNKNOWN
            ),
        }[state]
    except KeyError, TypeError:
        raise RuntimeError("fresh start outcome is unsupported.") from None


def _cancellation_outcome(
    state: AgentRunSequentialCommandResultState,
) -> SequentialHttpCancellationFreshOutcome:
    try:
        return {
            AgentRunSequentialCommandResultState.CANCELLED: (
                SequentialHttpCancellationFreshOutcome.CANCELLED
            ),
            AgentRunSequentialCommandResultState.CANCELLATION_IN_PROGRESS: (
                SequentialHttpCancellationFreshOutcome.CANCELLATION_IN_PROGRESS
            ),
            AgentRunSequentialCommandResultState.REVISION_CONFLICT: (
                SequentialHttpCancellationFreshOutcome.REVISION_CONFLICT
            ),
            AgentRunSequentialCommandResultState.ALREADY_TERMINAL: (
                SequentialHttpCancellationFreshOutcome.ALREADY_TERMINAL
            ),
            AgentRunSequentialCommandResultState.UNAVAILABLE: (
                SequentialHttpCancellationFreshOutcome.UNAVAILABLE
            ),
            AgentRunSequentialCommandResultState.OUTCOME_UNKNOWN: (
                SequentialHttpCancellationFreshOutcome.OUTCOME_UNKNOWN
            ),
        }[state]
    except KeyError, TypeError:
        raise RuntimeError("fresh cancellation outcome is unsupported.") from None


def _require_methods(value: Any, names: tuple[str, ...]) -> None:
    if any(not callable(getattr(value, name, None)) for name in names):
        raise TypeError("sequential HTTP command dependency is incomplete.")


def _validated_start_idempotency_key(
    command: SequentialHttpStartCommand,
    value: str,
) -> str:
    if type(command) is not SequentialHttpStartCommand:
        raise TypeError("sequential HTTP start command is unavailable.")
    command.__post_init__()
    if type(value) is not str:
        raise TypeError("sequential HTTP start command is unavailable.")
    token = command.challenge_packet.challenge_token.to_transport_value()
    if hmac.compare_digest(token.encode("ascii"), value.encode("utf-8")):
        raise ValueError("sequential HTTP start command is unavailable.")
    return validate_sequential_http_idempotency_key(value)


def _default_timestamp_now() -> str:
    return datetime.now(UTC).replace(microsecond=0).strftime("%Y-%m-%dT%H:%M:%SZ")


__all__ = ("SequentialHttpAgentRunCommandCoordinator",)
