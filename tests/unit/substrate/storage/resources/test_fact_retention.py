"""Retained DTOs publish only after explicit successful read closure."""

import unittest
from contextlib import contextmanager
from dataclasses import replace
from threading import Event, Thread
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

from branespace.data_layer.common.transactions.admission import CurrentStorageObservation
from branespace.data_layer.common.transactions.connections import (
    LocalStorageChanges,
    publishes_storage_changes,
)
from branespace.data_layer.common.transactions.fact_retention import (
    EventFactKey,
    FactNamespace,
    SelectedFactRetention,
    remember_event_prefix,
    retain_event_read,
)
from branespace.data_layer.common.transactions.schema_current import SchemaManifest
from branespace.kernel.domain.extensions.preparation_changes import ProfilePreparationChangeCursor
from branespace.kernel.domain.governance.identity import LocalIdentity
from branespace.kernel.domain.substrate.events import Event as CanonicalEvent
from branespace.kernel.domain.substrate.storage import (
    CoreHistoryAdmission,
    CoreStorageRevision,
    CoreStoreIdentity,
)
from branespace.kernel.ports.substrate.transactions import (
    TransactionAdmissionBusy,
    TransactionScopeError,
)


class FixedStorageProgramTests(unittest.TestCase):
    def test_changed_fact_or_admission_reader_disables_closed_acquisition(self):
        from branespace.data_layer.common.runtime import history, plugin_lifecycle, plugin_settings
        from branespace.data_layer.common.transactions import fact_readers
        from branespace.data_layer.common.transactions.admission import evidence
        from branespace.data_layer.common.transactions.fact_readers import authority
        from branespace.data_layer.common.transactions.query_parts import identity

        components = fact_readers.installed_fact_components("sqlite")
        self.assertTrue(fact_readers.fixed_fact_program(components))
        for module, helper in (
            (fact_readers, "closed_fact_session"),
            (authority, "_runtime_authority_records"),
            (evidence, "_receipt"),
            (history, "CoreStoreIdentity"),
            (plugin_lifecycle, "current_activation_fact"),
            (plugin_settings, "PluginSettingsSnapshot"),
            (identity, "require_relation_fact"),
        ):
            with self.subTest(helper=helper), patch.object(module, helper):
                self.assertFalse(fact_readers.fixed_fact_program(components))
        self.assertTrue(fact_readers.fixed_fact_program(components))

    def test_changed_prompt_observation_disables_fixed_command_reuse(self):
        from branespace.data_layer.common.transactions import canonical_commands
        from branespace.data_layer.common.transactions.canonical_commands import prompt_observation

        bindings = canonical_commands._COMMAND_IMPLEMENTATIONS
        for module in (canonical_commands, prompt_observation):
            with self.subTest(module=module.__name__), patch.object(module, "read_phase_authority"):
                self.assertFalse(canonical_commands.command_implementations_current(bindings))
        self.assertTrue(canonical_commands.command_implementations_current(bindings))

    def test_changed_visit_reader_disables_oracle_admission_reuse(self):
        from branespace.data_layer.common.transactions.admission_rows import visit
        from branespace.data_layer.oracle.runtime import history

        self.assertTrue(history._ADMISSION_DEPENDENCIES.current())
        with patch.object(visit, "visit_head_parts"):
            self.assertFalse(history._ADMISSION_DEPENDENCIES.current())
        self.assertTrue(history._ADMISSION_DEPENDENCIES.current())


