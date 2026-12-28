"""Native canonical history contracts and PostgreSQL restore exclusion."""

import sqlite3
import tempfile
import unittest
from contextlib import closing
from dataclasses import replace
from pathlib import Path
from uuid import uuid4

from branespace.kernel.domain.substrate.storage import CoreHistoryAdmission, CoreStorageUnavailable
from tests.integration.substrate.restore.contracts.sessions import HistorySessionContract
from tests.integration.substrate.restore.native import fixture


class SQLiteStorageHistoryTests(HistorySessionContract, unittest.TestCase):
    def setUp(self):
        from branespace.data_layer.sqlite.database.manager import connect_existing_database
        from branespace.data_layer.sqlite.runtime.history import (
            SQLiteHistoryReader,
            SQLiteHistoryStore,
        )
        from branespace.data_layer.sqlite.runtime.initialization import SQLiteCoreStorageBootstrap
        from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
        from branespace.kernel.domain.substrate.storage import (
            CoreAnchorEnrollment,
            CoreStoreIdentity,
        )
        from branespace.kernel.ports.substrate.storage import CoreHistoryReader

        self.path = Path(self.enterContext(tempfile.TemporaryDirectory())) / "core.sqlite3"
        self.identity = CoreStoreIdentity(
            str(uuid4()), str(uuid4()), str(uuid4()), fixture.digest("binding")
        )
        SQLiteCoreStorageBootstrap(self.path).initialize(self.identity)
        self.connection = self.enterContext(closing(connect_existing_database(self.path)))
        self.transactions = SQLiteUnitOfWork(self.connection)
        self.reader: CoreHistoryReader = SQLiteHistoryReader(self.connection, self.transactions)
        self.store = SQLiteHistoryStore(self.connection, self.transactions)
        self.enrollment = CoreAnchorEnrollment(
            self.identity, str(uuid4()), fixture.digest("anchor")
        )

    def enroll(self):
        with self.transactions.transaction() as scope:
            return self.store.enroll_anchor(self.enrollment, scope=scope)

    def provider(self, history=None):
        from branespace.data_layer.sqlite.agents.conversation_turns.provider import (
            SQLiteConversationStorageProvider,
        )
        from branespace.kernel.domain.substrate.storage import CoreStorageRevision

        return SQLiteConversationStorageProvider(
            self.path,
            expected_identity=self.identity,
            expected_revision=CoreStorageRevision(
                self.identity, 1, "c" * 64, self.identity.bootstrap_digest
            ),
            expected_history=history,
        )

    def configuration_provider(self, history=None):
        from branespace.data_layer.sqlite.extensions.configuration.composition import (
            SQLitePluginConfigurationProvider,
        )

        return SQLitePluginConfigurationProvider(
            self.path,
            expected_identity=self.identity,
            expected_revision=self.provider(history).expected_revision,
            expected_history=history,
        )

    def statistics_repository(self, history=None):
        from branespace.data_layer.sqlite.substrate.statistics.repository import (
            SQLiteNativeStatsRepository,
        )

        return SQLiteNativeStatsRepository(
            self.path,
            expected_identity=self.identity,
            expected_revision=self.provider(history).expected_revision,
            expected_history=history,
        )

    def publish_next(self, history):
        return self.publish(self.transition(history))

    def test_first_submission_title_uses_its_post_transition_history(self):
        from branespace.kernel.domain.agents.sessions.deletion import permanent_exclusions_digest
        from tests.support.agents.runs.session_service import verify_native_session_title_page

        initial = self.enroll()
        history = self.publish(
            replace(self.transition(initial), exclusions_digest=permanent_exclusions_digest(()))
        )
        home = Path(self.enterContext(tempfile.TemporaryDirectory()))
        verify_native_session_title_page(self, self.provider(history), home)

    def test_native_providers_without_explicit_identity_capture_initial_history(self):
        from contextlib import ExitStack

        from branespace.data_layer.sqlite.agents.conversation_turns.provider import (
            SQLiteConversationStorageProvider,
        )
        from branespace.data_layer.sqlite.extensions.configuration.composition import (
            SQLitePluginConfigurationProvider,
        )
        from branespace.kernel.ports.agents.conversation_storage import ConversationStorageError
        from branespace.kernel.ports.extensions.configuration import PluginConfigurationStorageError

        providers = (
            SQLiteConversationStorageProvider(self.path),
            SQLitePluginConfigurationProvider(self.path),
        )
        with ExitStack() as stack:
            sessions = [stack.enter_context(provider.session()) for provider in providers]
            self.enroll()
            for session in sessions:
                with self.assertRaises(CoreStorageUnavailable), session.transaction():
                    self.fail("an unpinned native provider adopted enrolled history")
        for provider in providers:
            with (
                self.assertRaises((ConversationStorageError, PluginConfigurationStorageError)),
                provider.session(),
            ):
                self.fail("an unpinned native provider reopened enrolled history")

    def transition(self, history):
        from branespace.kernel.domain.substrate.storage import CoreHistoryTransition

        head = self.connection.execute(
            "SELECT id, sequence FROM events ORDER BY sequence DESC LIMIT 1"
        ).fetchone()
        return CoreHistoryTransition(
            identity=self.identity,
            restore_id=str(uuid4()),
            intent_digest=fixture.digest("intent"),
            departed_history_id=history.history_id,
            departed_generation=1,
            backup_history_id=history.history_id,
            backup_event_id=head["id"],
            backup_event_sequence=head["sequence"],
            history_id=str(uuid4()),
            cutover_iat=2_000_000_001,
            backup_digest=fixture.digest("backup"),
            fingerprint_digest=fixture.digest("fingerprint"),
            tail_digest=fixture.digest("tail"),
            review_digest=fixture.digest("review"),
            exclusions_digest=fixture.digest("exclusions"),
            anchor_id=history.anchor_id,
            anchor_digest=history.anchor_digest,
        )

    def publish(self, transition):
        with self.transactions.transaction() as scope:
            return self.store.publish(transition, scope=scope)

    def event_count(self):
        return self.connection.execute("SELECT COUNT(*) FROM events").fetchone()[0]

    def test_initial_history_and_historical_reads_do_not_append_events(self):
        initial = CoreHistoryAdmission(self.identity, self.identity.history_id)
        before = self.event_count()
        self.assertEqual(self.reader.current(), initial)
        self.assertEqual(self.reader.require_current(None), initial)
        self.reader.require_fact_history(initial.history_id, 1, last_sequence=before)
        self.assertEqual(self.event_count(), before)
        self.assertFalse(self.connection.in_transaction)

    def test_enrollment_is_exact_idempotent_and_requires_a_pin_after_reopen(self):
        from branespace.data_layer.sqlite.database.manager import connect_readonly_database
        from branespace.data_layer.sqlite.runtime.history import SQLiteHistoryReader
        from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork

        history = self.enroll()
        count = self.event_count()
        self.assertEqual(self.enroll(), history)
        self.assertEqual(self.event_count(), count)
        with self.transactions.transaction() as scope, self.assertRaises(CoreStorageUnavailable):
            self.store.enroll_anchor(replace(self.enrollment, anchor_id=str(uuid4())), scope=scope)
        with closing(connect_readonly_database(self.path)) as connection:
            reader = SQLiteHistoryReader(connection, SQLiteUnitOfWork(connection))
            self.assertEqual(reader.current(), history)
            self.assertEqual(reader.require_current(history), history)
            with self.assertRaises(CoreStorageUnavailable):
                reader.require_current(None)

    def test_enrollment_and_caller_writes_rollback_together(self):
        from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore

        count = self.event_count()
        with (
            self.assertRaisesRegex(RuntimeError, "caller abort"),
            self.transactions.transaction() as scope,
        ):
            SQLiteEventStore(self.connection).append(
                event_type="test.review", source="test", actor_id="operator", payload={}
            )
            self.store.enroll_anchor(self.enrollment, scope=scope)
            raise RuntimeError("caller abort")
        self.assertEqual(self.event_count(), count)
        self.assertIsNone(self.reader.current().anchor_id)

    def test_publication_rollback_and_retry_preserve_initialization(self):
        history = self.enroll()
        transition = self.transition(history)
        count = self.event_count()
        with (
            self.assertRaisesRegex(RuntimeError, "caller abort"),
            self.transactions.transaction() as scope,
        ):
            self.store.publish(transition, scope=scope)
            raise RuntimeError("caller abort")
        self.assertEqual(self.reader.current(), history)
        self.assertEqual(self.event_count(), count)
        current = self.publish(transition)
        self.assertEqual(current.identity, self.identity)
        self.assertEqual(self.reader.require_current(current), current)
        with self.assertRaises(CoreStorageUnavailable):
            self.reader.require_current(history)
        count = self.event_count()
        self.assertEqual(self.publish(transition), current)
        self.assertEqual(self.event_count(), count)

    def test_historical_intervals_remain_readable_without_crossing_history(self):
        initial = self.enroll()
        first_transition = self.transition(initial)
        first = self.publish(first_transition)
        second_transition = self.transition(first)
        second = self.publish(second_transition)
        for history, start, end in (
            (initial, 1, first_transition.backup_event_sequence),
            (first, first.transition_sequence, second_transition.backup_event_sequence),
            (second, second.transition_sequence, second.transition_sequence),
        ):
            self.reader.require_fact_history(history.history_id, start, last_sequence=end)
            with self.assertRaises(CoreStorageUnavailable):
                self.reader.require_fact_history(str(uuid4()), start, last_sequence=end)
        for history, start, end in (
            (initial, first_transition.backup_event_sequence, first.transition_sequence),
            (first, first.transition_sequence, second.transition_sequence),
            (second, second_transition.backup_event_sequence, second.transition_sequence),
        ):
            with self.assertRaises(CoreStorageUnavailable):
                self.reader.require_fact_history(history.history_id, start, last_sequence=end)
        with self.assertRaises(CoreStorageUnavailable):
            self.publish(first_transition)

    def test_invalid_or_missing_event_intervals_fail_at_the_contract_boundary(self):
        for start, end in (
            (True, 1),
            (0, 1),
            (2, 1),
            (1, False),
            (1, 2**63),
            (2**63, None),
            (9999, None),
        ):
            with self.subTest(start=start, end=end), self.assertRaises(CoreStorageUnavailable):
                self.reader.require_fact_history(self.identity.history_id, start, last_sequence=end)

    def test_operator_and_reader_reject_foreign_and_expired_scopes(self):
        from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
        from branespace.kernel.ports.substrate.transactions import TransactionScopeError

        other = SQLiteUnitOfWork(self.connection)
        with other.transaction() as foreign:
            for action in (
                lambda: self.reader.current(scope=foreign),
                lambda: self.store.enroll_anchor(self.enrollment, scope=foreign),
                lambda: self.reader.require_fact_history(
                    self.identity.history_id, 1, scope=foreign
                ),
            ):
                with self.assertRaises(TransactionScopeError):
                    action()
        with self.transactions.transaction() as expired:
            self.store.enroll_anchor(self.enrollment, scope=expired)
        with self.assertRaises(TransactionScopeError):
            self.reader.current(scope=expired)
        with self.assertRaises(TransactionScopeError):
            self.store.publish(self.transition(self.reader.current()), scope=None)

    def test_failed_native_publication_rolls_back_only_its_receipt(self):
        from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore

        history = self.enroll()
        bad = replace(self.transition(history), backup_event_id=str(uuid4()))
        count = self.event_count()
        with self.transactions.transaction() as scope:
            with self.assertRaises(CoreStorageUnavailable):
                self.store.publish(bad, scope=scope)
            self.assertEqual(self.event_count(), count)
            self.assertEqual(self.store.current(scope=scope), history)
            SQLiteEventStore(self.connection).append(
                event_type="test.review", source="test", actor_id="operator", payload={}
            )
        self.assertEqual(self.event_count(), count + 1)
        self.assertEqual(self.reader.current(), history)

    def test_same_intent_with_different_receipt_cannot_be_reused(self):
        history = self.enroll()
        transition = self.transition(history)
        current = self.publish(transition)
        count = self.event_count()
        with self.assertRaises(CoreStorageUnavailable):
            self.publish(replace(transition, review_digest=fixture.digest("other review")))
        self.assertEqual(self.event_count(), count)
        self.assertEqual(self.reader.current(), current)

    def test_receipt_projection_is_append_only(self):
        history = self.enroll()
        for sql in (
            "UPDATE core_storage_history_receipts SET payload_digest = ?",
            "DELETE FROM core_storage_history_receipts WHERE payload_digest != ?",
        ):
            with self.assertRaises(sqlite3.IntegrityError):
                self.connection.execute(sql, ("e" * 64,))
        self.assertEqual(self.reader.current(), history)

    def assert_metadata_fault(self, statement, parameters=()):
        expected = self.reader.current()
        with (
            self.assertRaisesRegex(RuntimeError, "undo corruption"),
            self.transactions.transaction(),
        ):
            # Disposable corruption; trigger changes and data roll back together.
            for row in self.connection.execute(
                "SELECT name FROM sqlite_master WHERE type='trigger'"
            ).fetchall():
                self.connection.execute('DROP TRIGGER "' + row[0].replace('"', '""') + '"')
            self.connection.execute(statement, parameters)
            with self.assertRaises(CoreStorageUnavailable):
                self.reader.current()
            raise RuntimeError("undo corruption")
        self.assertEqual(self.reader.current(), expected)

    def test_orphan_projection_cannot_be_treated_as_initial_history(self):
        self.assert_metadata_fault(
            "INSERT INTO core_storage_history_receipts SELECT ?, 'history', id, ? "
            "FROM events ORDER BY sequence LIMIT 1",
            (str(uuid4()), "f" * 64),
        )

    def test_initialization_and_store_creation_require_canonical_operator(self):
        from branespace.kernel.domain.substrate.storage import CORE_STORE_INITIALIZED_EVENT

        for statement, parameters in (
            (
                "UPDATE events SET actor_id = 'wrong.operator' WHERE event_type = ?",
                (CORE_STORE_INITIALIZED_EVENT,),
            ),
            (
                "UPDATE events SET actor_id = 'wrong.operator' WHERE id = "
                "(SELECT source_event_id FROM branes WHERE id = ?)",
                (self.identity.store_id,),
            ),
        ):
            with self.subTest(statement=statement):
                self.assert_metadata_fault(statement, parameters)

    def test_enrollment_requires_complete_canonical_provenance(self):
        from branespace.kernel.domain.substrate.storage import CORE_ANCHOR_ENROLLED_EVENT

        self.enroll()
        cases = (
            ("DELETE FROM core_storage_history_receipts", ()),
            ("UPDATE core_storage_history_receipts SET payload_digest = ?", ("f" * 64,)),
            (
                "UPDATE events SET actor_id = 'wrong.operator' WHERE event_type = ?",
                (CORE_ANCHOR_ENROLLED_EVENT,),
            ),
            (
                "UPDATE events SET source = 'wrong.source' WHERE event_type = ?",
                (CORE_ANCHOR_ENROLLED_EVENT,),
            ),
            (
                "UPDATE branes SET brane_type = 'wrong.type' WHERE id = ?",
                (self.enrollment.anchor_id,),
            ),
            ("UPDATE relations SET weight = 0.5", ()),
            (
                "INSERT INTO events (id,event_type,actor_id,source,payload_json,created_at) "
                "SELECT ?,event_type,actor_id,source,payload_json,created_at FROM events WHERE event_type = ?",
                (str(uuid4()), CORE_ANCHOR_ENROLLED_EVENT),
            ),
        )
        for statement, parameters in cases:
            with self.subTest(statement=statement):
                self.assert_metadata_fault(statement, parameters)

    def test_transition_requires_exact_backup_and_current_projection(self):
        from branespace.kernel.domain.substrate.storage import CORE_HISTORY_TRANSITION_EVENT

        self.publish(self.transition(self.enroll()))
        self.store._events.append(
            event_type="fixture.unrelated", source="fixture", actor_id=None, payload={}
        )
        for statement, parameters in (
            ("DELETE FROM core_storage_history_receipts WHERE kind = 'history'", ()),
            (
                "INSERT INTO core_storage_history_receipts SELECT ?, 'history', id, ? "
                "FROM events WHERE event_type != ? ORDER BY sequence DESC LIMIT 1",
                (str(uuid4()), "f" * 64, CORE_HISTORY_TRANSITION_EVENT),
            ),
            (
                "UPDATE events SET payload_json = json_set(payload_json, '$.backup_event_id', ?) WHERE event_type = ?",
                (str(uuid4()), CORE_HISTORY_TRANSITION_EVENT),
            ),
            (
                "UPDATE events SET actor_id = 'wrong.operator' WHERE event_type = ?",
                (CORE_HISTORY_TRANSITION_EVENT,),
            ),
        ):
            with self.subTest(statement=statement):
                self.assert_metadata_fault(statement, parameters)

    def test_caller_snapshot_excludes_committed_history_change_until_release(self):
        from branespace.data_layer.sqlite.database.manager import connect_existing_database
        from branespace.data_layer.sqlite.runtime.history import SQLiteHistoryStore
        from branespace.data_layer.sqlite.transactions.snapshots import sqlite_read_snapshot
        from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork

        history = self.enroll()
        transition = self.transition(history)
        with sqlite_read_snapshot(self.connection):
            self.assertEqual(self.reader.current(), history)
            with closing(connect_existing_database(self.path, busy_timeout_ms=0)) as writer:
                transactions = SQLiteUnitOfWork(writer)
                with (
                    self.assertRaises(sqlite3.OperationalError) as denied,
                    transactions.transaction() as scope,
                ):
                    SQLiteHistoryStore(writer, transactions).publish(transition, scope=scope)
                    self.assertEqual(self.reader.current(), history)
                self.assertEqual(denied.exception.sqlite_errorcode, sqlite3.SQLITE_BUSY)
            self.assertEqual(self.reader.current(), history)
        current = self.publish(transition)
        self.assertEqual(self.reader.current(), current)

    def test_uncertain_commit_reconciles_exact_receipt_without_republication(self):
        from branespace.data_layer.sqlite.runtime.history import SQLiteHistoryStore
        from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
        from branespace.kernel.ports.substrate.transactions import (
            TransactionCommitOutcomeUnknownError,
        )

        class LostAcknowledgement:
            def __init__(self, connection):
                self.connection = connection

            def __getattr__(self, name):
                return getattr(self.connection, name)

            def execute(self, sql, *args):
                result = self.connection.execute(sql, *args)
                if sql == "COMMIT":
                    raise ConnectionError("synthetic acknowledgement loss")
                return result

        transition = self.transition(self.enroll())
        proxy = LostAcknowledgement(self.connection)
        transactions = SQLiteUnitOfWork(proxy)
        with (
            self.assertRaises(TransactionCommitOutcomeUnknownError),
            transactions.transaction() as scope,
        ):
            SQLiteHistoryStore(proxy, transactions).publish(transition, scope=scope)
        committed = self.reader.current()
        self.assertEqual(committed.history_id, transition.history_id)
        count = self.event_count()
        self.assertEqual(self.publish(transition), committed)
        self.assertEqual(self.event_count(), count)

    def test_personal_profile_and_local_snapshot_do_not_adopt_operator_enrollment(self):
        from branespace.app.runtime.storage.selection import (
            initialize_selected_core,
            select_core_storage,
        )
        from branespace.bootstrap.home.paths import ensure_home
        from branespace.data_layer.sqlite.database.manager import (
            connect_existing_database,
            database_path,
        )
        from branespace.data_layer.sqlite.database.snapshot_inspection import (
            NodeSnapshotDatabaseError,
            hold_stopped_node_databases,
        )
        from branespace.data_layer.sqlite.runtime.history import SQLiteHistoryStore
        from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork

        home = ensure_home(self.path.parent / "personal")
        initialize_selected_core(home)
        selected = self.enterContext(select_core_storage(home))
        with closing(connect_existing_database(database_path(home))) as connection:
            transactions = SQLiteUnitOfWork(connection)
            with transactions.transaction() as scope:
                SQLiteHistoryStore(connection, transactions).enroll_anchor(
                    replace(self.enrollment, identity=selected.binding.identity), scope=scope
                )
        with self.assertRaises(CoreStorageUnavailable):
            select_core_storage(home)
        with (
            self.assertRaises(NodeSnapshotDatabaseError),
            hold_stopped_node_databases(
                app_home=home,
                core_revision=selected.binding.admitted_revision,
                durable_relative_paths=("data/branespace.sqlite3",),
                coordination_database_paths=(),
            ),
        ):
            self.fail("initial-only snapshot admitted operator-enrolled history")


