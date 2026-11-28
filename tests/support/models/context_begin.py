"""Real-store conformance for the fixed context-start graph on every adapter."""

from contextlib import contextmanager
from dataclasses import asdict, replace
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

from branespace.app.services.models.context.journal import ContextJournal
from branespace.data_layer.common.agent_custody.context_journal import begin, graph
from branespace.kernel.domain.governance.identity import PrincipalScope, ResourceAuthorityError
from branespace.kernel.domain.model_context.budgets import ContextBudgetError
from branespace.kernel.domain.model_context.persistence import CONTEXT_OPERATION_STARTED
from branespace.kernel.domain.substrate.branes import (
    BRANE_CREATED_EVENT_TYPE,
    RELATION_CREATED_EVENT_TYPE,
)
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable
from branespace.kernel.ports.models.context_journal import ContextBeginCommand
from branespace.kernel.ports.substrate.transactions import (
    TransactionCommitOutcomeUnknownError,
    TransactionCommittedCleanupError,
    TransactionOutcomeUnknownError,
    TransactionScopeError,
)

_KINDS = (
    BRANE_CREATED_EVENT_TYPE,
    RELATION_CREATED_EVENT_TYPE,
    CONTEXT_OPERATION_STARTED,
    "test.context.acquisition.changed",
)


def command(case, **changes):
    return replace(
        ContextBeginCommand(
            principal=case.principal,
            conversation_id=case.conversation,
            actor_id="compaction.provider",
            model_target=case.target,
            compaction_provider_id="compaction.provider",
            profile_revision="profile-r1",
            process_generation="process-1",
            turn_id="turn-1",
        ),
        **changes,
    )


def _events(case):
    with case.provider.session(readonly=True) as session, session.read_snapshot():
        return session.events.list_events_by_type(event_types=_KINDS)


def _journal(case, operation_id):
    return ContextJournal(
        storage_provider=case.provider,
        principal=case.principal,
        conversation_id=case.conversation,
        operation_id=operation_id,
        actor_id=None,
    )


def canonical_graph_without_intermediate_reads(case):
    before = _events(case)
    with case.provider.session(readonly=True) as session:
        branes, relations, ownership = (
            type(session.branes),
            type(session.relations),
            type(session.ownership),
        )
    for parent in (dict(turn_id="turn-1"), dict(turn_id=None, routing_attempt_id="route-1")):
        value = command(case, **parent)
        write = begin._write

        def fixed_write(*args, _write=write, **kwargs):
            # Existing identity/history acquisition may read branes. Once that
            # authority is validated, the fixed write must use its own facts.
            with (
                patch.object(
                    branes, "get_brane", side_effect=AssertionError("intermediate brane read")
                ),
                patch.object(
                    relations, "create_relation", side_effect=AssertionError("general graph writer")
                ),
                patch.object(
                    ownership, "create", side_effect=AssertionError("reconstructed ownership")
                ),
            ):
                return _write(*args, **kwargs)

        with (
            patch.object(begin, "_write", fixed_write),
            patch.object(
                type(case.provider), "session", side_effect=AssertionError("general session")
            ),
        ):
            operation_id = case.provider.begin_context_operation(value)
        events = _events(case)
        added = events[len(before) :]
        case.assertEqual(
            tuple(event.event_type for event in added), _KINDS[:1] + (_KINDS[1],) * 2 + _KINDS[2:3]
        )
        case.assertEqual(tuple(event.actor_id for event in added), (value.actor_id,) * 4)
        case.assertEqual(
            tuple(event.sequence for event in added),
            tuple(range(added[0].sequence, added[0].sequence + 4)),
        )
        case.assertEqual(
            added[-1].payload,
            {
                "operation_id": operation_id,
                "conversation_id": value.conversation_id,
                "turn_id": value.turn_id,
                "routing_attempt_id": value.routing_attempt_id,
                "parent_operation_id": value.turn_id or value.routing_attempt_id,
                "model_target": asdict(value.model_target),
                "compaction_provider_id": value.compaction_provider_id,
                "profile_revision": value.profile_revision,
                "process_generation": value.process_generation,
                "compaction_revision": value.compaction_revision,
            },
        )
        with case.provider.session(readonly=True) as session, session.read_snapshot():
            _journal(case, operation_id)._require_owned(session)
        case.assertIsNone(_journal(case, operation_id).read_status())
        before = events