class ContentDecodeTests(unittest.TestCase):
    def test_slow_detached_hit_does_not_hold_the_shared_cache_lock(self):
        from branespace.data_layer.common.transactions import fact_retention

        memo = fact_retention.ContentDecodeMemo()
        memo.read("slow", lambda: {"value": "slow"})
        memo.read("fast", lambda: {"value": "fast"})
        entered, release, finished = Event(), Event(), Event()
        copy = fact_retention.detached

        def detach(value, *args):
            if type(value) is dict and value.get("value") == "slow":
                entered.set()
                if not release.wait(2):
                    raise AssertionError("detached hit did not finish")
            return copy(value, *args)

        with patch.object(fact_retention, "detached", detach):
            slow = Thread(target=lambda: memo.read("slow", lambda: self.fail("cache miss")))
            fast = Thread(
                target=lambda: (memo.read("fast", lambda: self.fail("cache miss")), finished.set())
            )
            slow.start()
            try:
                self.assertTrue(entered.wait(1))
                fast.start()
                self.assertTrue(
                    finished.wait(1), "unrelated cache hit was serialized behind copying"
                )
            finally:
                release.set()
                slow.join(2)
                if fast.ident is not None:
                    fast.join(2)

    def test_identical_content_decodes_once_and_returns_detached_records(self):
        from branespace.data_layer.common.transactions.observations import ContentDecodeMemo

        memo, calls = ContentDecodeMemo(), []

        def decode():
            calls.append(True)
            return {"values": ({"name": "original"},)}

        first = memo.read(("bytes", 1), decode)
        first["values"][0]["name"] = "changed"
        second = memo.read(("bytes", 1), decode)
        self.assertEqual(second["values"][0]["name"], "original")
        self.assertEqual(calls, [True])
        memo.read(("bytes", True), decode)
        memo.read(("different bytes", 1), decode)
        self.assertEqual(len(calls), 3)

    def test_failures_and_oversize_values_are_not_retained(self):
        from branespace.data_layer.common.transactions.observations import ContentDecodeMemo

        memo = ContentDecodeMemo(maximum_bytes=1024)
        calls = []

        def decode():
            calls.append(True)
            return "value"

        for _ in range(2):
            memo.read("x" * 2048, decode)
            with self.assertRaises(ValueError):
                memo.read("invalid", lambda: (_ for _ in ()).throw(ValueError()))
        self.assertEqual(calls, [True, True])


