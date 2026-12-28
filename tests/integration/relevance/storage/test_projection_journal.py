"""Exact operation custody in disposable selected databases, without model calls."""

import hashlib
import re
import unittest
from dataclasses import asdict, replace
from unittest.mock import patch
from uuid import uuid4

from branespace.data_layer.common.relevance.current.phase import CurrentOperationReader
from branespace.kernel.domain.relevance.host_projection_jobs import (
    RELEVANCE_HOST_PROJECTION_JOB_TYPE,
    RelevanceHostProjectionCoverageState,
    RelevanceHostProjectionJobAuthorization,
    RelevanceHostProjectionOperationKind,
)
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable
from branespace.kernel.ports.relevance.message_vectors import MessageVectorStorageError
from branespace.kernel.ports.relevance.projection_journal import (
    ProjectionJournalError,
    ProjectionOperationRecord,
)
from branespace.kernel.ports.relevance.projection_journal import (
    ProjectionOperationState as State,
)
from branespace.kernel.ports.substrate.transactions import TransactionScopeError
from tests.integration.relevance.maintenance._fixtures import NOW, metadata
from tests.integration.relevance.storage.fixture import (
    MySQLVectorFixture,
    OracleVectorFixture,
    PostgreSQLVectorFixture,
    SQLiteVectorFixture,
    SQLServerVectorFixture,
)
from tests.integration.relevance.storage.test_message_vectors import MessageVectorContract
from tests.support.substrate.mysql import MYSQL_AVAILABLE, MYSQL_REQUIRED
from tests.support.substrate.oracle import ORACLE_AVAILABLE, ORACLE_REQUIRED
from tests.support.substrate.sqlserver import SQLSERVER_AVAILABLE, SQLSERVER_REQUIRED

RESPONSE = b'{\n  "synthetic_receipt": true, "unicode": "\xe2\x9c\x93"\n}\n'
EXECUTE_DIGEST = "sha256:" + "a" * 64
RECOVERY_DIGEST = "sha256:" + "b" * 64