class PostgreSQLStorageHistoryTests(HistorySessionContract, fixture.PostgreSQLRestoreFixture):
    def test_first_submission_titles_remain_readable_after_history_transition(self):
        from branespace.app.services.agents.sessions.projections.queries import read_session_catalog
        from tests.support.agents.runs.session_service import verify_native_session_title_page

        initial = self.enroll()
        home = Path(self.enterContext(tempfile.TemporaryDirectory()))
        verify_native_session_title_page(self, self.provider(initial), home)
        history = self.publish_next(initial)
        page = read_session_catalog(
            app_home=home,
            include_archived=False,
            normalized_limit=100,
            storage_provider=self.provider(history),
        ).sessions
        self.assertEqual(len(page), 4)
        self.assertEqual(
            {row.title for row in page},
            {"Agent session", *(f"Unicode Łódź 東京 {index}" for index in range(1, 4))},
        )

    def configuration_provider(self, history=None):
        from branespace.data_layer.postgresql.extensions.composition import (
            PostgreSQLPluginConfigurationProofProvider,
        )

        return PostgreSQLPluginConfigurationProofProvider(
            self.runtime, self.identity.store_id, expected_history=history
        )

    def statistics_repository(self, history=None):
        from branespace.data_layer.postgresql.substrate.statistics import (
            PostgreSQLNativeStatsRepository,
        )
        from branespace.kernel.domain.substrate.storage import CoreStorageRevision

        return PostgreSQLNativeStatsRepository(
            self.runtime,
            expected_identity=self.identity,
            expected_revision=CoreStorageRevision(
                self.identity, 1, "c" * 64, self.identity.bootstrap_digest
            ),
            expected_history=history,
        )

    def publish_next(self, history):
        from branespace.data_layer.postgresql.database.connection import open_connection
        from branespace.data_layer.postgresql.runtime.history import PostgreSQLHistoryStore
        from branespace.data_layer.postgresql.transactions.unit_of_work import PostgreSQLUnitOfWork
        from branespace.kernel.ports.substrate.namespace import NamespaceStamp

        transition = self.transition(
            history, NamespaceStamp(self.identity.store_id, history.history_id, 1)
        )
        with open_connection(self.operator) as connection:
            transactions = PostgreSQLUnitOfWork(connection)
            with transactions.transaction() as scope:
                return PostgreSQLHistoryStore(connection, transactions).publish(
                    transition, scope=scope
                )

    def assert_metadata_fault(self, statement, parameters=()):
        from branespace.data_layer.postgresql.database.connection import open_connection
        from branespace.data_layer.postgresql.runtime.history import inspect_current_history
        from branespace.kernel.ports.agents.conversation_storage import ConversationStorageError

        with open_connection(self.operator) as connection:
            expected = inspect_current_history(connection, expected_store_id=self.identity.store_id)
            # Disposable operator-only corruption; all mutations and trigger
            # changes roll back before the next normal selected read.
            with connection.transaction(force_rollback=True):
                connection.execute("SET LOCAL session_replication_role = replica")
                connection.execute(statement, parameters)
                with self.assertRaises((CoreStorageUnavailable, ConversationStorageError)):
                    inspect_current_history(connection, expected_store_id=self.identity.store_id)
            self.assertEqual(
                inspect_current_history(connection, expected_store_id=self.identity.store_id),
                expected,
            )

    def test_identity_batch_retains_missing_duplicate_and_provenance_rejections(self):
        from branespace.kernel.domain.substrate.storage import CORE_STORE_INITIALIZED_EVENT

        for statement, parameters in (
            ("DELETE FROM core_storage_identity", ()),
            ("UPDATE core_storage_identity SET profile = 'foreign.profile'", ()),
            ("UPDATE core_storage_identity SET store_id = %s", (str(uuid4()),)),
            ("UPDATE core_storage_identity SET history_id = %s", (str(uuid4()),)),
            ("UPDATE core_storage_identity SET migration_checksum = %s", ("f" * 64,)),
            (
                "UPDATE core_storage_identity SET initial_migration_count = initial_migration_count + 1",
                (),
            ),
            ("DELETE FROM events WHERE event_type = %s", (CORE_STORE_INITIALIZED_EVENT,)),
            (
                "INSERT INTO events (sequence,id,event_type,actor_id,source,payload_json,created_at) "
                "SELECT sequence + 100000, %s, event_type, actor_id, source, payload_json, created_at "
                "FROM events WHERE event_type = %s",
                (str(uuid4()), CORE_STORE_INITIALIZED_EVENT),
            ),
            ("DELETE FROM branes WHERE id = %s", (self.identity.store_id,)),
            (
                "UPDATE branes SET source_event_id = (SELECT id FROM events WHERE event_type = %s) "
                "WHERE id = %s",
                (CORE_STORE_INITIALIZED_EVENT, self.identity.store_id),
            ),
            (
                "UPDATE events SET actor_id = 'wrong.operator' WHERE event_type = %s",
                (CORE_STORE_INITIALIZED_EVENT,),
            ),
            (
                "UPDATE events SET sequence = (SELECT MAX(sequence) + 1 FROM events) "
                "WHERE id = (SELECT source_event_id FROM branes WHERE id = %s)",
                (self.identity.store_id,),
            ),
            (
                "UPDATE events SET payload_json = %s || substring(payload_json FROM 2) "
                "WHERE event_type = %s",
                ('{"store_id":"ambiguous",', CORE_STORE_INITIALIZED_EVENT),
            ),
        ):
            with self.subTest(statement=statement):
                self.assert_metadata_fault(statement, parameters)

    def test_initial_identity_and_history_each_require_one_native_read(self):
        from branespace.data_layer.postgresql.database.connection import open_connection
        from branespace.data_layer.postgresql.database.schema import inspect_core_identity
        from branespace.data_layer.postgresql.runtime.history import inspect_current_history
        from branespace.data_layer.postgresql.transactions.unit_of_work import (
            postgresql_read_snapshot,
        )

        class CountedConnection:
            def __init__(self, connection):
                self.connection, self.reads = connection, 0

            def __getattr__(self, name):
                return getattr(self.connection, name)

            def execute(self, *arguments, **keywords):
                self.reads += 1
                return self.connection.execute(*arguments, **keywords)

        with open_connection(self.runtime) as connection, postgresql_read_snapshot(connection):
            counted = CountedConnection(connection)
            for reader, expected in (
                (inspect_core_identity, self.identity),
                (
                    inspect_current_history,
                    CoreHistoryAdmission(self.identity, self.identity.history_id),
                ),
            ):
                with self.subTest(reader=reader.__name__):
                    before = counted.reads
                    self.assertEqual(
                        reader(counted, expected_store_id=self.identity.store_id), expected
                    )
                    self.assertEqual(counted.reads - before, 1)

    def test_initial_history_batch_cannot_hide_orphan_projection(self):
        from branespace.kernel.domain.substrate.storage import CORE_STORE_INITIALIZED_EVENT

        self.assert_metadata_fault(
            "INSERT INTO core_storage_history_receipts (receipt_id,kind,source_event_id,payload_digest) "
            "SELECT %s,'history',id,%s FROM events WHERE event_type = %s",
            (str(uuid4()), "f" * 64, CORE_STORE_INITIALIZED_EVENT),
        )

    def test_enrolled_history_batch_checks_duplicate_anchor_and_unmatched_history(self):
        from branespace.kernel.domain.substrate.storage import (
            CORE_ANCHOR_ENROLLED_EVENT,
            CORE_STORE_INITIALIZED_EVENT,
        )

        self.enroll()
        self.assert_metadata_fault(
            "INSERT INTO events (sequence,id,event_type,actor_id,source,payload_json,created_at) "
            "SELECT sequence + 100000, %s, event_type, actor_id, source, payload_json, created_at "
            "FROM events WHERE event_type = %s",
            (str(uuid4()), CORE_ANCHOR_ENROLLED_EVENT),
        )
        for kind in ("anchor", "history"):
            with self.subTest(kind=kind):
                self.assert_metadata_fault(
                    "INSERT INTO core_storage_history_receipts "
                    "(receipt_id,kind,source_event_id,payload_digest) "
                    "SELECT %s,%s,id,%s FROM events WHERE event_type = %s",
                    (str(uuid4()), kind, "f" * 64, CORE_STORE_INITIALIZED_EVENT),
                )

    def test_enrollment_is_exact_idempotent_and_missing_pin_denies(self):
        with self.provider().session() as session, session.read_snapshot():
            self.assertEqual(
                session.history.current(),
                CoreHistoryAdmission(self.identity, self.identity.history_id),
            )
        history = self.enroll()
        self.assertEqual(self.enroll(), history)
        with self.assertRaises(CoreStorageUnavailable), self.provider().session():
            self.fail("unbound provider adopted enrolled history")
        with (
            self.provider(history).session() as session,
            session.transactions.transaction() as scope,
        ):
            self.assertEqual(session.history.require_current(history, scope=scope), history)
            session.require_participants(scope)
        with self.assertRaises(CoreStorageUnavailable):
            self.namespace.start_service()
        service = self.bound_namespace(history).start_service()
        service.close()

    def test_open_session_rechecks_anchor_after_writer_wait(self):
        with self.provider(operator=True).session() as session:
            self.enroll()
            with (
                session.transactions.transaction() as scope,
                self.assertRaises(CoreStorageUnavailable),
            ):
                session.require_participants(scope)

    def test_restore_excludes_live_owner_and_admitted_operator(self):
        from branespace.kernel.ports.substrate.namespace import NamespaceAdmissionError

        history = self.enroll()
        namespace = self.bound_namespace(history)
        service = namespace.start_service()
        departed = namespace.drain()
        with (
            self.assertRaises(NamespaceAdmissionError),
            namespace.restoration(expected_history=history, departed=departed),
        ):
            self.fail("restore overtook live owner")
        service.close()
        # A pre-drain captain handle cannot admit after drain; exclusion remains closed.
        with (
            namespace.restoration(expected_history=history, departed=departed),
            self.assertRaises(NamespaceAdmissionError),
        ):
            namespace.start_service()
        self.assertEqual(namespace.inspect()[1], "migrating")

    def test_transition_and_other_writes_rollback_together(self):
        history = self.enroll()
        namespace = self.bound_namespace(history)
        departed = namespace.drain()
        transition = self.transition(history, departed)
        with namespace.restoration(expected_history=history, departed=departed) as lease:
            with (
                self.assertRaisesRegex(RuntimeError, "caller abort"),
                lease.transaction() as (session, scope),
            ):
                session.events.append(
                    event_type="test.review",
                    source="test",
                    actor_id="local.node.operator",
                    payload={},
                )
                lease.publish_history(transition, scope=scope)
                raise RuntimeError("caller abort")
            self.assertEqual(lease.inspect_history(), history)
            with lease.transaction() as (session, scope):
                current = lease.publish_history(transition, scope=scope)
                session.require_participants(scope)
            self.assertEqual(lease.inspect_history(), current)
            self.assertEqual(current.identity, self.identity)
        with self.assertRaises(CoreStorageUnavailable), self.provider(history).session():
            self.fail("old pinned history survived publication")
        with self.provider(current).session() as session, session.read_snapshot():
            self.assertEqual(session.history.current(), current)
            session.history.require_fact_history(
                history.history_id, transition.backup_event_sequence
            )
            session.history.require_fact_history(current.history_id, current.transition_sequence)
            with self.assertRaises(CoreStorageUnavailable):
                session.history.require_fact_history(
                    current.history_id, transition.backup_event_sequence
                )
            with self.assertRaises(CoreStorageUnavailable):
                session.history.require_fact_history(str(uuid4()), current.transition_sequence)
        stamp, phase = self.bound_namespace(current).inspect()
        self.assertEqual(
            (stamp.history_id, stamp.generation, phase),
            (current.history_id, departed.generation + 1, "recovery"),
        )

    def test_preparation_cursor_has_current_history_and_original_identity_remains(self):
        from branespace.data_layer.postgresql.database.schema import inspect_core_identity
        from branespace.kernel.domain.extensions.preparation_changes import (
            ProfilePreparationChangesUnavailable,
        )

        history = self.enroll()
        observer = self.provider(history).preparation_reader()
        self.addCleanup(observer.close)
        cursor = observer.read().cursor
        namespace = self.bound_namespace(history)
        departed = namespace.drain()
        transition = self.transition(history, departed)
        with (
            namespace.restoration(expected_history=history, departed=departed) as lease,
            lease.transaction() as (_session, scope),
        ):
            current = lease.publish_history(transition, scope=scope)
        with self.assertRaises(ProfilePreparationChangesUnavailable):
            observer.read(cursor=cursor)
        with self.provider(current).session() as session, session.read_snapshot():
            observation = session.preparation_changes.read()
            self.assertEqual(observation.cursor.history_id, current.history_id)
            self.assertEqual(
                inspect_core_identity(
                    session._connection, expected_store_id=self.identity.store_id
                ),
                self.identity,
            )

    def test_runtime_cannot_write_operational_history_projection(self):
        from psycopg.errors import InsufficientPrivilege

        with self.provider().session() as session, self.assertRaises(InsufficientPrivilege):
            session._connection.execute("DELETE FROM core_storage_history_receipts")

    def test_missing_latest_projection_fails_closed(self):
        from branespace.data_layer.postgresql.database.connection import open_connection

        history = self.enroll()
        with open_connection(self.operator) as connection:
            connection.execute(
                "ALTER TABLE core_storage_history_receipts DISABLE TRIGGER core_history_receipts_append_only"
            )
            connection.execute("DELETE FROM core_storage_history_receipts")
        with self.assertRaises(CoreStorageUnavailable), self.provider(history).session():
            self.fail("missing canonical receipt index was treated as initial")

    def test_first_backup_enrollment_requires_drained_owner_exclusion(self):
        from branespace.kernel.ports.substrate.namespace import NamespaceAdmissionError

        initial = self.namespace.inspect()[0]
        with self.assertRaises(NamespaceAdmissionError):
            self.namespace.enroll_anchor(self.enrollment, departed=initial)
        departed = self.namespace.drain()
        history = self.namespace.enroll_anchor(self.enrollment, departed=departed)
        self.assertEqual(self.namespace.enroll_anchor(self.enrollment, departed=departed), history)
        self.assertEqual(self.bound_namespace(history).inspect()[1], "draining")

    def test_retained_operator_permit_excludes_restore_after_owner_disconnect(self):
        from branespace.kernel.ports.substrate.namespace import NamespaceAdmissionError

        history = self.enroll()
        namespace = self.bound_namespace(history)
        operator = namespace.operator_admission()
        self.addCleanup(operator.close)
        with (
            self.provider(history, operator=True).session() as session,
            operator.admission(session),
        ):
            departed = namespace.drain()
            with (
                self.assertRaises(NamespaceAdmissionError),
                namespace.restoration(expected_history=history, departed=departed),
            ):
                self.fail("restore passed retained disclosure permit")
        with namespace.restoration(expected_history=history, departed=departed):
            pass

    def test_acknowledgement_loss_reconciles_same_publication_without_new_history(self):
        from unittest.mock import patch

        from branespace.data_layer.postgresql.database.connection import open_connection
        from branespace.data_layer.postgresql.runtime.history import inspect_current_history
        from branespace.kernel.ports.substrate.transactions import (
            TransactionCommitOutcomeUnknownError,
        )

        history = self.enroll()
        namespace = self.bound_namespace(history)
        departed = namespace.drain()
        transition = self.transition(history, departed)
        with namespace.restoration(expected_history=history, departed=departed) as lease:
            execute = lease._connection.execute

            def lose_commit(query, *args, **kwargs):
                result = execute(query, *args, **kwargs)
                if query == "COMMIT":
                    raise ConnectionError("synthetic acknowledgement loss")
                return result

            with (
                patch.object(lease._connection, "execute", lose_commit),
                self.assertRaises(TransactionCommitOutcomeUnknownError),
                lease.transaction() as (_session, scope),
            ):
                lease.publish_history(transition, scope=scope)
            from branespace.kernel.ports.substrate.namespace import NamespaceAdmissionError

            with self.assertRaises(NamespaceAdmissionError):
                lease.inspect_history()
        with open_connection(self.operator) as connection:
            committed = inspect_current_history(connection)
        self.assertEqual(committed.history_id, transition.history_id)
        with (
            namespace.restoration(
                expected_history=committed, departed=departed, recovery=True
            ) as lease,
            lease.transaction() as (session, scope),
        ):
            self.assertEqual(lease.publish_history(transition, scope=scope), committed)
            rows = session._connection.execute(
                "SELECT COUNT(*) AS total FROM events WHERE event_type='kernel.storage.history_transitioned.v1'"
            ).fetchone()["total"]
            self.assertEqual(rows, 1)

    def test_explicit_finish_requires_exact_receipt_and_only_then_opens_ready(self):
        from dataclasses import replace

        from branespace.kernel.ports.substrate.namespace import NamespaceAdmissionError
        from tests.integration.substrate.restore.native.fixture import digest

        history = self.enroll()
        namespace = self.bound_namespace(history)
        departed = namespace.drain()
        transition = self.transition(history, departed)
        with (
            namespace.restoration(expected_history=history, departed=departed) as lease,
            lease.transaction() as (_session, scope),
        ):
            current = lease.publish_history(transition, scope=scope)
        with self.assertRaises(NamespaceAdmissionError):
            namespace.finish_restoration(
                replace(transition, intent_digest=digest("other")), current
            )
        self.assertEqual(self.bound_namespace(current).inspect()[1], "recovery")
        stamp = namespace.finish_restoration(transition, current)
        self.assertEqual(stamp.generation, departed.generation + 1)
        self.assertEqual(namespace.finish_restoration(transition, current), stamp)
        service = self.bound_namespace(current).start_service()
        service.close()

    def test_explicit_resume_after_backup_drain_is_new_generation_then_exact_noop(self):
        history = self.enroll()
        namespace = self.bound_namespace(history)
        departed = namespace.drain()
        with (
            namespace.capture(expected_history=history, departed=departed) as lease,
            lease.snapshot() as snapshot,
        ):
            head = snapshot.fingerprint().event_id
        resumed = namespace.resume_after_drain()
        self.assertEqual(resumed.generation, departed.generation + 1)
        self.assertEqual(resumed.history_id, history.history_id)
        self.assertEqual(namespace.resume_after_drain(), resumed)
        self.assertEqual(namespace.inspect(), (resumed, "ready"))
        with self.provider(history).session() as session, session.read_snapshot():
            self.assertEqual(session.history.current(), history)
            self.assertEqual(
                session._connection.execute(
                    "SELECT id FROM events ORDER BY sequence DESC LIMIT 1"
                ).fetchone()["id"],
                head,
            )

    def test_explicit_resume_cannot_take_live_owner_or_recover_unsettled_namespace(self):
        from branespace.kernel.ports.substrate.namespace import NamespaceAdmissionError

        history = self.enroll()
        namespace = self.bound_namespace(history)
        service = namespace.start_service()
        self.addCleanup(service.close)
        with self.assertRaises(NamespaceAdmissionError):
            namespace.resume_after_drain()
        departed = namespace.drain()
        with self.assertRaises(NamespaceAdmissionError):
            namespace.resume_after_drain()
        service.close()
        with namespace.restoration(expected_history=history, departed=departed):
            pass
        with self.assertRaises(NamespaceAdmissionError):
            namespace.resume_after_drain()
        with self.assertRaises(RuntimeError), namespace.maintenance(repair=True):
            raise RuntimeError("synthetic unsettled maintenance")
        self.assertEqual(namespace.inspect()[1], "recovery")
        with self.assertRaises(NamespaceAdmissionError):
            namespace.resume_after_drain()
