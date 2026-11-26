"""Freeze acknowledged model/tool Move facts without closing their Run."""

from __future__ import annotations

from contextlib import contextmanager, nullcontext
from dataclasses import replace
from datetime import UTC, datetime
from threading import current_thread, get_ident

from branespace.app.services.agents.runs.sequential.execution.coordinator.results import (
    SequentialAgentRunExecutionResult,
)
from branespace.app.services.agents.runs.sequential.execution.coordinator.terminal_results import (
    _known_terminal_result,
)
from branespace.app.services.agents.runs.sequential.execution.lifecycle.cancellation import (
    SEQUENTIAL_CANCELLATION_OUTCOME_UNKNOWN_REASON,
    SequentialCancellationResult,
)
from branespace.app.services.agents.runs.sequential.execution.lifecycle.lifecycle_types import (
    SequentialMoveIntentEvidence,
    SequentialMoveLifecycleSnapshot,
    SequentialMoveOutcomeUnknown,
    SequentialMoveRecord,
    SequentialMoveRole,
    SequentialMoveTerminalEvidence,
)
from branespace.app.services.agents.runs.sequential.execution.lifecycle.live_cancellation import (
    _compose_sequential_agent_run_cancellation,
)
from branespace.app.services.agents.tools.execution.model_moves import FunctionToolModelMoves
from branespace.app.services.agents.tools.execution.operations import (
    FunctionToolInvocationJournal,
)
from branespace.kernel.domain.agents.sequential.admission.sequential_run_delegations import (
    SequentialRunDelegationState,
)
from branespace.kernel.domain.agents.sessions.session_turns import AgentSessionTurnState
from branespace.kernel.domain.extensions.runtime import JobState, MoveState, RunState
from branespace.kernel.domain.tools.agent.authority.initial_consent import (
    FUNCTION_TOOL_TURN_RUN_BOUND_EVENT_TYPE,
)
from branespace.kernel.domain.tools.agent.values.primitives import MAX_TOOL_CALLS


def freeze_function_tool_lifecycle(
    *, model, journal, poisoned, outcome_unknown, cancellation_revoked, retained=()
):
    """Freeze existing acknowledgements without acquiring terminal authority.

    Counts refer to admitted Move attempts and their known completed returns.
    Pre-Move proposal refusals and other semantic operations are not Moves.
    The terminalizer still needs worker termination, Root currentness and its
    aggregate canonical fact check; this snapshot is not terminal authority.
    """
    if (
        type(model) is not FunctionToolModelMoves
        or type(journal) is not FunctionToolInvocationJournal
        or model._storage is not journal._storage
        or model._history != journal._history
        or model._bound.identity.run_id != journal._run_id
        or model._bound.identity.worker_generation_id != journal._worker_generation
        or model._bound.document.function_tool_bindings != journal._bindings
        or model._thread != get_ident()
        or journal._thread != get_ident()
        or model._busy
        or journal._busy
        or not model._closed
        or any(type(flag) is not bool for flag in (poisoned, outcome_unknown, cancellation_revoked))
    ):
        raise SequentialMoveOutcomeUnknown("function_tool_lifecycle_custody_unavailable")
    try:
        records = acknowledged_function_tool_lifecycle_records(
            model=model, journal=journal, retained=retained
        )
        moves = tuple(record.move for record in records)
        return SequentialMoveLifecycleSnapshot(
            callback_attempt_count=len(records),
            callback_return_count=sum(move.state is MoveState.COMPLETED for move in moves),
            records=tuple(records),
            poisoned=poisoned,
            outcome_unknown=outcome_unknown
            or any(move.state is MoveState.RUNNING for move in moves),
            cancellation_revoked=cancellation_revoked,
        )
    except Exception:
        raise SequentialMoveOutcomeUnknown("function_tool_lifecycle_readback_unknown") from None


@contextmanager
def function_tool_lifecycle_readback(*, model, journal, storage_phase=None):
    """Read one exact model/tool history, without acquiring new callback authority."""
    if model._storage is not journal._storage or model._history != journal._history:
        raise ValueError("function_tool_lifecycle_storage_changed")
    context = model._snapshot() if storage_phase is None else nullcontext(storage_phase)
    with context as phase:
        model._require_storage(phase)
        journal._require_storage(phase)
        yield phase
        model._require_storage(phase)
        journal._require_storage(phase)


