"""Native query custody participates in exact backup and conservative restore review."""

import tempfile
from dataclasses import replace
from pathlib import Path

from branespace.data_layer.postgresql.database.native_tools import export_core, prepare_replacement
from branespace.data_layer.postgresql.runtime.retained import capture_retained_tail
from branespace.kernel.domain.relevance.query_operations import (
    RelevanceQueryOperationState as State,
)
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable
from tests.integration.relevance.custody.test_selected_queries import SelectedQueryContract
from tests.integration.substrate.restore.native.fixture import PostgreSQLRestoreFixture
from tests.integration.substrate.restore.native.native_tools_fixture import DockerPostgreSQLTools


class NativeQueryRestoreTests(PostgreSQLRestoreFixture):
    fields = SelectedQueryContract.fields
    create = SelectedQueryContract.create
    bind = SelectedQueryContract.bind
    dispatch = SelectedQueryContract.dispatch

    def setUp(self):
        super().setUp()
        self.history = self.enroll()
        self.storage = self.provider(self.history)
        self.namespace = self.bound_namespace(self.history)
        self.directory = Path(self.enterContext(tempfile.TemporaryDirectory()))

    def settle(self, session, record, state):
        with session.transaction():
            return session.relevance_queries.terminalize(
                operation_id=record.operation_id,
                expected_state=State.IN_FLIGHT,
                terminal_state=state,
                failure_code=None if state is State.SUCCEEDED else "relevance.uncertain",
                now="settled",
            )

    def arrange_prefix(self):
        with self.storage.session() as session:
            completed = self.settle(
                session, self.dispatch(session, self.create(session)), State.SUCCEEDED
            )
            unknown = self.settle(
                session,
                self.dispatch(session, self.create(session, route="b")),
                State.OUTCOME_UNKNOWN,
            )
            inflight = self.dispatch(session, self.create(session, route="c"))
            prepared = self.create(session, route="d")
            self.backup = session.events.list_events()[-1]
        return completed, unknown, inflight, prepared

    def capture(self, snapshot):
        return capture_retained_tail(
            snapshot,
            backup_history_id=self.history.history_id,
            backup_event_id=self.backup.id,
            backup_event_sequence=self.backup.sequence,
        )

    def test_review_includes_old_unresolved_and_every_newer_query_without_results(self):
        completed, unknown, inflight, prepared = self.arrange_prefix()
        with self.storage.session() as session:
            newer = self.settle(
                session, self.dispatch(session, self.create(session, route="e")), State.SUCCEEDED
            )
        departed = self.namespace.drain()
        with (
            self.namespace.capture(expected_history=self.history, departed=departed) as lease,
            lease.snapshot() as snapshot,
        ):
            retention = self.capture(snapshot)
        queries = {
            item.record_id: item for item in retention.review if item.kind == "relevance_query"
        }
        self.assertNotIn(completed.operation_id, queries)
        self.assertEqual(
            {key: item.state for key, item in queries.items()},
            {
                record.operation_id: record.state.value
                for record in (unknown, inflight, prepared, newer)
            },
        )
        self.assertTrue(
            all(item.history_id == self.history.history_id for item in queries.values())
        )
        self.assertEqual(
            dict(queries[unknown.operation_id].related),
            {
                "operation_id": unknown.operation_id,
                "session_id": unknown.focus_session_id,
            },
        )
        with self.assertRaises(CoreStorageUnavailable):
            replace(queries[inflight.operation_id], kind="job")
        for private in (
            b"authority_scope_digest",
            b"focus_digest",
            b"fixture.source",
            b"result",
            b"rank",
        ):
            self.assertNotIn(private, retention.to_bytes())

    def test_damaged_query_projection_cannot_produce_a_trusted_restore_review(self):
        self.arrange_prefix()
        with self.storage.session() as session, session.transaction():
            session._connection.execute(
                "DELETE FROM relevance_query_operations WHERE state='in_flight'"
            )
        departed = self.namespace.drain()
        with (
            self.namespace.capture(expected_history=self.history, departed=departed) as lease,
            lease.snapshot() as snapshot,
            self.assertRaises(CoreStorageUnavailable),
        ):
            self.capture(snapshot)

    def test_actual_archive_restore_keeps_unknown_custody_and_rejects_departed_provider(self):
        records = self.arrange_prefix()
        retained_session = self.enterContext(self.storage.session())
        departed = self.namespace.drain()
        tools = DockerPostgreSQLTools(self.operator)
        backup_path = self.directory / "backup.dump"
        with (
            self.namespace.capture(expected_history=self.history, departed=departed) as lease,
            lease.snapshot() as snapshot,
        ):
            artifact = export_core(snapshot, tools, self.operator, backup_path)
        with self.provider(self.history, operator=True).session() as session:
            newer = self.settle(
                session, self.dispatch(session, self.create(session, route="e")), State.SUCCEEDED
            )
        with (
            self.namespace.capture(expected_history=self.history, departed=departed) as lease,
            lease.snapshot() as snapshot,
        ):
            retention = self.capture(snapshot)
            safety = export_core(snapshot, tools, self.operator, self.directory / "safety.dump")
        self.assertNotEqual(safety.archive_digest, artifact.archive_digest)
        self.assertIn(newer.operation_id, {item.record_id for item in retention.review})
        transition = replace(
            self.transition(self.history, departed),
            backup_event_id=self.backup.id,
            backup_event_sequence=self.backup.sequence,
            backup_digest=artifact.archive_digest,
            fingerprint_digest=artifact.fingerprint.digest,
            tail_digest=retention.tail_digest,
            review_digest=retention.review_digest,
            exclusions_digest=retention.exclusions_digest,
        )
        with self.namespace.restoration(expected_history=self.history, departed=departed) as lease:
            with prepare_replacement(
                lease,
                tools,
                self.operator,
                backup_path,
                artifact.archive_digest,
                artifact.fingerprint,
            ) as prepared:
                self.assertEqual(prepared.replace(), artifact.fingerprint)
            with lease.transaction() as (_, scope):
                current = lease.publish_history(transition, scope=scope)
        self.namespace.finish_restoration(transition, current)
        self.assertNotEqual(current.history_id, self.history.history_id)
        with self.provider(current).session(readonly=True) as session, session.read_snapshot():
            for record in records:
                self.assertEqual(session.relevance_queries.get(record.operation_id), record)
            self.assertIsNone(session.relevance_queries.get(newer.operation_id))
            query_facts = [
                e for e in session.events.list_events() if e.source == "kernel.relevance.query"
            ]
            self.assertEqual(query_facts[-1].id, self.backup.id)
        with self.assertRaises(CoreStorageUnavailable), self.storage.session():
            self.fail("departed query owner reopened after restore")
        with self.assertRaises(CoreStorageUnavailable), retained_session.transaction():
            self.fail("already-open departed query owner acquired a writer")
        with self.assertRaises(CoreStorageUnavailable), retained_session.read_snapshot():
            self.fail("already-open departed query owner acquired a snapshot")
