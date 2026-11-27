"""Focused real selected-store proof for the three closed query audit commands."""

import re
from contextlib import contextmanager
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

from branespace.data_layer.common.relevance.query import authority as query_authority
from branespace.data_layer.common.relevance.query import commands
from branespace.data_layer.common.relevance.query.command_facts import QueryCommandComponents
from branespace.data_layer.common.transactions import fact_readers
from branespace.data_layer.common.transactions.query_parts import statement
from branespace.kernel.domain.relevance.query_operations import (
    RelevanceQueryOperationRecord,
    RelevanceQueryOperationState,
)
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable
from branespace.kernel.ports.relevance.query_commands import (
    QueryAuthorityBinding,
    QueryNonceConsumption,
    QueryOperationCreation,
)
from branespace.kernel.ports.relevance.relevance_queries import RelevanceQueryOperationConflict
from branespace.kernel.ports.substrate.transactions import (
    TransactionOutcomeUnknownError,
    TransactionScopeError,
)
from tests.integration.relevance.custody.test_selected_queries import SelectedQueryContract
from tests.integration.relevance.custody.test_selected_sources import SelectedSourcesContract


def assert_restored_query_commands(case):
    """Publish a real history transition; physical backup replacement is separate."""
    if hasattr(case, "enroll"):
        history = case.enroll()
        namespace = case.bound_namespace(history)
        departed = namespace.drain()
        transition = case.transition(history, departed)
        with (
            namespace.restoration(expected_history=history, departed=departed) as lease,
            lease.transaction() as (_, scope),
        ):
            current = lease.publish_history(transition, scope=scope)
        namespace.finish_restoration(transition, current)
        case.storage = case.provider(current)
    else:
        from branespace.kernel.domain.agents.sessions.deletion import permanent_exclusions_digest
        from tests.integration.substrate.restore.native.test_history import (
            SQLiteStorageHistoryTests,
        )

        fixture = SQLiteStorageHistoryTests()
        case.addCleanup(fixture.doCleanups)
        fixture.setUp()
        history = fixture.enroll()
        current = fixture.publish(
            replace(
                fixture.transition(history),
                exclusions_digest=permanent_exclusions_digest(()),
            )
        )
        case.storage = fixture.provider(current)
    case.assertIsNotNone(current.transition_event_id)
    case.arrange()
    values = SelectedQueryContract.fields(case, focus_session_id=case.focus)
    now = values.pop("now")
    record = RelevanceQueryOperationRecord(
        **values,
        authority_scope_digest=None,
        state=RelevanceQueryOperationState.PREPARED,
        failure_code=None,
        created_at=now,
        updated_at=now,
        nonce_consumed_at=None,
        terminal_at=None,
    )
    command = QueryOperationCreation(current, case.principal, record, now)
    dialect = type(case.storage).__module__.split(".")[2]
    ownership = QueryCommandComponents(dialect).ownership
    original = ownership.excluded_conversation_ids
    with (
        patch.object(
            ownership,
            "excluded_conversation_ids",
            side_effect=CoreStorageUnavailable("synthetic corrupt exclusion inventory"),
        ),
        case.assertRaises(CoreStorageUnavailable),
    ):
        case.storage.execute_relevance_query_command(command)
    case.assertIsNone(case.current(record))
    with patch.object(ownership, "excluded_conversation_ids", wraps=original) as exclusions:
        created = case.storage.execute_relevance_query_command(command)
        bound = case.storage.execute_relevance_query_command(
            QueryAuthorityBinding(current, case.principal, created, "sha256:" + "d" * 64, "bound")
        )
        dispatched = case.storage.execute_relevance_query_command(
            QueryNonceConsumption(
                current, case.principal, bound, bound.authority_scope_digest, "consumed"
            )
        )
    case.assertEqual(exclusions.call_count, 3)
    case.assertIs(dispatched.state, RelevanceQueryOperationState.IN_FLIGHT)
    case.assertEqual(case.current(dispatched), dispatched)