class ProjectionJournalContract:
    def retire_fixture_job(self, job_id):
        # These test Jobs keep their evidence until the disposable schema is
        # removed. Every generic case has a unique source; only the atomic
        # vector case uses the canonical conversation source.
        pass

    def fixture(self, *, with_vectors=False):
        if with_vectors:
            job_id, space, vectors, _ = MessageVectorContract.fixture(self, open_apply=False)
        else:
            space, vectors = None, ()
            selected = metadata(1, source_plugin_id="test.source.a" + uuid4().hex)
            with self.provider.session() as session, session.transaction() as scope:
                job = session.runtime.create_job(
                    job_type=RELEVANCE_HOST_PROJECTION_JOB_TYPE, payload=selected.payload
                )
                session.relevance_projections.create(
                    scope=scope,
                    authorization=RelevanceHostProjectionJobAuthorization.from_metadata(
                        job_id=job.id, metadata=selected
                    ),
                    target_corpus_revision=2,
                    now=NOW,
                )
            job_id = job.id
        with self.provider.session() as session, session.transaction():
            store = session.relevance_projections
            parent = store.get(job_id)
            parent = store.acquire(
                job_id=job_id,
                authorization_digest=parent.authorization_digest,
                expected_lifecycle_state=parent.lifecycle_state,
                expected_acquisition_generation=parent.acquisition_generation,
                now=NOW,
            )
            parent = self.open_operation(store, parent, RelevanceHostProjectionOperationKind.APPLY)
        return (
            ProjectionOperationRecord(
                job_id,
                parent.inflight_operation,
                EXECUTE_DIGEST,
                None,
                State.RESERVED,
                False,
                0,
                None,
            ),
            space,
            vectors,
        )

    def open_operation(self, store, parent, kind):
        return store.begin_operation(
            job_id=parent.job_id,
            authorization_digest=parent.authorization_digest,
            expected_acquisition_generation=parent.acquisition_generation,
            expected_checkpoint_revision=parent.checkpoint.revision,
            expected_target_revision=parent.checkpoint.target_revision,
            operation_id=str(uuid4()),
            operation_kind=kind,
            from_revision=parent.checkpoint.indexed_through_revision + 1
            if kind is RelevanceHostProjectionOperationKind.APPLY
            else parent.checkpoint.target_corpus_revision,
            through_revision=parent.checkpoint.target_corpus_revision,
            batch_digest=EXECUTE_DIGEST
            if kind is RelevanceHostProjectionOperationKind.APPLY
            else None,
            now=NOW,
        )

    def save(self, record, previous=None):
        with self.provider.session() as session, session.transaction() as scope:
            return session.relevance_journal.save(record=record, previous=previous, scope=scope)

    def read(self, record):
        with self.provider.session(readonly=True) as session, session.read_snapshot():
            return session.relevance_journal.get(
                job_id=record.job_id, operation_id=record.operation.operation_id
            )

    def complete(self, record, *, response=RESPONSE):
        return replace(
            record, state=State.COMPLETED, revision=record.revision + 1, response_utf8=response
        )

    def dispatch(self, record):
        result = replace(
            record,
            state=State.EMBEDDING_DISPATCHED,
            embedding_was_dispatched=True,
            revision=record.revision + 1,
        )
        self.save(result, record)
        return result

    def settle(self, record):
        # Test-only owner settlement of a synthetic response; no embedding was
        # invoked. Production must validate the provider receipt before this port.
        with self.provider.session() as session, session.transaction():
            store = session.relevance_projections
            parent = store.get(record.job_id)
            store.advance_checkpoint(
                job_id=parent.job_id,
                authorization_digest=parent.authorization_digest,
                expected_acquisition_generation=parent.acquisition_generation,
                expected_checkpoint_revision=parent.checkpoint.revision,
                expected_target_revision=parent.checkpoint.target_revision,
                operation_id=record.operation.operation_id,
                operation_kind=record.operation.operation_kind,
                batch_digest=record.operation.batch_digest,
                indexed_through_revision=record.operation.through_revision,
                coverage=RelevanceHostProjectionCoverageState.COMPLETE
                if record.operation.through_revision == parent.checkpoint.target_corpus_revision
                else RelevanceHostProjectionCoverageState.LAGGING,
                ranking_descriptor=parent.ranking_descriptor,
                provider_receipt_digest="sha256:"
                + hashlib.sha256(record.response_utf8).hexdigest(),
                now=NOW,
            )

    def _native(self, session, statement, values=()):
        position = 0

        def marker(_):
            nonlocal position
            position += 1
            return {
                "sqlite": "?",
                "postgresql": "%s",
                "oracle": ":" + str(position),
                "mysql": "%(" + str(position) + ")s",
                "sqlserver": "%(" + str(position) + ")s",
            }[self.engine]

        return session.relevance_journal._execute(re.sub(r"\?", marker, statement), values)

    def test_reservation_dispatch_completion_and_exact_reopening(self):
        reserved, _, _ = self.fixture()
        self.assertEqual(self.save(reserved), reserved)
        self.assertEqual(self.save(reserved), reserved)
        self.assertEqual(self.read(reserved), reserved)
        dispatched = self.dispatch(reserved)
        with self.assertRaises(ProjectionJournalError):
            self.save(dispatched, reserved)
        completed = self.complete(dispatched)
        self.assertEqual(self.save(completed, dispatched), completed)
        self.assertEqual(self.save(completed, dispatched), completed)
        self.assertEqual(self.read(completed), completed)
        self.assertFalse((self.home / "data" / "plugins").exists())

    def test_plugin_latest_generation_preserves_exact_partial_selectors(self):
        # Valid plugin identifiers have no short-text bound. The index may use
        # a candidate digest, but the existing port still compares exact IDs.
        plugin = "fixture.inspection.p" + uuid4().hex + "x" * 4096
        authority = "kernel.domain_records/core_local"
        other_authority = "kernel.domain_records/other_local"
        corpus, other_corpus = "Résumé-Å", "résumé-Å"

        def create(generation=1, *, source=plugin, owner=authority, dataset=corpus):
            selected = metadata(
                generation,
                source_plugin_id=source,
                source_authority_id=owner,
                source_corpus_id=dataset,
            )
            with self.provider.session() as session, session.transaction() as scope:
                job = session.runtime.create_job(
                    job_type=RELEVANCE_HOST_PROJECTION_JOB_TYPE, payload=selected.payload
                )
                store = session.relevance_projections
                record = store.create(
                    scope=scope,
                    authorization=RelevanceHostProjectionJobAuthorization.from_metadata(
                        job_id=job.id, metadata=selected
                    ),
                    target_corpus_revision=2,
                    now=NOW,
                )
                return store.invalidate(
                    job_id=record.job_id,
                    authorization_digest=record.authorization_digest,
                    expected_lifecycle_state=record.lifecycle_state,
                    expected_acquisition_generation=record.acquisition_generation,
                    expected_checkpoint_revision=record.checkpoint.revision,
                    expected_target_revision=record.checkpoint.target_revision,
                    now=NOW,
                )

        def latest(source=plugin, **selectors):
            with self.provider.session(readonly=True) as session, session.read_snapshot():
                return session.relevance_projections.get_latest_for_source(
                    source_plugin_id=source, **selectors
                )

        self.assertIsNone(latest())
        first = create()
        self.assertEqual(latest(), first)
        for _ in range(8):
            create(source="fixture.unrelated.p" + uuid4().hex)
        self.assertEqual(latest(), first)
        self.assertIsNone(latest(plugin[:-1]))
        second = create(2)
        self.assertEqual(latest(), second)
        third = create(owner=other_authority)
        fourth = create(dataset=other_corpus)
        create(source=plugin[:-1] + "y")
        self.assertEqual(latest(), fourth)
        self.assertEqual(latest(source_authority_id=authority), fourth)
        self.assertEqual(latest(source_corpus_id=corpus), third)
        self.assertEqual(latest(source_authority_id=authority, source_corpus_id=corpus), second)
        self.assertEqual(
            latest(source_authority_id=other_authority, source_corpus_id=corpus), third
        )
        self.assertEqual(
            latest(source_authority_id=authority, source_corpus_id=other_corpus), fourth
        )
        self.assertIsNone(
            latest(source_authority_id=other_authority, source_corpus_id=other_corpus)
        )
        self.assertIsNone(latest(plugin[:-1]))
        self.assertIsNone(latest(plugin.upper()))

    def test_stale_compare_and_set_leaves_dispatch_evidence_unchanged(self):
        reserved, _, _ = self.fixture()
        self.save(reserved)
        dispatched = self.dispatch(reserved)
        stale = replace(
            reserved,
            state=State.ABORTED,
            revision=1,
            recovery_request_digest=RECOVERY_DIGEST,
            response_utf8=RESPONSE,
        )
        with self.provider.session() as session, session.transaction() as scope:
            with self.assertRaises(ProjectionJournalError):
                session.relevance_journal.save(record=stale, previous=reserved, scope=scope)
            self.assertEqual(
                session.relevance_journal.get(
                    job_id=reserved.job_id, operation_id=reserved.operation.operation_id
                ),
                dispatched,
            )

    def test_uncertain_effect_cannot_be_changed_to_success_or_reservation(self):
        reserved, _, _ = self.fixture()
        self.save(reserved)
        dispatched = self.dispatch(reserved)
        unresolved = replace(
            dispatched,
            state=State.EFFECT_UNRESOLVED,
            revision=2,
            recovery_request_digest=RECOVERY_DIGEST,
            response_utf8=RESPONSE,
        )
        self.save(unresolved, dispatched)
        late = replace(unresolved, state=State.COMPLETED, revision=3, recovery_request_digest=None)
        with self.assertRaises(ProjectionJournalError):
            self.save(late, unresolved)
        with self.assertRaises(ProjectionJournalError):
            self.save(reserved)
        with self.assertRaises(ProjectionJournalError):
            self.save(replace(unresolved, state=State.ABORTED, revision=3), unresolved)
        self.assertEqual(self.read(unresolved), unresolved)

    def test_no_entry_tombstone_retains_dispatch_and_refuses_late_reopening(self):
        # This adapter contract supplies an already authorized owner transition;
        # the real host/provider proof gate is exercised at the worker interface.
        reserved, _, _ = self.fixture()
        self.save(reserved)
        dispatched = self.dispatch(reserved)
        aborted = replace(
            dispatched,
            state=State.ABORTED,
            revision=2,
            recovery_request_digest=RECOVERY_DIGEST,
            response_utf8=RESPONSE,
        )
        self.assertEqual(self.save(aborted, dispatched), aborted)
        self.assertEqual(self.read(aborted), aborted)
        self.assertTrue(aborted.embedding_was_dispatched)
        for late in (reserved, dispatched, self.complete(dispatched)):
            with self.assertRaises(ProjectionJournalError):
                self.save(late, aborted)
        self.assertEqual(self.read(aborted), aborted)

    def test_detached_recovery_retains_tombstone_without_vector_generation(self):
        reserved, _, _ = self.fixture()
        aborted = replace(
            reserved,
            state=State.ABORTED,
            execute_request_digest=None,
            recovery_request_digest=RECOVERY_DIGEST,
            response_utf8=RESPONSE,
        )
        self.save(aborted)
        with self.assertRaises(ProjectionJournalError):
            self.save(reserved)
        self.assertEqual(self.read(aborted), aborted)
        with (
            self.provider.session(readonly=True) as session,
            session.read_snapshot(),
            self.assertRaises(MessageVectorStorageError),
        ):
            session.message_vectors.read_page(job_id=reserved.job_id)

    def test_storage_requires_writer_scope_and_coherent_reads(self):
        reserved, _, _ = self.fixture()
        with self.provider.session() as session:
            with self.assertRaises(TransactionScopeError):
                session.relevance_journal.save(record=reserved, previous=None, scope=None)
            with self.assertRaises(TransactionScopeError):
                session.relevance_journal.get(
                    job_id=reserved.job_id, operation_id=reserved.operation.operation_id
                )
        with self.provider.session(readonly=True) as session, session.read_snapshot():
            for limit in (0, 65, True):
                with self.assertRaises(ProjectionJournalError):
                    session.relevance_journal.list_page(job_id=reserved.job_id, limit=limit)

    def test_record_shape_rejects_invalid_or_oversized_response(self):
        reserved, _, _ = self.fixture()
        for response in (
            b"[]",
            b'{"x":NaN}',
            b'{"x":1,"x":2}',
            b'{"x":"\\ud800"}',
            b'{"x":"' + b"x" * 65_536 + b'"}',
        ):
            with self.assertRaises(ProjectionJournalError):
                self.complete(reserved, response=response)
        for updates in (
            {"revision": True},
            {"execute_request_digest": "invalid"},
            {"state": State.EMBEDDING_DISPATCHED},
        ):
            with self.assertRaises(ProjectionJournalError):
                replace(reserved, **updates)