def read_function_tool_lifecycle_records(
    *, model, journal, retained=(), storage_phase=None, parents=None
):
    """Read back the exact acknowledged union owned by the serial callback services."""
    with function_tool_lifecycle_readback(
        model=model, journal=journal, storage_phase=storage_phase
    ) as phase:
        records = acknowledged_function_tool_lifecycle_records(
            model=model, journal=journal, retained=retained
        )
        invocations = phase.session.tool_invocations
        identities = tuple(journal._records)
        if identities:
            read_set = getattr(invocations, "get_many", None)
            if callable(read_set) and 1 < len(identities) <= MAX_TOOL_CALLS:
                if read_set(identities) != tuple(journal._records.values()):
                    raise ValueError("function_tool_lifecycle_invocation_changed")
            elif any(
                invocations.get(identity) != journal._records[identity] for identity in identities
            ):
                raise ValueError("function_tool_lifecycle_invocation_changed")
        store = phase.session.runtime
        if parents is None:
            moves = tuple(store.list_moves_for_run(model._bound.identity.run_id))
        else:
            job, run = parents
            if run.id != model._bound.identity.run_id:
                raise ValueError("function_tool_lifecycle_parent_changed")
            acquire = getattr(type(store), "get_job_run_moves", None)
            observed = (
                acquire(store, job.id, run.id, prefix_limit=len(records) + 1)
                if callable(acquire)
                else NotImplemented
            )
            if observed is NotImplemented:
                return NotImplemented
            observed_job, observed_run, moves = observed
            if (observed_job, observed_run) != parents:
                raise ValueError("function_tool_lifecycle_parent_changed")
        if tuple(record.move for record in records) != moves:
            raise ValueError
    return records


def acknowledged_function_tool_lifecycle_records(*, model, journal, retained=()):
    """Compose existing acknowledgements for staging; never authorize delivery.

    Delivery and terminal readback compare these records with fresh durable
    state. Missing acknowledgements cannot be manufactured by a later read.
    """
    if model._storage is not journal._storage or model._history != journal._history:
        raise ValueError("function_tool_lifecycle_storage_changed")
    records = list(model._records)
    for invocation_id, acknowledged in journal._records.items():
        role = SequentialMoveRole.TOOL_INVOCATION
        records.append(
            SequentialMoveRecord(
                callback_ordinal=acknowledged.move.sequence,
                role=role,
                move=acknowledged.move,
                intent=SequentialMoveIntentEvidence(
                    role=role, intent_event_id=acknowledged.reservation_event_id
                ),
                terminal=None
                if acknowledged.settlement is None
                else SequentialMoveTerminalEvidence(
                    role=role,
                    terminal_event_ids=(acknowledged.settlement_event_id,),
                    relation_id=invocation_id,
                ),
            )
        )
    merged = {record.move.id: record for record in records}
    for record in retained:
        if type(record) is not SequentialMoveRecord or (
            record.move.id in merged and merged[record.move.id] != record
        ):
            raise ValueError("function_tool_retained_prefix_changed")
        merged[record.move.id] = record
    records = tuple(sorted(merged.values(), key=lambda record: record.move.sequence))
    moves = tuple(record.move for record in records)
    if (
        model._calls != len(model._records)
        or any(move.sequence != ordinal for ordinal, move in enumerate(moves, 1))
        or any(move.state in (MoveState.RUNNING, MoveState.FAILED) for move in moves[:-1])
    ):
        raise ValueError("function_tool_acknowledged_prefix_incomplete")
    return records


class FunctionToolSessionUnavailable(RuntimeError):
    """No current callback authority could be established; not an effect result."""