class FactRetentionTests(unittest.TestCase):
    def setUp(self):
        identity = CoreStoreIdentity(*(str(uuid4()) for _ in range(3)), "a" * 64)
        self.namespace = FactNamespace(
            CoreHistoryAdmission(identity, identity.history_id),
            CoreStorageRevision(identity, 1, "b" * 64, "a" * 64),
            SchemaManifest("c" * 64, 1, "0001", "fixture", "d" * 64),
        )
        self.value = LocalIdentity(*(str(uuid4()) for _ in range(4)))
        self.owner = SelectedFactRetention()
        self.addCleanup(self.owner.close)

    def scope(self, readonly=True, namespace=None):
        scope = self.owner.scope(namespace or self.namespace, readonly=readonly)
        self.addCleanup(scope.close)
        return scope

    def test_writer_and_unpublished_read_never_fill(self):
        writer = self.scope(False)
        writer.remember("identity", (1,), self.value)
        writer.publish()
        read = self.scope()
        self.assertIsNone(read.known("identity"))
        read.remember("identity", (1,), self.value)
        read.close()
        self.assertIsNone(self.scope().known("identity"))

    def test_read_publish_detaches_and_old_snapshot_cannot_replace_new(self):
        old, new = self.scope(), self.scope()
        old.remember("identity", (1,), self.value)
        new.remember("identity", (2,), self.value)
        new.publish()
        old.publish()
        value = self.scope().known("identity")
        self.assertEqual(value.head, (2,))
        self.assertIsNot(value.value, self.value)
        object.__setattr__(value.value, "principal_id", str(uuid4()))
        self.assertEqual(self.scope().known("identity").value, self.value)

    def test_equal_revision_conflict_and_namespace_changes_fail_or_miss(self):
        first = self.scope()
        first.remember("identity", (1,), self.value)
        first.publish()
        other = self.scope(
            namespace=replace(self.namespace, schema=replace(self.namespace.schema, count=2))
        )
        self.assertIsNone(other.known("identity"))
        conflict = self.scope()
        conflict.remember("identity", (1,), None)
        with self.assertRaises(TransactionScopeError):
            conflict.publish()

    def test_pending_scopes_share_entry_budget_and_release_exactly(self):
        with patch("branespace.data_layer.common.transactions.fact_retention._MAX_ENTRIES", 2):
            first, second, rejected = self.scope(), self.scope(), self.scope()
            first.remember("identity", (1,), self.value)
            second.remember("identity", (2,), self.value)
            rejected.remember("identity", (3,), self.value)
            self.assertIsNone(rejected.known("identity"))
            self.assertEqual(self.owner._pending_count, 2)
            first.close()
            rejected.remember("identity", (3,), self.value)
            self.assertEqual(self.owner._pending_count, 2)
            second.publish()
            self.assertEqual((len(self.owner._entries), self.owner._pending_count), (1, 1))
            rejected.publish()
            self.assertEqual((len(self.owner._entries), self.owner._pending_count), (1, 0))
            self.assertEqual(self.owner._pending_bytes, 0)
            self.assertEqual(self.scope().known("identity").head, (3,))

    def test_pending_bytes_and_failed_publication_release_budget(self):
        first, second = self.scope(), self.scope()
        first.remember("identity", (1,), self.value)
        size = self.owner._pending_bytes
        with patch("branespace.data_layer.common.transactions.fact_retention._MAX_BYTES", size):
            second.remember("identity", (1,), self.value)
            self.assertIsNone(second.known("identity"))
            first.publish()
            second.remember("identity", (1,), self.value)
            self.assertEqual(len(self.owner._entries), 0)
            self.assertEqual(self.owner._pending_bytes, size)
            second.publish()
        conflict = self.scope()
        conflict.remember("identity", (1,), None)
        with self.assertRaises(TransactionScopeError):
            conflict.publish()
        self.assertEqual((self.owner._pending_count, self.owner._pending_bytes), (0, 0))

    def test_interrupted_publication_releases_pending_budget(self):
        scope = self.scope()
        scope.remember("identity", (1,), self.value)
        with (
            patch.object(self.owner, "_publish", side_effect=KeyboardInterrupt),
            self.assertRaises(KeyboardInterrupt),
        ):
            scope.publish()
        self.assertFalse(scope._active)
        self.assertEqual((self.owner._pending_count, self.owner._pending_bytes), (0, 0))
        self.assertIsNone(self.scope().known("identity"))

    def test_inflight_publication_keeps_its_budget_until_cache_transfer(self):
        first = self.scope()
        first.remember("identity", (1,), self.value)
        publishing, attempted = Event(), Event()
        observed, errors = [], []
        publish = self.owner._publish

        def compete():
            try:
                if not publishing.wait(2):
                    raise AssertionError("publication did not start")
                scope = self.owner.scope(self.namespace, readonly=True)
                try:
                    scope.remember("identity", (2,), self.value)
                    observed.append(scope.known("identity"))
                finally:
                    scope.close()
            except BaseException as error:
                errors.append(error)
            finally:
                attempted.set()

        def paused(*args):
            publishing.set()
            self.assertTrue(attempted.wait(2), "competing reader did not finish")
            return publish(*args)

        worker = Thread(target=compete)
        with (
            patch("branespace.data_layer.common.transactions.fact_retention._MAX_ENTRIES", 1),
            patch.object(self.owner, "_publish", side_effect=paused),
        ):
            worker.start()
            try:
                first.publish()
            finally:
                publishing.set()
                worker.join(2)
        self.assertFalse(worker.is_alive())
        self.assertEqual(errors, [])
        self.assertEqual(observed, [None], "in-flight candidate was outside the owner budget")
        self.assertEqual(self.scope().known("identity").head, (1,))
        self.assertEqual((self.owner._pending_count, self.owner._pending_bytes), (0, 0))

    def test_detached_dependency_sets_are_accounted_for_without_mutable_aliases(self):
        from branespace.data_layer.common.transactions.observations import detached, retained_size

        original = {
            "dependencies": frozenset({("profile", "one"), ("plugin", "two")}),
            "payload": {"value": "original"},
        }
        copy = detached(original)
        self.assertEqual(copy, original)
        copy["payload"]["value"] = "mutated"
        self.assertEqual(original["payload"]["value"], "original")
        self.assertGreater(retained_size(original["dependencies"]), retained_size(frozenset()))

    def test_close_fences_reads_and_drops_late_fills(self):
        scope = self.scope()
        scope.remember("identity", (1,), self.value)
        self.owner.close()
        with self.assertRaises(TransactionScopeError):
            scope.known("identity")
        scope.publish()
        with self.assertRaises(TransactionScopeError):
            self.scope()