class ProjectionWriterConfirmationContract:
    """The current-operation fixture supplies identical journal closure assertions."""

    def writer_reservation(self):
        return ProjectionOperationRecord(
            self.record.job_id,
            self.record.inflight_operation,
            EXECUTE_DIGEST,
            None,
            State.RESERVED,
            False,
            0,
            None,
        )


def assert_sqlite_independent_confirmation_after_snapshot_cleanup(case):
    """DELETE-journal readers end before a separate writer can commit."""
    from branespace.data_layer.sqlite.substrate.events.profile_preparation_changes import (
        SQLiteProfilePreparationChangeReader,
    )

    case.arrange_current()
    original_read = SQLiteProfilePreparationChangeReader.observe_phase
    entered, committed, confirmed = [], [], []

    def confirm(reader, acquire, *, cursor=None):
        case.assertEqual(entered, [])
        case.assertIs(acquire.__self__, observation._reader)
        case.assertIs(acquire.__func__, CurrentOperationReader.confirmation)
        case.assertIs(reader._connection_owner, case.provider.connection_owner)
        case.assertEqual(reader._expected_history, case.history)
        case.assertFalse(reader._closed)
        case.assertFalse(snapshot._connection.in_transaction)
        case.assertIsNone(snapshot.transactions._storage_phase)
        entered.append(reader)
        with writer.transaction() as scope:
            revoked = case.permission(writer).revoke_in_current_transaction(
                **asdict(case.grant),
                scope=scope,
                actor_id="fixture",
            )
            case.assertTrue(revoked.grant_found)
            case.assertFalse(revoked.already_revoked)
        committed.append(revoked.record)  # Only after the actual COMMIT returns.
        with writer.read_snapshot():
            canonical = writer.scoped_permissions.get_current_with_event_revision(
                **asdict(case.grant)
            )
        case.assertEqual(canonical[0], revoked.record)
        case.assertEqual(canonical[0].status.value, "revoked")
        case.assertGreater(canonical[1], original.grant_revision)
        result = original_read(reader, acquire, cursor=cursor)
        case.assertEqual((result[1].grant, result[1].grant_revision), canonical)
        case.assertNotEqual(result[1], original)
        confirmed.append(canonical)
        return result  # The original owner must now reject changed dependencies.

    with (
        case.provider.session() as writer,
        patch.object(SQLiteProfilePreparationChangeReader, "observe_phase", confirm),
        case.assertRaises(CoreStorageUnavailable),
        case.provider.projection_operation_session(
            case.request,
            readonly=True,
            expected_history=case.history,
        ) as (snapshot, _, observation),
    ):
        original = observation.read()
        case.assertEqual(original.grant.to_grant(), case.grant)
        case.assertEqual(original.grant.status.value, "active")
        case.assertTrue(snapshot._connection.in_transaction)
        case.assertEqual(observation.read(), original)
        case.assertFalse(observation.unchanged())
    case.assertEqual(len(entered), 1)
    case.assertEqual(len(committed), 1)
    case.assertEqual(len(confirmed), 1)
    case.assertTrue(entered[0]._closed)
    with case.provider.session(readonly=True) as session, session.read_snapshot():
        case.assertEqual(
            session.scoped_permissions.get_current_with_event_revision(**asdict(case.grant)),
            confirmed[0],
        )
    with case.assertRaises(TransactionScopeError):
        observation.read()
    case.assertFalse(observation.unchanged())


