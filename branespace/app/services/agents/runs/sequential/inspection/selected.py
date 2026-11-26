"""Coherent standard-Agent inspection through the selected storage contracts."""

from collections import Counter

from branespace.app.services.agents.runs.sequential.execution.lifecycle.lifecycle_types import (
    SEQUENTIAL_COMPUTER_EXECUTION_MOVE_TYPE,
    SEQUENTIAL_IMAGE_GENERATION_MOVE_TYPE,
    SEQUENTIAL_MEMORY_RECALL_MOVE_TYPE,
    SEQUENTIAL_MODEL_INFERENCE_MOVE_TYPE,
    SEQUENTIAL_WEB_SEARCH_MOVE_TYPE,
)
from branespace.app.services.agents.runs.sequential.execution.terminal.fact_contracts import (
    SequentialTerminalIntegrityError,
)
from branespace.app.services.agents.runs.sequential.execution.terminal.fact_inventory import (
    _MEMORY_TYPES,
    _ROOT_TYPES,
    _correlated_inventory,
)
from branespace.app.services.agents.runs.sequential.execution.terminal.terminalization import (
    SEQUENTIAL_CANCELLATION_CLOSURE_EVENT_TYPE,
    SEQUENTIAL_FAILURE_CLOSURE_EVENT_TYPE,
)
from branespace.app.services.agents.runs.sequential.memory.execution.callback_contracts import (
    SEQUENTIAL_MEMORY_RECALL_RELATION_TYPE,
)
from branespace.app.services.agents.runs.sequential.memory.execution.observation import (
    SEQUENTIAL_OBSERVATION_CLAIM_EVENT_TYPE,
    SEQUENTIAL_OBSERVATION_TERMINAL_EVENT_TYPE,
)
from branespace.kernel.domain.agents.runs.agent_run_primitives import (
    AGENT_RUN_MODEL_INFERENCE_RELATION_TYPE,
)
from branespace.kernel.domain.agents.runs.capability_invocation_traces import (
    CAPABILITY_INVOCATION_TRACED_EVENT_TYPE,
)
from branespace.kernel.domain.agents.sequential.admission.sequential_run_challenges import (
    SequentialRunSupervisedChallengeState,
)
from branespace.kernel.domain.agents.sequential.computer.sequential_computer_executions import (
    SEQUENTIAL_RUN_COMPUTER_EXECUTION_RELATION_TYPE,
)
from branespace.kernel.domain.agents.sequential.computer.sequential_computer_operation_approvals import (
    pending_computer_approval_matches_root,
)
from branespace.kernel.domain.agents.sequential.contracts.sequential_native_tool_facts import (
    SEQUENTIAL_NATIVE_TOOL_RELATION_TYPE,
)
from branespace.kernel.domain.agents.sequential.contracts.sequential_recorded_job_metadata import (
    validate_recorded_sequential_agent_run_job_metadata,
)
from branespace.kernel.domain.agents.sequential.contracts.sequential_session_metadata import (
    SEQUENTIAL_AGENT_RUN_JOB_TYPE,
)
from branespace.kernel.domain.extensions.runtime import MoveState
from branespace.kernel.domain.memory.memory_operations import MEMORY_RECALL_CAPABILITY_NAME
from branespace.kernel.domain.tools.agent.values.primitives import require_correlation_id
from branespace.kernel.ports.tools.inspection import (
    SequentialHttpStartMetadataRows,
    SequentialInspectionRows,
)

from .inspection import SequentialInspectionStructuralInvalid, SequentialInspectionUnavailable
from .selected_facts import move_rows, read_move_evidence
from .snapshot import (
    sequential_inspection_snapshot_from_rows,
    validate_sequential_inspection_move_chunk,
)

_RELATION_TYPES = (
    SEQUENTIAL_MEMORY_RECALL_RELATION_TYPE,
    AGENT_RUN_MODEL_INFERENCE_RELATION_TYPE,
    SEQUENTIAL_RUN_COMPUTER_EXECUTION_RELATION_TYPE,
    SEQUENTIAL_NATIVE_TOOL_RELATION_TYPE,
)
_NATIVE_TYPES = {SEQUENTIAL_IMAGE_GENERATION_MOVE_TYPE, SEQUENTIAL_WEB_SEARCH_MOVE_TYPE}