class SettingsFactRetentionTests(unittest.TestCase):
    """Real selected SQLite settings reads, including an independent writer."""

    def setUp(self):
        import tempfile
        from pathlib import Path

        from branespace.data_layer.sqlite.runtime.initialization import SQLiteCoreStorageBootstrap
        from branespace.data_layer.sqlite.runtime.provider import compose_core_storage
        from branespace.plugin_api.infrastructure.core_storage_v1 import CoreStorageContext

        self.path = Path(self.enterContext(tempfile.TemporaryDirectory())) / "core.sqlite3"
        identity = CoreStoreIdentity(*(str(uuid4()) for _ in range(3)), "a" * 64)
        SQLiteCoreStorageBootstrap(self.path).initialize(identity)
        self.history = CoreHistoryAdmission(identity, identity.history_id)
        revision = CoreStorageRevision(identity, 1, "b" * 64, "a" * 64)
        self.services = compose_core_storage(CoreStorageContext(revision, self.path, None))
        self.other = compose_core_storage(CoreStorageContext(revision, self.path, None))
        self.addCleanup(self.services.close)
        self.addCleanup(self.other.close)
        self.plugin = "example.settings"

    def write(self, value, *, plugin=None, services=None):
        with (services or self.other).configuration.session() as session, session.transaction():
            self.upsert(session, value, plugin=plugin)

    def upsert(self, session, value, *, plugin=None):
        session.settings.upsert(
            plugin_id=plugin or self.plugin,
            plugin_version="1.0.0",
            manifest_digest="sha256:" + "a" * 64,
            revision=str(uuid4()),
            settings={"value": value},
        )

    def read(self, *, plugin=None, configuration=False):
        provider = self.services.configuration if configuration else self.services.conversations
        with provider.session(readonly=True) as session:
            # The ordinary one-call getter must establish its own coherent snapshot.
            return session.settings.get(plugin_id=plugin or self.plugin)

    def payload_counter(self):
        from unittest.mock import patch

        from branespace.data_layer.sqlite.extensions.plugin_settings.store import (
            SQLitePluginSettingsStore,
        )

        original = SQLitePluginSettingsStore._read
        return patch.object(SQLitePluginSettingsStore, "_read", autospec=True, side_effect=original)

    def test_warm_read_shares_all_facets_and_independent_writer_refreshes_exact_key(self):
        self.write("first")
        with self.payload_counter() as payload:
            first = self.read()
            self.assertEqual(payload.call_count, 1)
            self.assertEqual(self.read(configuration=True), first)
            self.write("other", plugin="example.other")
            self.assertEqual(self.read(), first)
            self.assertEqual(payload.call_count, 1)
            self.write("second")
            self.assertEqual(self.read().settings["value"], "second")
            self.assertEqual(payload.call_count, 2)

    def test_identical_reads_share_one_head_in_same_snapshot_but_new_snapshot_checks(self):
        from unittest.mock import patch

        from branespace.data_layer.sqlite.extensions.plugin_settings.store import (
            SQLitePluginSettingsStore,
        )

        self.write("first")
        original = SQLitePluginSettingsStore._head
        with (
            patch.object(
                SQLitePluginSettingsStore, "_head", autospec=True, side_effect=original
            ) as head,
            self.services.conversations.phase_session(
                readonly=True, expected_history=self.history
            ) as owner,
        ):
            with owner.admitted_read() as (session, _):
                first = session.settings.get(plugin_id=self.plugin)
                self.assertEqual(session.settings.get(plugin_id=self.plugin), first)
                self.assertEqual(head.call_count, 1)
            with owner.admitted_read() as (session, _):
                self.assertEqual(session.settings.get(plugin_id=self.plugin), first)
                self.assertEqual(head.call_count, 2)

    def test_absence_delete_recreate_and_physical_key_move_refresh(self):
        self.assertIsNone(self.read())
        self.write("first")
        self.assertEqual(self.read().settings["value"], "first")
        with self.other.configuration.session() as session, session.transaction():
            session._connection.execute("DELETE FROM settings WHERE scope_id=?", (self.plugin,))
        self.assertIsNone(self.read())
        self.write("second")
        self.assertEqual(self.read().settings["value"], "second")
        self.assertIsNone(self.read(plugin="example.moved"))
        with self.other.configuration.session() as session, session.transaction():
            session._connection.execute(
                "UPDATE settings SET scope_id=? WHERE scope_id=?", ("example.moved", self.plugin)
            )
        self.assertIsNone(self.read())
        self.assertEqual(self.read(plugin="example.moved").settings["value"], "second")

    def test_old_snapshot_late_fill_cannot_replace_new_committed_settings(self):
        self.write("first")
        with self.services.conversations.session(readonly=True) as old:
            with old.read_snapshot():
                first = old.settings.get(plugin_id=self.plugin)
            # Its snapshot ended, but its candidate cannot publish until lease close.
            self.write("second")
            self.assertEqual(self.read().settings["value"], "second")
            self.assertEqual(first.settings["value"], "first")
        with self.payload_counter() as payload:
            self.assertEqual(self.read().settings["value"], "second")
            self.assertEqual(payload.call_count, 0)

    def test_rollback_and_savepoint_reads_never_publish_uncommitted_value(self):
        self.write("first")
        with self.payload_counter() as payload:
            first = self.read()
            with (
                self.assertRaisesRegex(RuntimeError, "rollback"),
                self.services.configuration.session() as session,
                session.transaction(),
            ):
                self.upsert(session, "uncommitted")
                self.assertEqual(
                    session.settings.get(plugin_id=self.plugin).settings["value"], "uncommitted"
                )
                raise RuntimeError("rollback")
            self.assertEqual(self.read(), first)
            self.assertEqual(payload.call_count, 2)
            with self.services.configuration.session() as session, session.transaction():
                session._connection.execute("SAVEPOINT settings_probe")
                self.upsert(session, "temporary")
                self.assertEqual(
                    session.settings.get(plugin_id=self.plugin).settings["value"], "temporary"
                )
                session._connection.execute("ROLLBACK TO settings_probe")
                session._connection.execute("RELEASE settings_probe")
                self.assertEqual(session.settings.get(plugin_id=self.plugin), first)
            self.assertEqual(self.read(), first)

    def test_failed_read_close_cannot_warm_even_when_caller_catches_it(self):
        from contextlib import contextmanager
        from unittest.mock import patch

        self.write("first")
        with self.payload_counter() as payload:
            with self.services.conversations.session(readonly=True) as session:
                original = session.read_snapshot

                @contextmanager
                def failed_close():
                    with original():
                        yield
                    raise RuntimeError("snapshot cleanup failed")

                with (
                    patch.object(session, "read_snapshot", failed_close),
                    self.assertRaisesRegex(RuntimeError, "snapshot cleanup"),
                ):
                    session.settings.get(plugin_id=self.plugin)
            self.read()
            self.assertEqual(payload.call_count, 2)

    def test_runtime_cannot_mutate_heads_and_missing_head_never_reuses_value(self):
        import sqlite3
        from contextlib import closing

        self.write("first")
        self.read()
        with self.other.configuration.session() as session, session.transaction():
            for sql in (
                "DELETE FROM settings_fact_state",
                "UPDATE settings_fact_state SET revision=0",
                "INSERT INTO settings_fact_state VALUES ('x','x','x',1)",
            ):
                with self.subTest(sql=sql), self.assertRaises(sqlite3.DatabaseError):
                    session._connection.execute(sql)
        # Deliberate operator corruption is detectable while the source row exists.
        with closing(sqlite3.connect(self.path, isolation_level=None)) as operator:
            operator.execute("DELETE FROM settings_fact_state WHERE scope_id=?", (self.plugin,))
        with self.assertRaisesRegex(ValueError, "protected revision"):
            self.read()
        from branespace.kernel.ports.extensions.configuration import PluginConfigurationStorageError

        with self.assertRaises(PluginConfigurationStorageError):
            self.write("must fail")

    def test_bare_warm_get_revalidates_history_after_entry_admission(self):
        from contextlib import closing
        from unittest.mock import patch

        from branespace.data_layer.sqlite.database.manager import connect_existing_database
        from branespace.data_layer.sqlite.runtime.history import SQLiteHistoryStore
        from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
        from branespace.kernel.domain.substrate.storage import (
            CoreAnchorEnrollment,
            CoreStorageUnavailable,
        )

        self.write("first")
        self.read()
        with self.services.conversations.session(readonly=True) as session:
            with closing(connect_existing_database(self.path)) as operator:
                transactions = SQLiteUnitOfWork(operator)
                with transactions.transaction() as scope:
                    SQLiteHistoryStore(operator, transactions).enroll_anchor(
                        CoreAnchorEnrollment(self.history.identity, str(uuid4()), "d" * 64),
                        scope=scope,
                    )
            with (
                patch.object(
                    session.settings, "_head", side_effect=AssertionError("read stale head")
                ),
                self.assertRaises(CoreStorageUnavailable),
            ):
                session.settings.get(plugin_id=self.plugin)

    def test_forward_migration_backfills_and_tombstones_increase_without_reset(self):
        import sqlite3
        from contextlib import closing
        from pathlib import Path

        migration = Path(
            "branespace/data_layer/sqlite/migrations/substrate/0027_settings_fact_state.sql"
        ).read_text()
        with closing(sqlite3.connect(":memory:", isolation_level=None)) as database:
            database.executescript(
                "CREATE TABLE settings(scope_type TEXT,scope_id TEXT,key TEXT,value_json TEXT,"
                "PRIMARY KEY(scope_type,scope_id,key));"
                "INSERT INTO settings VALUES('plugin','example.settings','key','first');"
            )
            database.executescript(migration)

            def head():
                return database.execute("SELECT revision FROM settings_fact_state").fetchone()[0]

            self.assertEqual(head(), 0)
            database.execute("DELETE FROM settings")
            deleted = head()
            database.execute(
                "INSERT INTO settings VALUES('plugin','example.settings','key','second')"
            )
            self.assertGreater(head(), deleted)
            database.execute("UPDATE settings_fact_state SET revision=9223372036854775807")
            with self.assertRaises(sqlite3.IntegrityError):
                database.execute("UPDATE settings SET value_json='overflow'")
            self.assertEqual(
                database.execute("SELECT value_json FROM settings").fetchone()[0], "second"
            )


