"""Prepare current lineage, then apply one callback-free Context publication."""

from dataclasses import asdict, dataclass, replace
from uuid import uuid4

from branespace.data_layer.common.transactions.canonical_commands import (
    capture_command_implementations,
)
from branespace.data_layer.common.transactions.observations import detached, prompt_domain_command
from branespace.data_layer.common.transactions.phase import (
    StorageObservationPhase,
    _ClosedCommandPhase,
)
from branespace.kernel.domain.model_context.budgets import ContextBudgetError
from branespace.kernel.domain.model_context.compaction import CompactionPhase, CompactionProgress
from branespace.kernel.domain.model_context.native_request import native_request_bytes
from branespace.kernel.domain.model_context.persistence import (
    CONTEXT_COVERAGE_RECORDED,
    CONTEXT_EVENT_SOURCE,
    CONTEXT_GENERATION_BRANE,
    CONTEXT_GENERATION_PUBLISHED,
    CONTEXT_INPUT_RECORDED,
    CONTEXT_OPERATION_STARTED,
    CONTEXT_OPERATION_STATUS,
    CONTEXT_SUMMARY_BRANE,
    CONTEXT_TERMINAL_PHASES,
    OPERATION_CONTEXT_GENERATION,
    SUMMARY_CONTENT,
    SUMMARY_CONTENT_SCHEMA,
    SUMMARY_COVERAGE,
    SUMMARY_INPUT,
    context_operation_status,
)
from branespace.kernel.domain.model_context.record_deltas import (
    generation_namespace,
    generation_rows,
)
from branespace.kernel.ports.models.context_journal import (
    ContextPublicationCommand,
    ContextPublicationRequest,
)
from branespace.kernel.ports.substrate.transactions import TransactionScopeError

from .event_sets import append_context_events
from .progress import _require_operation
from .progress_reads import read_progress_events
from .publication_graph import PublicationGraph, classify_context_commit, preserved_context_domains
from .publication_units import publication_record


@dataclass(frozen=True)
class _Acquisition:
    phase: object
    request: ContextPublicationRequest
    progress: CompactionProgress
    checkpoint: object
    namespace: str
    ancestors: tuple
    units: tuple


def _phase(session, scope):
    phase = session.transactions._storage_phase
    if (
        type(phase) is not StorageObservationPhase
        or phase.session is not session
        or scope is None
        or phase.scope is not scope
        or session.transactions._scope is not scope
    ):
        raise TransactionScopeError("Context publication requires its original admitted writer.")
    return phase


def prepare_publication(session, request, *, scope, dialect):
    phase = _phase(session, scope)
    try:
        phase.require_unchanged(scope, phase._initial)
        if type(request) is not ContextPublicationRequest:
            raise ContextBudgetError("Context publication requires its exact request.")
        request.__post_init__()
        request = detached(request)
        if hasattr(phase, "_context_publication"):
            raise TransactionScopeError("Context publication acquisition was already used.")
        facts = read_progress_events(
            session,
            request.principal,
            request.conversation_id,
            request.operation_id,
            phase.observation,
            dialect=dialect,
            implementations=_COMMAND_IMPLEMENTATIONS,
            publication=True,
            generation_namespace=request.generation_namespace,
        )
        parent_window = None
        if request.generation_namespace is not None and facts is not NotImplemented:
            facts, parent_window = facts
        if facts is NotImplemented:
            _require_operation(session, request, operation_id=request.operation_id)
            statuses = session.events.list_events_by_type(
                event_types=(CONTEXT_OPERATION_STATUS,), operation_id=request.operation_id
            )
        else:
            statuses = tuple(
                event for event in facts if event.event_type == CONTEXT_OPERATION_STATUS
            )
        previous = context_operation_status(statuses, request.operation_id)
        if previous is None or previous.phase.value in CONTEXT_TERMINAL_PHASES:
            raise ContextBudgetError("context operation cannot publish")
        if facts is NotImplemented:
            starts = session.events.list_events_by_type(
                event_types=(CONTEXT_OPERATION_STARTED,), operation_id=request.operation_id
            )
        else:
            starts = tuple(
                event for event in facts if event.event_type == CONTEXT_OPERATION_STARTED
            )
        if (
            len(starts) != 1
            or starts[0].source != CONTEXT_EVENT_SOURCE
            or starts[0].payload.get("conversation_id") != request.conversation_id
        ):
            raise ContextBudgetError("Context publication start is invalid.")
        namespace = generation_namespace(starts[0].payload)
        if parent_window is not None and namespace == request.generation_namespace:
            from branespace.data_layer.common.agent_custody.graph_sets.rowsets import event_decoder

            from .records import generation_window

            ancestors = generation_window(parent_window, event_decoder(dialect))
        else:
            ancestors = session.events.read_context_record_window(
                namespace=namespace, event_type=CONTEXT_GENERATION_PUBLISHED
            )
        units = () if not ancestors else tuple(generation_rows(ancestors[0], window=ancestors))
        phase.require_unchanged(scope, phase._initial)
        phase._context_publication = _Acquisition(
            phase, request, previous, phase._initial, namespace, ancestors, units
        )
    except BaseException:
        phase.close()
        raise