def assert_fixed_query_commands(case):
    case.arrange()
    with case.storage.session(readonly=True) as session, session.read_snapshot():
        history = session.history.current()
    values = SelectedQueryContract.fields(case, focus_session_id=case.focus)
    now = values.pop("now")
    record = RelevanceQueryOperationRecord(
        **values,
        authority_scope_digest=None,
        state=RelevanceQueryOperationState.PREPARED,
        failure_code=None,
        created_at=now,
        updated_at=now,
        nonce_consumed_at=None,
        terminal_at=None,
    )
    command = QueryOperationCreation(history, case.principal, record, now)
    # Oracle rejects unused binds even when other native drivers ignore them.
    # Receipt and long-prefix fallback retain only their own statement parts.
    dialect = type(case.storage).__module__.split(".")[2]
    compiler = QueryCommandComponents(dialect)
    for receipt in (False, True):
        parts = compiler.parts(command, receipt=receipt)
        bounded = tuple(
            part
            for part in parts
            if not any(cte.startswith("query_events AS (") for cte in part[0])
        )
        for selected in (parts, bounded):
            sql, parameters = statement(selected, dialect=dialect, maximum_rows=64)
            pattern = (
                r"(?<!:):([a-z_][a-z_0-9]*)"
                if dialect in ("sqlite", "oracle")
                else r"%\(([a-z_][a-z_0-9]*)\)s"
            )
            case.assertEqual(set(re.findall(pattern, sql)), set(parameters))
    callbacks = []

    class SuppliedString(str):
        def strip(self, *args):
            callbacks.append(True)
            return super().strip(*args)

    malformed = replace(command)
    object.__setattr__(malformed, "now", SuppliedString(now))
    with (
        patch.object(
            type(case.storage), "phase_session", side_effect=AssertionError("native entry")
        ),
        case.assertRaises(ValueError),
    ):
        case.storage.execute_relevance_query_command(malformed)
    case.assertFalse(callbacks)

    read = QueryCommandComponents.read

    def unowned(reader, session, value, **options):
        facts = read(reader, session, value, **options)
        if not options.get("receipt", False):
            session.events.append(
                event_type="synthetic.query.unowned",
                source="synthetic.test",
                actor_id="synthetic.operator",
                payload={"schema_version": 1},
            )
        return facts

    with (
        patch.object(QueryCommandComponents, "read", unowned),
        case.assertRaises(TransactionScopeError),
    ):
        case.storage.execute_relevance_query_command(command)
    case.assertIsNone(case.current(record))

    apply = commands._apply

    def failed_fragment(*args):
        apply(*args)
        raise RuntimeError("synthetic failed complete fragment")

    with (
        patch.object(commands, "_apply", failed_fragment),
        case.assertRaisesRegex(RuntimeError, "complete fragment"),
    ):
        case.storage.execute_relevance_query_command(command)
    case.assertIsNone(case.current(record))

    with case.storage.session(readonly=True) as session:
        event_store = type(session.events)
    append = event_store.append

    def stale_event(store, **values):
        return replace(append(store, **values), sequence=1)

    with (
        patch.object(event_store, "append", stale_event),
        case.assertRaises(RelevanceQueryOperationConflict),
    ):
        case.storage.execute_relevance_query_command(command)
    case.assertIsNone(case.current(record))

    native = type(case.storage)
    original_phase = native.phase_session
    phases = []

    @contextmanager
    def observe_phase(provider, **options):
        phases.append(options.get("readonly", False))
        with original_phase(provider, **options) as owner:
            yield owner

    with patch.object(native, "phase_session", observe_phase):
        created = case.storage.execute_relevance_query_command(command)
        case.assertEqual(created, record)
        bound = case.storage.execute_relevance_query_command(
            QueryAuthorityBinding(history, case.principal, created, "sha256:" + "d" * 64, "bound")
        )
    case.assertEqual(phases, [False, False], "Each audit writer owns its receipt validation")
    case.assertEqual(
        bound, replace(created, authority_scope_digest="sha256:" + "d" * 64, updated_at="bound")
    )
    consume = QueryNonceConsumption(
        history, case.principal, bound, bound.authority_scope_digest, "consumed"
    )
    dispatched = case.storage.execute_relevance_query_command(consume)
    case.assertIs(dispatched.state, RelevanceQueryOperationState.IN_FLIGHT)
    with case.assertRaises(RelevanceQueryOperationConflict):
        case.storage.execute_relevance_query_command(consume)
    with case.storage.session(readonly=True) as session, session.read_snapshot():
        case.assertEqual(session.relevance_queries.get(record.operation_id), dispatched)
        events = tuple(
            event
            for event in session.events.list_events()
            if event.source == "kernel.relevance.query"
            and event.payload.get("operation_id") == record.operation_id
        )
        case.assertEqual(
            tuple(event.payload["record"]["state"] for event in events),
            ("prepared", "prepared", "in_flight"),
        )

    def fresh(route):
        value = replace(
            record,
            operation_id=str(uuid4()),
            operation_nonce=str(uuid4()),
            route_key_digest="sha256:" + route * 64,
        )
        return replace(command, record=value)

    committed = fresh("e")

    @contextmanager
    def false_cleanup(provider, **options):
        with original_phase(provider, **options) as owner:
            yield owner
        owner._session._fact_cleanup_receipt = SimpleNamespace(confirmed=False)

    with (
        patch.object(native, "phase_session", false_cleanup),
        case.assertRaises(TransactionOutcomeUnknownError),
    ):
        case.storage.execute_relevance_query_command(committed)
    case.assertEqual(case.current(committed.record), committed.record)

    missing = fresh("f")
    acknowledgements = []

    def missing_receipt(reader, session, value, **options):
        observation, facts = read(reader, session, value, **options)
        if options.get("receipt", False):
            acknowledgements.append(True)
            facts = replace(facts, events=())
        return observation, facts

    with (
        patch.object(QueryCommandComponents, "read", missing_receipt),
        case.assertRaises(RelevanceQueryOperationConflict),
    ):
        case.storage.execute_relevance_query_command(missing)
    case.assertEqual(acknowledgements, [True])
    case.assertIsNone(case.current(missing.record))

    read_cleanup = fresh("0")

    @contextmanager
    def absent_cleanup(provider, **options):
        with original_phase(provider, **options) as owner:
            yield owner
        owner._session._fact_cleanup_receipt = None

    with (
        patch.object(native, "phase_session", absent_cleanup),
        case.assertRaises(TransactionOutcomeUnknownError),
    ):
        case.storage.execute_relevance_query_command(read_cleanup)
    case.assertEqual(case.current(read_cleanup.record), read_cleanup.record)

    mutated = fresh("2")

    def mutated_receipt(reader, session, value, **options):
        result = read(reader, session, value, **options)
        if options.get("receipt", False):
            session.events.append(
                event_type="synthetic.query.unowned",
                source="synthetic.test",
                actor_id="synthetic.operator",
                payload={"schema_version": 1},
            )
        return result

    with (
        patch.object(QueryCommandComponents, "read", mutated_receipt),
        case.assertRaises(TransactionScopeError),
    ):
        case.storage.execute_relevance_query_command(mutated)
    case.assertIsNone(case.current(mutated.record))

    archived = fresh("1")
    changed = []

    @contextmanager
    def archive_before_receipt(provider, **options):
        with original_phase(provider, **options) as owner:
            yield owner
        if not options.get("readonly", False):
            SelectedSourcesContract.mutate(case, case.focus, "archive")
            changed.append(True)

    with patch.object(native, "phase_session", archive_before_receipt):
        case.assertEqual(case.storage.execute_relevance_query_command(archived), archived.record)
    case.assertEqual(changed, [True])