class _FunctionToolTurnCurrentness:
    """Require the live worker, the original turn claim and its durable parents."""

    __slots__ = ()

    def _require_parent_facts(self, job, run, delegation):
        self._check()
        if (
            job is None
            or run is None
            or delegation is None
            or job.state is not JobState.RUNNING
            or run.state is not RunState.RUNNING
            or delegation.state
            not in {
                SequentialRunDelegationState.ACTIVE,
                SequentialRunDelegationState.EXPIRED,
                SequentialRunDelegationState.EXHAUSTED,
            }
            or delegation.active_operation_id is not None
            or delegation.revision < self._delegation.revision
            or not self._lineage.matches(
                captured_job=self._job,
                captured_run=self._run,
                captured_delegation=self._delegation,
                binding=self._binding,
                authority_scope=self._authority,
                job=job,
                run=run,
                delegation=delegation,
            )
        ):
            raise FunctionToolSessionUnavailable("function_tool_session_lineage_changed")

    def _turn_cancellation_requested(self, *, storage_phase=None, row_read=None):
        if current_thread() is not self._thread:
            raise FunctionToolSessionUnavailable("function_tool_session_turn_changed")
        if storage_phase is None:
            if row_read is not None:
                raise FunctionToolSessionUnavailable("function_tool_terminal_phase_missing")
            with self._storage.read("artifact.cancellation") as phase:
                return self._turn_cancellation_requested(storage_phase=phase)
        self._require_persistence(storage_phase, storage_phase.scope)
        rows = None
        if row_read is not None:
            from .terminal_facts import read_terminal_parent_rows

            rows = read_terminal_parent_rows(row_read, live=self, phase=storage_phase).turn
        turn = self._require_turn_current(phase=storage_phase, allow_cancellation=True, rows=rows)
        return turn is not None and turn.state is AgentSessionTurnState.CANCELLATION_REQUESTED

    def _require_turn_current(
        self, *, phase, allow_cancellation=False, connection=None, persistence=None, rows=None
    ):
        turn = self._read_turn_claim(
            phase=phase,
            allow_cancellation=allow_cancellation,
            connection=connection,
            persistence=persistence,
            rows=rows,
        )
        current = turn
        if (
            allow_cancellation
            and turn is not None
            and self._turn is not None
            and turn.state is AgentSessionTurnState.CANCELLATION_REQUESTED
            and turn.revision == self._turn.revision + 1
            and turn.latest_event_sequence > self._turn.latest_event_sequence
        ):
            current = replace(
                turn,
                **{
                    key: getattr(self._turn, key)
                    for key in (
                        "state",
                        "revision",
                        "latest_event_id",
                        "latest_event_sequence",
                        "reason_code",
                        "reason",
                        "updated_at",
                    )
                },
            )
        if current != self._turn:
            raise FunctionToolSessionUnavailable("function_tool_session_turn_changed")
        return turn

    def _read_turn_claim(
        self, *, phase, allow_cancellation=False, connection=None, persistence=None, rows=None
    ):
        # Legacy fixture Runs have no canonical association. Once present, the
        # immutable event prevents a projection edit from erasing this fence.
        try:
            selected = self._selected if persistence is None else persistence
            if connection is not None:
                raise ValueError
            if rows is None:
                rows = selected.turn(job_id=self._job.id, run_id=self._run.id, phase=phase)
            if rows is None:
                return None
            return self._require_turn_claim_rows(rows, allow_cancellation=allow_cancellation)
        except ValueError, StopIteration:
            raise FunctionToolSessionUnavailable("function_tool_session_turn_changed") from None

    def _validate_turn_claim_rows(self, rows, read_turn, *, allow_cancellation=False):
        try:
            turn = read_turn(rows)
            bound = next(
                event
                for event in rows.lifecycle
                if event.event_type == FUNCTION_TOOL_TURN_RUN_BOUND_EVENT_TYPE
            )
            metadata = self._job.payload
            if (
                turn.state is not AgentSessionTurnState.RUNNING
                and not (
                    allow_cancellation
                    and turn.state is AgentSessionTurnState.CANCELLATION_REQUESTED
                )
                or turn.selection.preset_id != self._profile.record.preset_id
                or turn.selection.preset_revision != self._profile.record.revision
                or turn.execution_profile != self._binding.payload["execution_profile"]
                or (turn.job_id, turn.run_id, turn.agent_run_invocation_id)
                != (self._job.id, self._run.id, metadata["invocation_id"])
                or bound.payload["agent_binding_digest"]
                != self._current_binding_digest("function_tool_session_turn_changed")
                or bound.payload["host_generation_id"]
                != self._binding.payload["host_generation_id"]
                or bound.payload["plan_commitment"] != metadata["plan_commitment"]
                or rows.challenge.payload["delegation_id"] != self._delegation.delegation_id
                or any(
                    getattr(turn.selection, key) != self._binding.payload[key]
                    for key in (
                        "agent_provider_id",
                        "agent_provider_plugin_id",
                        "model_provider_id",
                        "model_provider_plugin_id",
                        "model_id",
                    )
                )
            ):
                raise ValueError
            return turn
        except ValueError, StopIteration:
            raise FunctionToolSessionUnavailable("function_tool_session_turn_changed") from None

    def _require_live_worker(self, *, allow_ready=True):
        self._check()
        worker, recipe = self._worker, self._profile.agent.worker_recipe
        with worker._lock:
            affinity = worker._semantic_affinity
            if (
                worker._process.poll() is not None
                or worker._state not in ({"ready", "executing"} if allow_ready else {"executing"})
                or worker.worker_generation_id != self._worker_generation
                or worker.provider_identity != (recipe.provider_id, recipe.provider_plugin_id)
                or worker.launch_identity[:9]
                != (
                    recipe.activated_manifest_digest,
                    recipe.runtime_artifact_revision,
                    *recipe.contract_sidecar_identity,
                    recipe.execution_profile,
                    recipe.facet_id,
                    recipe.staged_module_name,
                    recipe.handler_name,
                )
                or (
                    worker._state == "executing"
                    and (
                        affinity is None
                        or affinity.run_id != self._run.id
                        or affinity.session_id != self._session_id
                    )
                )
            ):
                raise FunctionToolSessionUnavailable("function_tool_session_worker_changed")


