"""Query custody through the same selected SQLite and PostgreSQL session contract."""

import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import replace
from pathlib import Path
from threading import Barrier
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

from branespace.app.runtime.storage.selection import initialize_selected_core, select_core_storage
from branespace.app.server.features.operational_status import AppOperationalEndpoint
from branespace.app.services.governance.identity.local import initialize_local_identity_in_session
from branespace.app.services.operational_failures.commands import service_for_session
from branespace.app.services.operational_failures.query import (
    capture_query_failure,
    publish_query_settlement,
)
from branespace.kernel.domain.extensions.relevance_declarations import RelevanceRouteKind
from branespace.kernel.domain.relevance.query_history import (
    QUERY_OPERATION_EVENT,
    QUERY_OPERATION_SOURCE,
    query_fact_payload,
)
from branespace.kernel.domain.relevance.query_operations import (
    RelevanceQueryOperationKind as Kind,
)
from branespace.kernel.domain.relevance.query_operations import (
    RelevanceQueryOperationState as State,
)
from branespace.kernel.domain.relevance.query_operations import (
    RelevanceQueryOperationValidationError,
)
from branespace.kernel.ports.relevance.relevance_queries import (
    RelevanceQueryOperationConflict,
    RelevanceQueryRouteBusy,
)
from branespace.kernel.ports.substrate.transactions import TransactionScopeError
from tests.integration.substrate.operational.test_http_operational import (
    AUTHORIZATION,
    STATUS,
    _client,
)
from tests.integration.substrate.restore.native.fixture import PostgreSQLRestoreFixture