class SelectedSequentialInspectionReader:
    """Each read opens one selected snapshot and validates its captured history."""

    def __init__(self, *, storage_provider, expected_history=None):
        self._provider = storage_provider
        self._history = expected_history

    def _read(self, operation):
        try:
            with self._provider.session(readonly=True) as storage, storage.read_snapshot():
                history = storage.history.require_current(self._history)
                result = operation(storage)
                storage.history.require_current(history)
                return result
        except SequentialInspectionStructuralInvalid:
            raise
        except (ValueError, KeyError, TypeError, SequentialTerminalIntegrityError) as exc:
            raise SequentialInspectionStructuralInvalid(
                "sequential inspection rows are invalid."
            ) from exc
        except Exception as exc:
            raise SequentialInspectionUnavailable("sequential inspection is unavailable.") from exc

    def read_challenge(self, *, challenge_id):
        require_correlation_id(challenge_id)
        return self._read(lambda storage: storage.sequential_challenges.get(challenge_id))

    def read_start(self, *, challenge_id, move_chunk_validator):
        require_correlation_id(challenge_id)

        def read(storage):
            challenge = storage.sequential_challenges.get(challenge_id)
            if challenge is None:
                return SequentialHttpStartMetadataRows(None, (), None)
            jobs = storage.runtime.read_jobs_for_invocation(
                job_type=SEQUENTIAL_AGENT_RUN_JOB_TYPE,
                invocation_id=challenge.payload["invocation_id"],
                limit=2,
            )
            rows = None
            if challenge.state is SequentialRunSupervisedChallengeState.CONSUMED:
                rows = read_run_rows(
                    storage,
                    job_id=challenge.payload["job_id"],
                    after_sequence=0,
                    page_limit=1,
                    validate_moves=move_chunk_validator,
                )
            return SequentialHttpStartMetadataRows(challenge, tuple(job.id for job in jobs), rows)

        return self._read(read)

    def read_cancellation(self, *, job_id, move_chunk_validator):
        require_correlation_id(job_id)
        return self._read(
            lambda storage: read_run_rows(
                storage,
                job_id=job_id,
                after_sequence=0,
                page_limit=1,
                validate_moves=move_chunk_validator,
            )
        )

    def read_sequential_inspection_snapshot(self, *, job_id, after_sequence, page_limit):
        _require_bounds(job_id, after_sequence, page_limit)

        def read(storage):
            rows = read_run_rows(
                storage,
                job_id=job_id,
                after_sequence=after_sequence,
                page_limit=page_limit,
                validate_moves=validate_sequential_inspection_move_chunk,
            )
            return None if rows is None else sequential_inspection_snapshot_from_rows(rows)

        return self._read(read)

    def read(self, *, job_id, after_sequence, page_limit, move_chunk_validator):
        """The same coherent rows support canonical and live-owner classifications."""
        _require_bounds(job_id, after_sequence, page_limit)
        return self._read(
            lambda storage: read_run_rows(
                storage,
                job_id=job_id,
                after_sequence=after_sequence,
                page_limit=page_limit,
                validate_moves=move_chunk_validator,
            )
        )


def _require_bounds(job_id, after_sequence, page_limit):
    require_correlation_id(job_id)
    if (
        type(after_sequence) is not int
        or not 0 <= after_sequence < 2**63
        or type(page_limit) is not int
        or not 1 <= page_limit <= 256
    ):
        raise ValueError("sequential inspection bounds are invalid.")