_UNAVAILABLE = "function_tool_coordinator_unavailable"


def _begin_requested_cancellation(host, claim, live, terminalizer, *, after_worker_return=False):
    # The reaped worker has no remaining callbacks. External attempts close at
    # return; only its original owner can finish the observed durable request.
    reservation = (
        host._reserve_terminal_cancellation_attempt()
        if after_worker_return
        else host.reserve_cancellation_attempt()
    )
    if reservation is None:
        if host.cancellation_requested():
            return _compose_sequential_agent_run_cancellation(
                storage=live._selected.storage, currentness=live, terminalizer=terminalizer
            )
        raise RuntimeError(_UNAVAILABLE)
    cancellation = None
    try:
        cancellation = _compose_sequential_agent_run_cancellation(
            storage=live._selected.storage, currentness=live, terminalizer=terminalizer
        )
        with live._storage.read("run.cancellation.delegation") as phase:
            delegation = phase.session.sequential_delegations.get(claim.delegation.delegation_id)
        timestamp = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
        result = cancellation.begin_cancellation(
            job_id=claim.job.id,
            run_id=claim.run.id,
            delegation_id=claim.delegation.delegation_id,
            expected_delegation_revision=delegation.revision,
            owner=host,
            reason_code=None,
            revoked_at=timestamp,
            closed_at=timestamp,
        )
    except Exception:
        result = SequentialCancellationResult(
            state="outcome_unknown", reason_code=SEQUENTIAL_CANCELLATION_OUTCOME_UNKNOWN_REASON
        )
    host.publish_cancellation_result(reservation, result)
    return cancellation


def _claim_cancellation_continuation(host, claim):
    remaining = (
        datetime.fromisoformat(claim.delegation.scope.expires_at) - datetime.now(UTC)
    ).total_seconds()
    return host.claim_cancellation_continuation(
        timeout_seconds=max(0.0, min(host._cancellation_handoff_max_seconds, remaining))
    )


def _finish_requested_cancellation(host, claim, cancellation):
    continuation = _claim_cancellation_continuation(host, claim)
    if continuation is None:
        return None  # The settled attempt proved no effect and released its reservation.
    result = continuation.result
    if continuation.custody is not None:
        result = cancellation.finish_cancellation(continuation.custody)
    terminal = None if result is None else result.terminalization
    if result is not None and result.state == "cancelled" and terminal is not None:
        return _terminal_result(terminal, claim, native=host._native)
    return SequentialAgentRunExecutionResult(
        state="outcome_unknown",
        reason_code="function_tool_cancellation_unknown",
        job_id=claim.job.id,
        run_id=claim.run.id,
        terminalization=terminal,
    )


def _terminal_result(terminal, claim, *, native=None, reported_tool_error_invocation_id=None):
    if terminal.state in {"succeeded", "failed", "cancelled"}:
        return _known_terminal_result(
            claim=claim,
            terminal=terminal,
            observation=None if native is None else native.observation,
            image_drafts=None if native is None else native.image_drafts,
        )
    return SequentialAgentRunExecutionResult(
        state=terminal.state,
        reason_code=terminal.reason_code,
        job_id=claim.job.id,
        run_id=claim.run.id,
        terminalization=terminal,
        reported_tool_error_invocation_id=(
            reported_tool_error_invocation_id if terminal.state == "outcome_unknown" else None
        ),
    )