def apply_publication(session, command, *, scope, dialect):
    admitted = _phase(session, scope)
    fixed = None
    try:
        acquisition = getattr(admitted, "_context_publication", None)
        if type(acquisition) is not _Acquisition or acquisition.phase is not admitted:
            raise TransactionScopeError("Context publication lost its original acquisition.")
        admitted._context_publication = None  # A failed or successful apply cannot be replayed.
        if type(command) is not ContextPublicationCommand:
            raise ContextBudgetError("Context publication requires its exact command.")
        command.__post_init__()
        command = detached(command)
        command.__post_init__()
        if command.request != acquisition.request:
            raise TransactionScopeError("Context publication changed its acquired ownership.")
        admitted.require_unchanged(scope, acquisition.checkpoint)
        fixed = _ClosedCommandPhase(session, scope, admitted.observation, dialect, parent=admitted)
        fixed._event_appenders = (session.events,)
        known = getattr(admitted, "_publication_source_rows", None)
        if (
            known is not None
            and known[0] is acquisition
            and known[1] == admitted.read_checkpoint(scope)
        ):
            fixed._publication_source_ids = known[2]
        session.transactions._storage_phase = fixed
        domains = preserved_context_domains(
            session, dialect, _COMMAND_IMPLEMENTATIONS, content=True
        )
        with prompt_domain_command(
            session.transactions,
            preserved=domains,
            fragments=(session.structured_content,),
        ):
            result = _write(fixed, command, acquisition, dialect=dialect)
        classify_context_commit(fixed, dialect, acquisition.checkpoint[1], domains)
        session._require_read_participants()
        witness = fixed.witness()
        fixed.close()
        session.transactions._storage_phase = admitted
        admitted.require_scope(scope)
        admitted._accepted = admitted, witness
        return result
    except BaseException:
        admitted.close()
        raise
    finally:
        if fixed is not None:
            fixed.close()
        session.transactions._storage_phase = admitted