def ownership_and_history(case):
    before = _events(case)
    for changes in (
        dict(principal=PrincipalScope(str(uuid4()), str(uuid4()))),
        dict(conversation_id=case.message),
        dict(conversation_id=str(uuid4())),
    ):
        with case.assertRaises(ResourceAuthorityError):
            case.provider.begin_context_operation(command(case, **changes))
        case.assertEqual(_events(case), before)
    with case.provider.session(readonly=True) as session, session.read_snapshot():
        history = session.history.current()
    foreign = replace(history, anchor_id=str(uuid4()), anchor_digest="b" * 64)
    with case.assertRaises(CoreStorageUnavailable):
        case.provider.begin_context_operation(command(case), expected_history=foreign)
    case.assertEqual(_events(case), before)
    operation_id = case.provider.begin_context_operation(command(case), expected_history=history)
    with case.provider.session(readonly=True) as session, session.read_snapshot():
        _journal(case, operation_id)._require_owned(session)


def failures_abort_complete_graph(case):
    before = _events(case)
    project, insert, links = begin.project_operation, graph._insert, graph.write_links
    for failure in ("branes", "before_links", "after_links", "resource_ownerships", "finished"):

        def broken_insert(phase, dialect, table, columns, values, *, _failure=failure):
            insert(phase, dialect, table, columns, values)
            if table == _failure:
                raise RuntimeError("synthetic projection failure")

        def broken_project(*args, _failure=failure, **kwargs):
            project(*args, **kwargs)
            if _failure == "finished":
                raise RuntimeError("synthetic final projection failure")

        def broken_links(*args, _failure=failure, **kwargs):
            if _failure == "before_links":
                raise RuntimeError("synthetic relation failure")
            links(*args, **kwargs)
            if _failure == "after_links":
                raise RuntimeError("synthetic relation write failure")

        with (
            patch.object(graph, "_insert", broken_insert),
            patch.object(graph, "write_links", broken_links),
            patch.object(begin, "project_operation", broken_project),
            case.assertRaises(RuntimeError),
        ):
            case.provider.begin_context_operation(command(case))
        case.assertEqual(_events(case), before)


def acquisition_mutation_is_rejected(case):
    before = _events(case)
    original = type(case.provider).phase_session
    acquired = []

    @contextmanager
    def open_owner(provider, **options):
        with original(provider, **options) as owner:
            acquired.append(owner._session)
            get = type(owner._session.ownership).get_owned

            def mutating(store, *args, **kwargs):
                value = get(store, *args, **kwargs)
                owner._session.events.append(
                    event_type=_KINDS[-1], source="test.context", actor_id=None, payload={}
                )
                return value

            with patch.object(type(owner._session.ownership), "get_owned", mutating):
                yield owner

    with (
        patch.object(type(case.provider), "phase_session", open_owner),
        case.assertRaises(TransactionScopeError),
    ):
        case.provider.begin_context_operation(command(case))
    case.assertEqual(len(acquired), 1)
    case.assertEqual(_events(case), before)