class EventRetentionTests(unittest.TestCase):
    setUp = FactRetentionTests.setUp
    scope = FactRetentionTests.scope

    def reader(self, prefix, *, readonly=True, namespace=None):
        namespace = namespace or self.namespace
        facts = self.scope(readonly, namespace)
        connection = object()
        transactions = SimpleNamespace(
            _connection=connection, _scope=None, _read_token=(object(),), _storage_phase=None
        )

        class Store:
            _connection, _transactions = connection, transactions

            def __init__(self):
                self.reads, self.rows = [], {}

            @retain_event_read
            def get_event(self, event_id):
                self.reads.append(event_id)
                return self.rows.get(event_id)

        store = Store()
        session = SimpleNamespace(
            transactions=transactions,
            _connection=connection,
            _fact_retention_scope=facts,
            events=store,
            _require_read_participants=lambda: None,
        )
        transactions._event_fact_session = session
        observation = CurrentStorageObservation(
            namespace.history,
            namespace.revision,
            ProfilePreparationChangeCursor(
                namespace.history.identity.store_id,
                namespace.history.history_id,
                prefix,
                None,
                None,
                None,
            ),
        )
        remember_event_prefix(transactions, observation)
        return store, facts, observation

    def event(self, sequence=1):
        return CanonicalEvent(
            sequence,
            str(uuid4()),
            "fixture.test",
            None,
            "fixture.test",
            {"nested": {"value": "original"}},
            "2026-11-02T00:00:00Z",
        )

    def test_newer_retained_event_cannot_leak_into_an_older_snapshot(self):
        event = self.event(2)
        old, _, _ = self.reader(1)
        newer, scope, _ = self.reader(2)
        newer.rows[event.id] = event
        self.assertEqual(newer.get_event(event.id), event)
        scope.publish()
        self.assertIsNone(old.get_event(event.id))
        self.assertEqual(old.reads, [event.id])

    def test_committed_writer_event_publishes_but_new_append_does_not(self):
        committed, appended = self.event(), self.event(2)
        writer, scope, observation = self.reader(1, readonly=False)
        writer.rows.update({committed.id: committed, appended.id: appended})
        self.assertEqual(writer.get_event(committed.id), committed)
        self.assertEqual(writer.get_event(appended.id), appended)
        # Repeated admission inside the writer must not bless its own appends.
        remember_event_prefix(
            writer._transactions,
            replace(observation, cursor=replace(observation.cursor, sequence=2)),
        )
        self.assertEqual(writer.get_event(appended.id), appended)
        scope.publish()
        next_reader, _, _ = self.reader(2)
        self.assertEqual(next_reader.get_event(committed.id), committed)
        self.assertIsNone(next_reader.get_event(appended.id))
        self.assertEqual(next_reader.reads, [appended.id])

    def test_history_and_schema_namespaces_do_not_share_events(self):
        event = self.event()
        first, scope, _ = self.reader(1)
        first.rows[event.id] = event
        first.get_event(event.id)
        scope.publish()
        for namespace in (
            replace(
                self.namespace,
                history=replace(
                    self.namespace.history,
                    history_id=str(uuid4()),
                    transition_event_id=str(uuid4()),
                    transition_sequence=1,
                    transition_digest="f" * 64,
                    cutover_iat=1,
                    anchor_id=str(uuid4()),
                    anchor_digest="a" * 64,
                ),
            ),
            replace(self.namespace, schema=replace(self.namespace.schema, digest="e" * 64)),
        ):
            with self.subTest(namespace=namespace):
                other, _, _ = self.reader(1, namespace=namespace)
                self.assertIsNone(other.get_event(event.id))
                self.assertEqual(other.reads, [event.id])

    def test_failed_cleanup_stale_scope_and_foreign_connection_do_not_serve_events(self):
        event = self.event()
        first, scope, _ = self.reader(1)
        first.rows[event.id] = event
        first.get_event(event.id)
        scope.close()  # Failed native cleanup discards pending candidates.
        with self.assertRaises(TransactionScopeError):
            first.get_event(event.id)
        next_reader, _, _ = self.reader(1)
        self.assertIsNone(next_reader.get_event(event.id))
        next_reader._connection = object()
        with self.assertRaises(TransactionScopeError):
            next_reader.get_event(event.id)

    def test_event_identity_conflicts_fail_even_when_sequence_increases(self):
        first = self.event()
        scope = self.scope()
        key = EventFactKey(first.id)
        scope.remember(key, (1,), first)
        scope.publish()
        later = self.scope()
        later.remember(key, (2,), replace(first, sequence=2))
        with self.assertRaises(TransactionScopeError):
            later.publish()

    def test_late_admission_in_a_bare_writer_cannot_certify_its_own_appends(self):
        event = self.event()
        store, scope, observation = self.reader(1, readonly=False)
        store._transactions._read_token = None
        store._transactions._scope = object()
        remember_event_prefix(store._transactions, observation)
        store.rows[event.id] = event
        self.assertEqual(store.get_event(event.id), event)
        scope.publish()
        next_reader, _, _ = self.reader(1)
        self.assertIsNone(next_reader.get_event(event.id))