def read_run_rows(storage, *, job_id, after_sequence, page_limit, validate_moves):
    """Inspect all facts in bounded chunks, retaining only one requested page."""
    from branespace.kernel.ports.extensions.runtime import inspection_prefix

    from .selected_facts import inspection_move_chunks

    acquired = (
        inspection_prefix(storage.runtime, job_id)
        if validate_moves is validate_sequential_inspection_move_chunk
        else None
    )
    job = storage.runtime.get_job(job_id) if acquired is None else acquired.job
    if job is None:
        return None
    if job.job_type != SEQUENTIAL_AGENT_RUN_JOB_TYPE:
        raise ValueError("sequential inspection Job type is invalid.")
    metadata = validate_recorded_sequential_agent_run_job_metadata(job.payload)
    runs = (
        storage.runtime.read_runs_for_job(job_id=job.id, limit=2)
        if acquired is None
        else (acquired.run,)
    )
    if len(runs) != 1:
        raise ValueError("sequential inspection Run is not unique.")
    run = runs[0]
    delegation = storage.sequential_delegations.get(metadata["delegation_id"])
    prefix = storage.sequential_delegations.get_move_prefix(run.id)
    if delegation is None or prefix is None:
        raise SequentialInspectionUnavailable("sequential lifecycle root is incomplete.")
    if (
        delegation.scope.job_id != job.id
        or delegation.scope.run_id != run.id
        or prefix.delegation_id != delegation.delegation_id
        or prefix.run_id != run.id
    ):
        raise ValueError("sequential inspection root is contradictory.")
    total = (
        storage.runtime.count_moves_for_run(run_id=run.id)
        if acquired is None
        else len(acquired.moves)
    )
    if type(total) is not int or not 0 <= total < 2**63 or total != prefix.move_count:
        raise ValueError("sequential Move count is contradictory.")
    page, count, completed, prior, states = [], 0, 0, None, Counter()
    computer_count, prior_recall = 0, None
    root_facts, memory_facts, operations = set(), set(), {}
    for chunk in inspection_move_chunks(storage.runtime, run.id, acquired):
        if len(chunk) > 100:
            raise ValueError("sequential inspection exceeds its read bound.")
        facts = []
        evidence = read_move_evidence(storage, chunk, invocation_id=metadata["invocation_id"])
        for move, observed in zip(chunk, evidence, strict=True):
            count += 1
            if (
                move.sequence != count
                or count > prefix.move_count
                or move.run_id != run.id
                or move.state not in {MoveState.RUNNING, MoveState.COMPLETED, MoveState.FAILED}
                or prior is not None
                and prior.move.state is not MoveState.COMPLETED
            ):
                raise ValueError("sequential Move prefix is invalid.")
            states[(move.move_type, move.state)] += 1
            if move.move_type == SEQUENTIAL_MODEL_INFERENCE_MOVE_TYPE:
                bundle = move_rows(
                    storage,
                    move,
                    observed,
                    prior_computer_count=computer_count,
                    prior_recall=prior_recall,
                )
            elif move.move_type == SEQUENTIAL_MEMORY_RECALL_MOVE_TYPE:
                if prior_recall is not None:
                    raise ValueError("sequential Recall is duplicated.")
                bundle = move_rows(
                    storage,
                    move,
                    observed,
                    prior_computer_count=computer_count,
                )
                memory_facts.update(event.id for event in bundle.events)
                prior_recall = move
            elif move.move_type == SEQUENTIAL_COMPUTER_EXECUTION_MOVE_TYPE:
                if move.state is MoveState.FAILED:
                    raise ValueError("sequential computer Move has no terminal proof.")
                bundle = move_rows(storage, move, observed, prior_computer_count=computer_count)
                if bundle.computer_operation is not None:
                    operation = bundle.computer_operation
                    if operation.operation_id in operations:
                        raise ValueError("sequential computer operation is duplicated.")
                    operations[operation.operation_id] = operation
                computer_count += 1
            elif move.move_type in _NATIVE_TYPES:
                bundle = move_rows(storage, move, observed, prior_computer_count=computer_count)
            else:
                raise SequentialInspectionUnavailable("sequential Move role is unavailable.")
            # Specific role readers must not hide a relation or native trace of another role.
            relations = storage.relations.list_relations_for_target_by_types(
                target_type="move",
                target_id=move.id,
                relation_types=_RELATION_TYPES,
                limit=2,
            )
            if {r.id for r in relations} != {r.id for r in bundle.relations}:
                raise ValueError("sequential Move has a foreign role relation.")
            if move.move_type not in _NATIVE_TYPES and storage.events.list_events_by_type(
                event_types=(CAPABILITY_INVOCATION_TRACED_EVENT_TYPE,),
                invocation_id=move.id,
                limit=1,
            ):
                raise ValueError("sequential Move has a foreign native trace.")
            root_facts.update(
                event.id for event in bundle.events if event.event_type in _ROOT_TYPES
            )
            completed += move.state is MoveState.COMPLETED
            if move.sequence > after_sequence and len(page) < page_limit:
                page.append(bundle)
            facts.append(bundle)
            prior = bundle
        validate_moves(job=job, delegation=delegation, rows=tuple(facts))
    if (
        prefix.move_count != count
        or prefix.last_move_id != (None if prior is None else prior.move.id)
        or prefix.last_move_state != (None if prior is None else prior.move.state)
    ):
        raise ValueError("sequential Move prefix projection is contradictory.")
    actual_root = _correlated_inventory(
        storage.events,
        event_types=_ROOT_TYPES,
        maximum=len(root_facts),
        invocation_id=metadata["invocation_id"],
    )
    actual_memory = _correlated_inventory(
        storage.events,
        event_types=_MEMORY_TYPES,
        maximum=len(memory_facts),
        parent_operation_id=metadata["invocation_id"],
        capability_name=MEMORY_RECALL_CAPABILITY_NAME,
    )
    if {event.id for event in actual_root} != root_facts or {
        event.id for event in actual_memory
    } != memory_facts:
        raise ValueError("sequential Move outer facts are contradictory.")
    _require_operations(storage, run_id=run.id, expected=operations)
    pending = storage.sequential_computer_approvals.get_nonterminal_for_run(run.id)
    if pending is not None and not pending_computer_approval_matches_root(
        pending,
        job=job,
        run=run,
        delegation=delegation,
        next_callback_ordinal=count + 1,
    ):
        raise ValueError("sequential computer approval lineage is contradictory.")

    def events(*types):
        return storage.events.list_events_by_type(
            event_types=types, invocation_id=metadata["invocation_id"], limit=2
        )

    terminals = events(SEQUENTIAL_OBSERVATION_TERMINAL_EVENT_TYPE)
    memory_ids = {
        event_id
        for terminal in terminals
        for event_id in (
            terminal.payload.get("memory_intent_event_id"),
            terminal.payload.get("memory_outcome_event_id"),
        )
        if type(event_id) is str
    }
    memory = tuple(
        sorted(
            (
                event
                for event_id in memory_ids
                if (event := storage.events.get_event(event_id)) is not None
            ),
            key=lambda event: event.sequence,
        )
    )
    return SequentialInspectionRows(
        job=job,
        run=run,
        delegation=delegation,
        observed_total=total,
        completed_prefix_count=completed,
        completed_computer_count=states[
            (SEQUENTIAL_COMPUTER_EXECUTION_MOVE_TYPE, MoveState.COMPLETED)
        ],
        running_computer_count=states[(SEQUENTIAL_COMPUTER_EXECUTION_MOVE_TYPE, MoveState.RUNNING)],
        page=tuple(page),
        tail=prior if prior is not None and prior.move.state is not MoveState.COMPLETED else None,
        next_after_sequence=page[-1].move.sequence
        if page and page[-1].move.sequence < count
        else None,
        success_events=events(CAPABILITY_INVOCATION_TRACED_EVENT_TYPE),
        closure_events=events(
            SEQUENTIAL_FAILURE_CLOSURE_EVENT_TYPE, SEQUENTIAL_CANCELLATION_CLOSURE_EVENT_TYPE
        ),
        observation_claim_events=events(SEQUENTIAL_OBSERVATION_CLAIM_EVENT_TYPE),
        observation_terminal_events=terminals,
        observation_memory_events=memory,
        outer_shape_valid=True,
        resource_quarantined=delegation.scope.payload["physical_resource_lock_id"]
        in storage.computer_quarantine.list_quarantining_physical_resource_lock_ids(),
        pending_computer_approval_id=None if pending is None else pending.approval_id,
        pending_computer_approval_state=None if pending is None else pending.state.value,
        pending_computer_approval_worker_generation_id=None
        if pending is None
        else pending.payload["worker_generation_id"],
        pending_computer_approval_presenter_session_id=None
        if pending is None
        else pending.payload["presenter_session_id"],
    )


def _require_operations(storage, *, run_id, expected):
    after, seen = None, set()
    while True:
        limit = min(256, len(expected) + 1 - len(seen))
        page = storage.sequential_computer_operations.read_operations_for_run(
            run_id=run_id,
            limit=limit,
            after_operation_id=after,
        )
        if len(page) > limit:
            raise ValueError("sequential computer inspection exceeds its read bound.")
        for operation in page:
            key = operation.operation_id
            if operation != expected.get(key) or key in seen or after is not None and key <= after:
                raise ValueError("sequential computer projection is contradictory.")
            seen.add(key)
            after = key
        if len(page) < limit:
            break
    if seen != set(expected):
        raise ValueError("sequential computer projection is incomplete.")