def cleanup_retains_committed_outcome(case):
    from tests.support.models.context_publication import lose_commit_acknowledgement

    original = type(case.provider).phase_session
    for mode in ("exception", "native_cleanup", "unconfirmed", "missing"):
        before = _events(case)

        @contextmanager
        def failed(provider, *, _mode=mode, **options):
            with original(provider, **options) as owner:
                yield owner
            if _mode == "exception":
                raise RuntimeError("synthetic cleanup failure")
            if _mode == "native_cleanup":
                raise TransactionOutcomeUnknownError("Native phase cleanup unconfirmed.")
            owner._session._fact_cleanup_receipt = (
                None if _mode == "missing" else SimpleNamespace(confirmed=False)
            )

        with (
            patch.object(type(case.provider), "phase_session", failed),
            case.assertRaises(TransactionCommittedCleanupError),
        ):
            case.provider.begin_context_operation(command(case))
        events = _events(case)[len(before) :]
        case.assertEqual(len(events), 4)
        with case.provider.session(readonly=True) as session, session.read_snapshot():
            _journal(case, events[-1].payload["operation_id"])._require_owned(session)

    before = _events(case)
    with (
        lose_commit_acknowledgement(case.provider) as commits,
        case.assertRaises(TransactionCommitOutcomeUnknownError),
    ):
        case.provider.begin_context_operation(command(case))
    case.assertEqual(commits, ["COMMIT"])
    case.assertEqual(len(_events(case)) - len(before), 4)


def caller_values_precede_native_entry(case):
    value = command(case)
    object.__setattr__(value, "profile_revision", SimpleNamespace(value=1))

    def denied(session, *, scope):
        session.require_participants(scope)
        raise RuntimeError("authority rejected")

    with (
        patch.object(
            type(case.provider), "phase_session", side_effect=AssertionError("native entry")
        ),
        case.assertRaises(ContextBudgetError),
    ):
        case.provider.begin_context_operation(value)
    for changes in (dict(turn_id=None), dict(routing_attempt_id="route-1")):
        with case.assertRaises(ContextBudgetError):
            command(case, **changes)
    before = _events(case)
    with case.assertRaisesRegex(RuntimeError, "authority rejected"):
        ContextJournal.begin(
            storage_provider=case.provider,
            principal=case.principal,
            conversation_id=case.conversation,
            actor_id=None,
            model_target=case.target,
            compaction_provider_id="compaction.provider",
            profile_revision="p1",
            turn_id="turn-1",
            process_generation="process-1",
            require_authority=denied,
        )
    case.assertEqual(_events(case), before)


def bounded_event_groups_rollback(case):
    """Exercise the real ordered writer and scalar tail on the selected backend."""
    import sys

    from branespace.data_layer.common.agent_custody.context_journal.event_sets import (
        append_context_events,
    )
    from branespace.data_layer.common.agent_custody.graph_sets import events as ordered_events
    from branespace.kernel.domain.substrate.branes import BRANE_EVENT_SOURCE

    class RollBack(Exception):
        pass

    original = _events(case)

    def write(phase, command, *, dialect):
        for size, wanted in ((1, ()), (4, (4,)), (101, (100,))):
            payloads = tuple(
                {"brane_id": str(uuid4()), "brane_type": "core.context.operation"}
                for _ in range(size)
            )
            group_sizes = []

            def observe(frame, signal, _value, *, sizes=group_sizes):
                if signal == "call" and frame.f_code is ordered_events._append_ordered.__code__:
                    sizes.append(len(frame.f_locals["events"]))

            previous = sys.getprofile()
            try:
                sys.setprofile(observe)
                received = append_context_events(
                    phase,
                    dialect,
                    command.actor_id,
                    (
                        (BRANE_CREATED_EVENT_TYPE, BRANE_EVENT_SOURCE, payload)
                        for payload in payloads
                    ),
                )
            finally:
                sys.setprofile(previous)
            case.assertEqual(tuple(group_sizes), wanted)
            case.assertEqual(tuple(event.payload for event in received), payloads)
            sequences = [event.sequence for event in received]
            case.assertEqual(sequences, sorted(set(sequences)))
        raise RollBack

    with patch.object(begin, "_write", write), case.assertRaises(RollBack):
        case.provider.begin_context_operation(command(case))
    case.assertEqual(_events(case), original)