def assert_streamed_query_prefix(case):
    case.arrange()
    values = SelectedQueryContract.fields(case, focus_session_id=case.focus)
    with case.storage.session() as session, session.transaction():
        record = session.relevance_queries.create(**values)
        for index in range(65):
            record = session.relevance_queries.bind_authority_scope(
                operation_id=record.operation_id,
                operation_nonce=record.operation_nonce,
                authority_scope_digest="sha256:" + "d" * 64,
                now=f"bound-{index}",
            )
    with case.storage.session(readonly=True) as session, session.read_snapshot():
        history = session.history.current()
        journal_type = type(session.relevance_queries._journal)
    command = QueryNonceConsumption(
        history, case.principal, record, record.authority_scope_digest, "consumed"
    )
    journal_read = journal_type.read
    streamed = []

    def stream(journal, identity):
        streamed.append(identity)
        return journal_read(journal, identity)

    # The same overflow mechanism uses a smaller test bound; the complete
    # identity/ownership acquisition fits, while this valid event chain does not.
    with (
        patch.object(query_authority, "MAX_FACT_ROWS", 64),
        patch.object(fact_readers, "MAX_FACT_ROWS", 64),
    ):
        with (
            patch.object(
                fact_readers.FactComponents,
                "read",
                side_effect=ValueError("synthetic corrupt fact"),
            ),
            patch.object(journal_type, "read", stream),
            case.assertRaisesRegex(ValueError, "corrupt fact"),
        ):
            case.storage.execute_relevance_query_command(command)
        case.assertEqual(streamed, [])

        def unowned(journal, identity):
            result = stream(journal, identity)
            journal._events.append(
                event_type="synthetic.query.unowned",
                source="synthetic.test",
                actor_id="synthetic.operator",
                payload={"schema_version": 1},
            )
            return result

        with patch.object(journal_type, "read", unowned), case.assertRaises(TransactionScopeError):
            case.storage.execute_relevance_query_command(command)
        case.assertEqual(case.current(record), record)

        def corrupt_projection(timestamp):
            # Deliberately use the native projection reducer without its journal
            # in fixture custody; the fixed stream must detect the disagreement.
            with case.storage.session() as session, session.transaction():
                store = session.relevance_queries
                type(store).bind_authority_scope.__wrapped__(
                    store,
                    operation_id=record.operation_id,
                    operation_nonce=record.operation_nonce,
                    authority_scope_digest=record.authority_scope_digest,
                    now=timestamp,
                )

        corrupt_projection("2000-01-01T00:00:00.000Z")
        with case.assertRaises(ValueError):
            case.storage.execute_relevance_query_command(command)
        corrupt_projection(record.updated_at)
        case.assertEqual(case.current(record), record)
        streamed.clear()
        with patch.object(journal_type, "read", stream):
            result = case.storage.execute_relevance_query_command(command)
        case.assertIs(result.state, RelevanceQueryOperationState.IN_FLIGHT)
        case.assertEqual(streamed, [record.operation_id, record.operation_id])
    case.assertEqual(case.current(record), result)