class SelectedQueryContract:
    def independent_session(self):
        return replace(self.storage, connection_owner=None).session()

    @staticmethod
    def fixture_execute(session, statement):
        session._connection.execute(statement)

    @contextmanager
    def fixture_savepoint(self, session):
        self.fixture_execute(session, "SAVEPOINT observation")
        try:
            yield
        except BaseException:
            self.fixture_execute(session, "ROLLBACK TO SAVEPOINT observation")
            raise
        finally:
            self.fixture_execute(session, "RELEASE SAVEPOINT observation")

    def fields(self, *, route="a", **overrides):
        return (
            dict(
                operation_id=str(uuid4()),
                operation_nonce=str(uuid4()),
                operation_kind=Kind.QUERY,
                runtime_generation=str(uuid4()),
                route_key_digest="sha256:" + route * 64,
                operation_route_digest="sha256:" + "b" * 64,
                source_plugin_id="fixture.source",
                authority_id="fixture.source/local",
                caller_plugin_id="fixture.caller",
                purpose_id="fixture.purpose",
                focus_digest="sha256:" + "c" * 64,
                now="2026-10-07T12:00:00.000Z",
                focus_session_id=str(uuid4()),
                provider_plugin_id="fixture.provider",
            )
            | overrides
        )

    def create(self, session, **kwargs):
        with session.transaction():
            return session.relevance_queries.create(**self.fields(**kwargs))

    def bind(self, session, operation):
        with session.transaction():
            return session.relevance_queries.bind_authority_scope(
                operation_id=operation.operation_id,
                operation_nonce=operation.operation_nonce,
                authority_scope_digest="sha256:" + "d" * 64,
                now="bound",
            )

    def dispatch(self, session, operation):
        bound = self.bind(session, operation)
        with session.transaction():
            return session.relevance_queries.consume_nonce(
                operation_id=bound.operation_id,
                operation_nonce=bound.operation_nonce,
                operation_kind=bound.operation_kind,
                authority_scope_digest=bound.authority_scope_digest,
                now="dispatched",
            )

    def test_selected_lifecycle_graph_and_canonical_history_survive_reopen(self):
        with self.storage.session() as session:
            operation = self.dispatch(session, self.create(session))
            with session.transaction():
                settled = session.relevance_queries.terminalize(
                    operation_id=operation.operation_id,
                    expected_state=State.IN_FLIGHT,
                    terminal_state=State.SUCCEEDED,
                    failure_code=None,
                    now="settled",
                )
        with self.storage.session(readonly=True) as session, session.read_snapshot():
            self.assertEqual(session.relevance_queries.get(settled.operation_id), settled)
            facts = tuple(
                e for e in session.events.list_events() if e.source == "kernel.relevance.query"
            )
            self.assertEqual(
                [e.payload["record"]["state"] for e in facts],
                ["prepared", "prepared", "in_flight", "succeeded"],
            )
            self.assertEqual(
                session.branes.get_brane(operation.operation_id).source_event_id, facts[0].id
            )

    def test_nonce_kind_scope_and_terminal_fences_preserve_unknown(self):
        with self.storage.session() as session:
            record = self.bind(session, self.create(session))
            consume = dict(
                operation_id=record.operation_id,
                operation_nonce=record.operation_nonce,
                operation_kind=Kind.QUERY,
                authority_scope_digest=record.authority_scope_digest,
                now="dispatch",
            )
            for changes in (
                {"operation_nonce": str(uuid4())},
                {"operation_kind": Kind.READINESS},
                {"authority_scope_digest": "sha256:" + "e" * 64},
            ):
                with self.subTest(changes=changes), session.transaction():
                    with self.assertRaises(RelevanceQueryOperationConflict):
                        session.relevance_queries.consume_nonce(**(consume | changes))
                    self.assertEqual(session.relevance_queries.get(record.operation_id), record)
            with session.transaction():
                session.relevance_queries.consume_nonce(**consume)
                with self.assertRaises(RelevanceQueryOperationConflict):
                    session.relevance_queries.consume_nonce(**consume)
                terminal = dict(
                    operation_id=record.operation_id,
                    expected_state=State.IN_FLIGHT,
                    terminal_state=State.OUTCOME_UNKNOWN,
                    failure_code="relevance.runtime_restarted",
                    now="unknown",
                )
                unknown = session.relevance_queries.terminalize(**terminal)
                self.assertEqual(
                    session.relevance_queries.terminalize(**(terminal | {"now": "later"})),
                    unknown,
                )
                with self.assertRaises(RelevanceQueryOperationConflict):
                    session.relevance_queries.terminalize(
                        **(terminal | {"terminal_state": State.SUCCEEDED, "failure_code": None})
                    )
            self.assertEqual(session.relevance_queries.get(record.operation_id), unknown)
            facts = [
                e for e in session.events.list_events() if e.source == "kernel.relevance.query"
            ]
            self.assertEqual(len(facts), 4)

    def test_active_route_and_identity_conflicts_leave_writer_usable(self):
        with self.storage.session() as session:
            record = self.create(session)
            for values, error in (
                (self.fields(), RelevanceQueryRouteBusy),
                (
                    self.fields(route="b", operation_id=record.operation_id),
                    RelevanceQueryOperationConflict,
                ),
                (
                    self.fields(route="b", operation_nonce=record.operation_nonce),
                    RelevanceQueryOperationConflict,
                ),
            ):
                with self.subTest(error=error), session.transaction():
                    with self.assertRaises(error):
                        session.relevance_queries.create(**values)
                    self.assertEqual(session.relevance_queries.get(record.operation_id), record)
                    session.events.append(
                        event_type="fixture.after_conflict",
                        source="fixture",
                        actor_id=None,
                        payload={},
                    )
            self.assertEqual(
                sum(e.event_type == "fixture.after_conflict" for e in session.events.list_events()),
                3,
            )

    def test_competing_connections_have_one_route_owner_and_one_canonical_creation(self):
        ready = Barrier(2)

        def compete(_):
            with self.storage.session() as session:
                ready.wait(timeout=5)
                try:
                    return self.create(session)
                except RelevanceQueryRouteBusy:
                    return None

        with ThreadPoolExecutor(max_workers=2) as workers:
            results = tuple(workers.map(compete, range(2)))
        winners = [record for record in results if record is not None]
        self.assertEqual(len(winners), 1)
        with self.storage.session(readonly=True) as session, session.read_snapshot():
            self.assertEqual(session.relevance_queries.get(winners[0].operation_id), winners[0])
            self.assertEqual(
                sum(e.source == "kernel.relevance.query" for e in session.events.list_events()), 1
            )

    def test_selected_session_refuses_foreign_query_participant_on_read_and_write(self):
        with self.storage.session() as session, self.independent_session() as foreign:
            session.relevance_queries = foreign.relevance_queries
            with self.assertRaises(TransactionScopeError), session.transaction():
                self.fail("foreign query participant admitted to writer")
            with self.assertRaises(TransactionScopeError), session.read_snapshot():
                self.fail("foreign query participant admitted to read snapshot")

    def test_partial_journal_append_rolls_back_with_projection_inside_caught_writer(self):
        fields = self.fields()
        with self.storage.session() as session:
            append = session.relevance_queries._journal.append

            def interrupted(*args):
                append(*args)
                raise RuntimeError("injected after journal append")

            with session.transaction():
                with (
                    patch.object(session.relevance_queries._journal, "append", interrupted),
                    self.assertRaisesRegex(RuntimeError, "injected after journal"),
                ):
                    session.relevance_queries.create(**fields)
                self.assertIsNone(session.relevance_queries.get(fields["operation_id"]))
                self.assertIsNone(session.branes.get_brane(fields["operation_id"]))
                session.events.append(
                    event_type="fixture.survived", source="fixture", actor_id=None, payload={}
                )
        with self.storage.session(readonly=True) as session, session.read_snapshot():
            self.assertIsNone(session.relevance_queries.get(fields["operation_id"]))
            self.assertEqual(
                sum(e.event_type == "fixture.survived" for e in session.events.list_events()), 1
            )
            self.assertFalse(
                any(e.source == "kernel.relevance.query" for e in session.events.list_events())
            )

    def test_prior_runtime_recovery_is_canonical_and_never_restarts_dispatch(self):
        with self.storage.session() as session:
            prepared = self.create(session)
            inflight = self.dispatch(session, self.create(session, route="b"))
            current = self.create(session, route="c")
            with session.transaction():
                self.assertEqual(
                    session.relevance_queries.recover_prior_runtime(
                        runtime_generation=current.runtime_generation, now="restart"
                    ),
                    (1, 1),
                )
            self.assertEqual(
                session.relevance_queries.get(prepared.operation_id).state, State.FAILED
            )
            self.assertEqual(
                session.relevance_queries.get(inflight.operation_id).state, State.OUTCOME_UNKNOWN
            )
            self.assertEqual(session.relevance_queries.get(current.operation_id), current)
            with session.transaction():
                self.assertEqual(
                    session.relevance_queries.recover_prior_runtime(
                        runtime_generation=current.runtime_generation, now="again"
                    ),
                    (0, 0),
                )

    def test_missing_projection_cannot_hide_pending_canonical_custody(self):
        with self.storage.session() as session:
            record = self.create(session)
            with session.transaction():
                self.fixture_execute(session, "DELETE FROM relevance_query_operations")
            with self.assertRaises(RelevanceQueryOperationValidationError):
                session.relevance_queries.get(record.operation_id)
            with self.assertRaises(RelevanceQueryOperationValidationError):
                session.relevance_queries.list_prior_runtime_pending(
                    runtime_generation=str(uuid4())
                )

    def test_malformed_pending_canonical_identity_is_not_returned_as_an_empty_record(self):
        with self.storage.session() as session:
            record = self.create(session)
            with session.transaction():
                payload = query_fact_payload(record, None)
                del payload["operation_id"]
                session.events.append(
                    event_type=QUERY_OPERATION_EVENT,
                    source=QUERY_OPERATION_SOURCE,
                    actor_id=record.caller_plugin_id,
                    payload=payload,
                )
            with self.assertRaises(RelevanceQueryOperationValidationError):
                session.relevance_queries.list_prior_runtime_pending(
                    runtime_generation=str(uuid4())
                )

    def test_availability_requires_same_owner_and_settlement_transaction(self):
        with self.storage.session() as session, self.independent_session() as other:
            revision = session.relevance_queries.capture_availability_revision()
            foreign = other.relevance_queries.capture_availability_revision()
            with self.assertRaises((RelevanceQueryOperationConflict, TransactionScopeError)):
                session.relevance_queries.availability_revision_matches(revision)
            with session.transaction():
                self.assertTrue(session.relevance_queries.availability_revision_matches(revision))
                self.assertFalse(session.relevance_queries.availability_revision_matches(foreign))
                self.assertFalse(session.relevance_queries.availability_revision_matches(object()))
                with self.assertRaises(RelevanceQueryOperationConflict):
                    session.relevance_queries.capture_availability_revision()

    def test_foreign_committed_change_back_invalidates_availability(self):
        with self.storage.session() as writer:
            record = self.create(writer)
            with self.independent_session() as reader:
                revision = reader.relevance_queries.capture_availability_revision()
                with writer.transaction():
                    self.fixture_execute(
                        writer, "UPDATE relevance_query_operations SET updated_at='transient'"
                    )
                with writer.transaction():
                    self.fixture_execute(
                        writer,
                        "UPDATE relevance_query_operations SET updated_at='2026-10-07T12:00:00.000Z'",
                    )
                with reader.transaction():
                    self.assertEqual(reader.relevance_queries.get(record.operation_id), record)
                    self.assertFalse(
                        reader.relevance_queries.availability_revision_matches(revision)
                    )

    def test_current_writer_change_including_rollback_invalidates_availability(self):
        with self.storage.session() as session:
            record = self.create(session)
        for rollback in (False, True):
            with self.subTest(rollback=rollback), self.storage.session() as session:
                revision = session.relevance_queries.capture_availability_revision()
                with session.transaction():
                    try:
                        with self.fixture_savepoint(session):
                            self.fixture_execute(
                                session,
                                "UPDATE relevance_query_operations SET updated_at=updated_at",
                            )
                            if rollback:
                                raise InterruptedError("synthetic savepoint rollback")
                    except InterruptedError:
                        pass
                    self.assertFalse(
                        session.relevance_queries.availability_revision_matches(revision)
                    )
                    self.assertEqual(session.relevance_queries.get(record.operation_id), record)

    def test_readiness_cannot_emit_rejected_response_or_availability_proof(self):
        with self.storage.session() as session:
            record = self.dispatch(session, self.create(session, operation_kind=Kind.READINESS))
            for state, code, proven in (
                (State.RESPONSE_REJECTED, "relevance.invalid_response", False),
                (State.SUCCEEDED, None, True),
            ):
                with self.subTest(state=state), session.transaction():
                    with self.assertRaises(RelevanceQueryOperationConflict):
                        session.relevance_queries.terminalize(
                            operation_id=record.operation_id,
                            expected_state=State.IN_FLIGHT,
                            terminal_state=state,
                            failure_code=code,
                            availability_proven=proven,
                            now="invalid",
                        )
                    self.assertEqual(session.relevance_queries.get(record.operation_id), record)

    def test_authenticated_status_and_exact_availability_recovery_keep_old_query_unknown(self):
        with self.storage.session() as session:
            with session.transaction() as scope:
                initialize_local_identity_in_session(session, scope=scope)
            unknown = self.dispatch(session, self.create(session))
            with session.transaction() as scope:
                unknown = session.relevance_queries.terminalize(
                    operation_id=unknown.operation_id,
                    expected_state=State.IN_FLIGHT,
                    terminal_state=State.OUTCOME_UNKNOWN,
                    failure_code="relevance.runtime_restarted",
                    now="uncertain",
                )
                service, _, _ = service_for_session(session)
                publish_query_settlement(service, unknown, unknown.provider_plugin_id, scope=scope)
        endpoint = AppOperationalEndpoint(app_home=self.home, storage_provider=self.storage)
        with _client(endpoint) as client:
            self.assertEqual(client.get(STATUS).status_code, 401)
            before = client.get(STATUS, headers=AUTHORIZATION)
            self.assertEqual(before.status_code, 200, before.text)
            failure = before.json()["failures"][0]
            self.assertEqual(failure["status"], "outcome_unknown")
            self.assertEqual(failure["actions"], [])

            with self.storage.session() as session:
                prepared = self.bind(
                    session,
                    self.create(
                        session,
                        focus_session_id=unknown.focus_session_id,
                    ),
                )
            captured = capture_query_failure(
                prepared,
                storage_provider=self.storage,
                route=SimpleNamespace(
                    provider=SimpleNamespace(
                        route_kind=RelevanceRouteKind.HOST_LOCAL_PROJECTION,
                        connection_type_id=None,
                        provider_plugin_id=prepared.provider_plugin_id,
                    ),
                    operation_route_digest=prepared.operation_route_digest,
                ),
            )
            self.assertIsNotNone(captured)
            self.assertEqual([f.failure_id for f in captured.failures], [failure["id"]])
            with self.storage.session() as session, session.transaction():
                session.relevance_queries.consume_nonce(
                    operation_id=prepared.operation_id,
                    operation_nonce=prepared.operation_nonce,
                    operation_kind=Kind.QUERY,
                    authority_scope_digest=prepared.authority_scope_digest,
                    now="dispatched",
                )
            with self.storage.session() as session:
                revision = session.relevance_queries.capture_availability_revision()
                with session.transaction() as scope:
                    proven = session.relevance_queries.availability_revision_matches(revision)
                    self.assertTrue(proven)
                    succeeded = session.relevance_queries.terminalize(
                        operation_id=prepared.operation_id,
                        expected_state=State.IN_FLIGHT,
                        terminal_state=State.SUCCEEDED,
                        failure_code=None,
                        now="settled",
                        availability_proven=proven,
                    )
                    service, _, _ = service_for_session(session)
                    publish_query_settlement(
                        service,
                        succeeded,
                        succeeded.provider_plugin_id,
                        captured=captured,
                        scope=scope,
                    )
            after = client.get(STATUS, headers=AUTHORIZATION)
            self.assertEqual(after.status_code, 200, after.text)
            self.assertEqual(after.json()["unresolved_count"], 0)
            history = client.get(
                f"/api/v1/operational-failures/{failure['id']}/history",
                headers=AUTHORIZATION,
            )
            self.assertEqual(history.status_code, 200, history.text)
            self.assertEqual(
                [item["kind"] for item in history.json()["items"]], ["observed", "resolved"]
            )
        with self.storage.session(readonly=True) as session, session.read_snapshot():
            self.assertEqual(session.relevance_queries.get(unknown.operation_id), unknown)
            self.assertEqual(session.relevance_queries.get(succeeded.operation_id), succeeded)