def _write(phase, command, acquisition, *, dialect):
    previous = acquisition.progress
    graph = PublicationGraph(phase, command, dialect)
    operation_id = command.request.operation_id
    summaries = dict(command.existing_summaries)

    def append(kind, payload):
        return graph.append(kind, CONTEXT_EVENT_SOURCE, {"operation_id": operation_id, **payload})

    for derived in command.summaries:
        summary = derived.unit
        summary_id = graph.owned_brane(CONTEXT_SUMMARY_BRANE)
        stored = phase.session.structured_content.publish(
            brane_id=summary_id,
            schema_id=SUMMARY_CONTENT_SCHEMA,
            content=native_request_bytes({"text": derived.text}),
            scope=phase.scope,
        )
        graph.link(
            SUMMARY_CONTENT,
            ("summary", "brane", summary_id),
            ("content", "object", str(stored.object_id)),
        )
        for index, item in enumerate(derived.inputs):
            parent = summaries.get(item.handle) if item.role == "summary" else None
            if item.role == "summary" and parent is None:
                raise ContextBudgetError("summary parent unavailable")
            for source_position, source in enumerate(
                (None,) if parent is not None else item.sources
            ):
                event = append(
                    CONTEXT_INPUT_RECORDED,
                    {
                        "summary_id": summary_id,
                        "position": index,
                        "source_position": source_position,
                        "role": item.role,
                        "content_digest": item.content_digest,
                        "parent_summary_id": parent,
                        "source": None if source is None else asdict(source),
                    },
                )
                graph.link(
                    SUMMARY_INPUT,
                    ("summary", "brane", summary_id),
                    ("input", "brane", parent or source.source_id),
                    ("position", "event", event.id),
                )
        for index, source in enumerate(summary.sources):
            event = append(
                CONTEXT_COVERAGE_RECORDED,
                {"summary_id": summary_id, "position": index, **asdict(source)},
            )
            graph.link(
                SUMMARY_COVERAGE,
                ("summary", "brane", summary_id),
                ("source", "brane", source.source_id),
                ("coverage", "event", event.id),
            )
        summaries[summary.handle] = summary_id
    generation_id = str(uuid4())
    record = publication_record(command, summaries, acquisition)
    measurement = command.measurement
    published = {
        "operation_id": operation_id,
        "generation_id": generation_id,
        "request_digest": measurement.request_digest,
        "input_tokens": measurement.input_tokens,
        "count_kind": measurement.kind.value,
        "budget_commitment": command.budget_commitment,
        "unit_count": len(command.units),
        "summary_count": len(command.summaries),
        "conversation_id": command.request.conversation_id,
        "parent_operation_id": acquisition.namespace,
        "record": record,
        "has_summary_units": any(unit.role == "summary" for unit in command.units),
    }
    completion = CompactionProgress(
        operation_id,
        CompactionPhase.COMPLETED,
        input_tokens=previous.input_tokens,
        prepared_tokens=measurement.input_tokens,
        count_kind=measurement.kind,
    )
    status = {
        key: value
        for key, value in asdict(completion).items()
        if key != "revision" and value is not None
    }
    terminal = (
        (CONTEXT_GENERATION_PUBLISHED, CONTEXT_EVENT_SOURCE, published),
        (CONTEXT_OPERATION_STATUS, CONTEXT_EVENT_SOURCE, {"operation_id": operation_id, **status}),
    )

    def omissions():
        return (
            (
                "kernel.context.source.omitted",
                CONTEXT_EVENT_SOURCE,
                {
                    "operation_id": operation_id,
                    "generation_id": generation_id,
                    "position": index,
                    "reason": "recent_history_strategy",
                    **asdict(source),
                },
            )
            for index, source in enumerate(command.omitted_sources)
        )

    event = NotImplemented
    if (
        not command.summaries
        and len(command.omitted_sources) <= 27
        and preserved_context_domains(
            phase.session, dialect, _COMMAND_IMPLEMENTATIONS, content=True
        )
    ):
        event = graph.write_generation(
            generation_id,
            CONTEXT_GENERATION_BRANE,
            operation_id=operation_id,
            link_kind=OPERATION_CONTEXT_GENERATION,
            omitted=omissions(),
            terminal=terminal,
        )
    if event is NotImplemented:
        graph.owned_brane(CONTEXT_GENERATION_BRANE, identity=generation_id)
        append_context_events(phase, dialect, command.request.actor_id, omissions())
        graph.link(
            OPERATION_CONTEXT_GENERATION,
            ("operation", "brane", operation_id),
            ("generation", "brane", generation_id),
        )
        graph.flush()
        _, event = append_context_events(phase, dialect, command.request.actor_id, terminal)
    return generation_id, summaries, replace(completion, revision=event.sequence)


_COMMAND_IMPLEMENTATIONS = capture_command_implementations(globals())