class SQLiteProjectionJournalTests(
    ProjectionJournalContract, SQLiteVectorFixture, unittest.TestCase
):
    engine = "sqlite"


class PostgreSQLProjectionJournalTests(ProjectionJournalContract, PostgreSQLVectorFixture):
    engine = "postgresql"


@unittest.skipUnless(ORACLE_AVAILABLE, ORACLE_REQUIRED)
class OracleProjectionJournalTests(
    ProjectionJournalContract, OracleVectorFixture, unittest.TestCase
):
    engine = "oracle"


@unittest.skipUnless(MYSQL_AVAILABLE, MYSQL_REQUIRED)
class MySQLProjectionJournalTests(ProjectionJournalContract, MySQLVectorFixture, unittest.TestCase):
    engine = "mysql"


@unittest.skipUnless(SQLSERVER_AVAILABLE, SQLSERVER_REQUIRED)
class SQLServerProjectionJournalTests(
    ProjectionJournalContract, SQLServerVectorFixture, unittest.TestCase
):
    engine = "sqlserver"

    def test_plugin_latest_generation_preserves_exact_partial_selectors(self):
        import json
        from unittest.mock import patch

        from branespace.data_layer.sqlserver.relevance import projection_operations
        from tests.integration.relevance.performance.native_meter import sqlserver_statement_plan

        captured = []
        original = projection_operations.native_row

        def observed(connection, statement, parameters):
            result = original(connection, statement, parameters)
            if "source_plugin_key=" in statement:
                captured.append((statement, dict(parameters), result is None))
            return result

        with patch.object(projection_operations, "native_row", observed):
            super().test_plugin_latest_generation_preserves_exact_partial_selectors()
        plans = []
        for absent in (False, True):
            query = next(
                (statement, parameters)
                for statement, parameters, missing in reversed(captured)
                if missing == absent and parameters["2"] is None and parameters["4"] is None
            )
            nodes = sqlserver_statement_plan(self.native.owner, query)
            # Tiny fixtures may legitimately use a scan. Verify indexability
            # separately, without adding a hint to the production query.
            statement, parameters = query
            seek_query = statement.replace(
                "FROM relevance_host_projection_coordination WHERE",
                "FROM relevance_host_projection_coordination WITH "
                "(INDEX(relevance_projection_plugin_latest_idx), FORCESEEK) WHERE",
            )
            self.assertNotEqual(seek_query, statement)
            seek_nodes = sqlserver_statement_plan(self.native.owner, (seek_query, parameters))
            self.assertTrue(
                any(
                    node["operation"] == "Index Seek"
                    and node.get("index") == "[relevance_projection_plugin_latest_idx]"
                    for node in seek_nodes
                ),
                seek_nodes,
            )
            plans.append({"absent": absent, "nodes": nodes, "diagnostic_seek_nodes": seek_nodes})
        print("SQLServer plugin latest plans " + json.dumps(plans), flush=True)