class SQLiteSelectedQueryTests(SelectedQueryContract, unittest.TestCase):
    def setUp(self):
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory())) / "home"
        initialize_selected_core(self.home)
        self.storage = self.enterContext(select_core_storage(self.home)).conversation_storage()


class PostgreSQLSelectedQueryTests(SelectedQueryContract, PostgreSQLRestoreFixture):
    def setUp(self):
        super().setUp()
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory())) / "home"
        with self.provider().session(readonly=True) as session, session.read_snapshot():
            history = session.history.current()
        self.storage = self.provider(history)

    def test_in_progress_foreign_transaction_at_capture_cannot_survive_commit(self):
        with self.storage.session() as writer:
            self.create(writer)
            with self.storage.session() as reader:
                with writer.transaction():
                    writer._connection.execute(
                        "UPDATE relevance_query_operations SET updated_at=updated_at"
                    )
                    revision = reader.relevance_queries.capture_availability_revision()
                with reader.transaction():
                    self.assertFalse(
                        reader.relevance_queries.availability_revision_matches(revision)
                    )

    def test_operator_or_disabled_statistics_never_prove_availability(self):
        from psycopg import sql

        with self.provider(operator=True).session() as session:
            revision = session.relevance_queries.capture_availability_revision()
            with session.transaction():
                self.assertFalse(session.relevance_queries.availability_revision_matches(revision))
        for enabled in (True, False):
            with self.subTest(enabled=enabled), self.provider(operator=True).session() as session:
                session._connection.execute("SET track_counts=" + ("on" if enabled else "off"))
                session._connection.execute(
                    sql.SQL("SET ROLE {}").format(sql.Identifier(self.role))
                )
                revision = session.relevance_queries.capture_availability_revision()
                with session.transaction():
                    self.assertEqual(
                        session.relevance_queries.availability_revision_matches(revision), enabled
                    )

    def test_native_contract_never_opens_sqlite(self):
        with patch("sqlite3.connect", side_effect=AssertionError("unselected SQLite")) as opened:
            self.test_selected_lifecycle_graph_and_canonical_history_survive_reopen()
            # Use another test-owned namespace state after the completed query;
            # its route is free and the HTTP owner must stay on this provider.
            self.test_authenticated_status_and_exact_availability_recovery_keep_old_query_unknown()
        opened.assert_not_called()