class WriterPublicationTests(unittest.TestCase):
    def test_only_the_current_native_refusal_can_withdraw_a_pending_writer(self):
        changes = LocalStorageChanges()
        manager = SimpleNamespace(_connection=object(), _local_changes=changes)
        discards = []
        changes.subscribe_prompt_invalidation(discards.append)
        refusal = TransactionAdmissionBusy("contended")

        @publishes_storage_changes
        @contextmanager
        def transaction(owner, *, defer_unstarted, attested, enter=False):
            if attested:
                owner._unstarted_refusal = refusal
            if enter:
                yield SimpleNamespace(outcome="rolled_back")
            raise refusal

        before = changes.capture(())
        with (
            self.assertRaises(TransactionAdmissionBusy),
            transaction(manager, defer_unstarted=True, attested=True),
        ):
            self.fail("Refused admission entered its body")
        self.assertFalse(discards)
        self.assertTrue(changes.current(before))
        self.assertFalse(changes.current(before, publishing=True))
        self.assertEqual(changes.sequence, 0)
        for deferred, attested, enter in (
            (True, False, False),
            (False, True, False),
            (True, True, True),
        ):
            with self.subTest(deferred=deferred, attested=attested, enter=enter):
                discards.clear()
                with (
                    self.assertRaises(TransactionAdmissionBusy),
                    transaction(manager, defer_unstarted=deferred, attested=attested, enter=enter),
                ):
                    self.assertTrue(enter)
                self.assertEqual(discards, [frozenset({"history", "catalog", "authorization"})])
