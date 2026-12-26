"""Real committed-prefix/currentness observations on both admitted proof adapters."""

import json
import os
import shutil
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import replace
from pathlib import Path
from threading import Event
from unittest.mock import patch
from uuid import uuid4

from branespace.app.runtime.storage.selection import initialize_selected_core, select_core_storage
from branespace.kernel.domain.extensions.plugin_settings import (
    PLUGIN_SETTINGS_EVENT_SOURCE,
    PLUGIN_SETTINGS_REPLACED_EVENT_TYPE,
)
from branespace.kernel.domain.extensions.plugins import (
    PLUGIN_ACTIVATION_SUCCEEDED_EVENT_TYPE,
    PLUGIN_DISABLED_EVENT_TYPE,
    PLUGIN_EVENT_SOURCE,
)
from branespace.kernel.domain.extensions.preparation_changes import (
    ProfilePreparationChangesUnavailable,
)
from branespace.kernel.domain.substrate.json_values import to_json_compatible
from branespace.kernel.domain.substrate.storage import (
    CORE_PROVIDER_ADMITTED_EVENT,
    CORE_STORE_EVENT_SOURCE,
    CoreHistoryAdmission,
    CoreStorageRevision,
    CoreStorageUnavailable,
    CoreStoreIdentity,
)
from branespace.kernel.ports.agents.conversation_storage import ConversationStorageError
from branespace.kernel.ports.extensions.configuration import PluginConfigurationStorageError
from branespace.kernel.ports.substrate.transactions import TransactionScopeError
from tests.integration.substrate.persistence.test_plugin_configuration_adapters import (
    PreparationFrontierContract,
)


class PreparationChangesContract(PreparationFrontierContract):
    def activation(self, *, plugin="ai.fixture.history", **changes):
        payload = {
            "plugin_id": plugin,
            "version": "0.1.0",
            "manifest_path": "/synthetic/plugin.json",
            "manifest_digest": "sha256:" + "1" * 64,
            "runtime_artifact_revision": "sha256:" + "a" * 64,
            "provider_runtime_artifacts": [],
            **changes,
        }
        with self.provider.session() as session, session.transaction():
            return session.events.append(
                event_type=PLUGIN_ACTIVATION_SUCCEEDED_EVENT_TYPE,
                source=PLUGIN_EVENT_SOURCE,
                actor_id="synthetic.operator",
                payload=payload,
            )

    def raw_activation(self, payload):
        """Corrupt canonical fixture evidence without passing the publication validator."""
        with self.provider.session() as session, session.transaction():
            placeholder = (
                "%s"
                if type(session).__module__.startswith("branespace.data_layer.postgresql")
                else "?"
            )
            session._connection.execute(
                "INSERT INTO events (id, event_type, actor_id, source, payload_json) VALUES ("
                + ", ".join([placeholder] * 5)
                + ")",
                (
                    str(uuid4()),
                    PLUGIN_ACTIVATION_SUCCEEDED_EVENT_TYPE,
                    "synthetic.operator",
                    PLUGIN_EVENT_SOURCE,
                    payload,
                ),
            )
            # Keep admission's latest-event witness valid while corrupting history.
            session.events.append(
                event_type="fixture.raw_tail", source="fixture", actor_id=None, payload={}
            )

    def history_selectors(self, *, plugin="ai.fixture.history", limit=4097):
        return dict(
            event_types=(PLUGIN_ACTIVATION_SUCCEEDED_EVENT_TYPE,),
            event_source=PLUGIN_EVENT_SOURCE,
            plugin_id=plugin,
            current_manifest_digest="sha256:" + "2" * 64,
            limit=limit,
            include_scoped=True,
            current_fallback_runtime_artifact_revision="sha256:" + "b" * 64,
        )

    def test_runtime_history_deduplicates_before_bound_and_observes_later_provenance(self):
        first = self.activation()
        self.activation()
        self.activation(
            manifest_digest="sha256:" + "2" * 64,
            runtime_artifact_revision="sha256:" + "b" * 64,
        )
        reader = self.reader()
        cursor = reader.read().cursor
        self.assertEqual(
            reader.read_runtime_history(cursor=cursor, **self.history_selectors()), (first,)
        )
        later = self.activation(
            manifest_digest="sha256:" + "3" * 64,
            runtime_artifact_revision="sha256:" + "c" * 64,
        )
        self.assertEqual(
            reader.read_runtime_history(cursor=cursor, **self.history_selectors()), (first, later)
        )
        self.assertEqual(
            reader.read_runtime_history(cursor=cursor, **self.history_selectors(limit=1)), (first,)
        )

    def test_runtime_history_rejects_malformed_witness_beyond_the_candidate_bound(self):
        for index, changes in enumerate(
            (
                {"runtime_artifact_revision": 7},
                {"runtime_artifact_revision": "invalid"},
                {"manifest_digest": None},
                {"provider_runtime_artifacts": {}},
            )
        ):
            plugin = f"ai.fixture.malformed{index}"
            self.activation(plugin=plugin)
            bad = self.activation(plugin=plugin)
            self.raw_activation(json.dumps(to_json_compatible(dict(bad.payload, **changes))))
            reader = self.reader()
            cursor = reader.read().cursor
            with (
                self.subTest(changes=changes),
                self.assertRaises(ProfilePreparationChangesUnavailable),
            ):
                reader.read_runtime_history(
                    cursor=cursor, **self.history_selectors(plugin=plugin, limit=1)
                )

    def test_runtime_history_rejects_duplicate_plugin_keys_in_either_order(self):
        for index, last_selected in enumerate((False, True)):
            plugin = f"ai.fixture.duplicate{index}"
            self.activation(plugin=plugin)
            bad = self.activation(plugin=plugin)
            first, last = (
                ("ai.fixture.other", plugin) if last_selected else (plugin, "ai.fixture.other")
            )
            payload = (
                json.dumps(to_json_compatible(dict(bad.payload, plugin_id=first)))[:-1]
                + ',"plugin_id":'
                + json.dumps(last)
                + "}"
            )
            self.raw_activation(payload)
            reader = self.reader()
            cursor = reader.read().cursor
            with (
                self.subTest(last_selected=last_selected),
                self.assertRaises(ProfilePreparationChangesUnavailable),
            ):
                reader.read_runtime_history(cursor=cursor, **self.history_selectors(plugin=plugin))

    def test_runtime_history_requires_exact_current_fallback_and_retains_scoped_evidence(self):
        first = self.activation()
        current = self.activation(
            manifest_digest="sha256:" + "2" * 64,
            runtime_artifact_revision="sha256:" + "b" * 64,
        )
        reader = self.reader()
        cursor = reader.read().cursor
        for fallback in (None, "sha256:" + "f" * 64):
            values = dict(
                self.history_selectors(), current_fallback_runtime_artifact_revision=fallback
            )
            with (
                self.subTest(fallback=fallback),
                self.assertRaises(ProfilePreparationChangesUnavailable),
            ):
                reader.read_runtime_history(cursor=cursor, **values)
        self.assertEqual(
            reader.read_runtime_history(cursor=cursor, **self.history_selectors()), (first,)
        )
        scoped = self.activation(
            manifest_digest=current.payload["manifest_digest"],
            runtime_artifact_revision=current.payload["runtime_artifact_revision"],
            provider_runtime_artifacts=[
                {
                    "provider_id": "fixture",
                    "capability_name": "model.embed",
                    "artifact_paths": ["runtime.py"],
                }
            ],
        )
        self.assertEqual(
            reader.read_runtime_history(cursor=cursor, **self.history_selectors()), (first, scoped)
        )

    def test_runtime_history_rejects_foreign_history_closed_reader_and_invalid_bounds(self):
        self.activation()
        reader = self.reader()
        cursor = reader.read().cursor
        for field in ("store_id", "history_id"):
            with self.subTest(field=field), self.assertRaises(ProfilePreparationChangesUnavailable):
                reader.read_runtime_history(
                    cursor=replace(cursor, **{field: str(uuid4())}), **self.history_selectors()
                )
        for limit in (True, 0, 4098):
            with self.subTest(limit=limit), self.assertRaises(ProfilePreparationChangesUnavailable):
                reader.read_runtime_history(cursor=cursor, **self.history_selectors(limit=limit))
        reader.close()
        with self.assertRaises(ProfilePreparationChangesUnavailable):
            reader.read_runtime_history(cursor=cursor, **self.history_selectors())

    def append(self, session, plugin="ai.fixture.plugin"):
        session.events.append(
            event_type=PLUGIN_SETTINGS_REPLACED_EVENT_TYPE,
            source=PLUGIN_SETTINGS_EVENT_SOURCE,
            actor_id="local.node.operator",
            payload={"plugin_id": plugin},
        )

    def reader(self):
        reader = self.provider.preparation_reader()
        self.addCleanup(reader.close)
        return reader

    def test_cursor_names_canonical_store_and_history_without_transport_coordinates(self):
        reader = self.reader()
        cursor = reader.read().cursor
        self.assertEqual((cursor.store_id, cursor.history_id), self.identity)
        for field in ("database_path", "database_device", "database_inode"):
            self.assertFalse(hasattr(cursor, field))
        with self.provider.session(readonly=True) as session:
            with self.assertRaises(ProfilePreparationChangesUnavailable):
                session.preparation_changes.read()
            with session.read_snapshot():
                self.assertEqual(session.preparation_changes.read().cursor, cursor)
        reader.close()
        with self.assertRaises(ProfilePreparationChangesUnavailable):
            reader.read(cursor=cursor)

    def test_store_or_history_mismatch_invalidates_even_the_identical_event_head(self):
        reader = self.reader()
        cursor = reader.read().cursor
        for field in ("store_id", "history_id"):
            changed = reader.read(cursor=replace(cursor, **{field: str(uuid4())}))
            self.assertTrue(changed.invalidate_all)
            self.assertEqual(changed.reason, "database_changed")
            self.assertEqual(changed.cursor, cursor)

    def test_caller_write_transaction_cannot_publish_an_uncommitted_cursor(self):
        with self.provider.session() as session, session.transaction():
            self.append(session)
            with self.assertRaises(ProfilePreparationChangesUnavailable):
                session.preparation_changes.read()

    def test_runtime_fence_is_scope_owned_and_rejects_uncommitted_runtime_change(self):
        cursor = self.reader().read().cursor
        with self.provider.session() as session:
            with session.transaction() as scope:
                self.assertIsNone(
                    session.preparation_changes.require_runtime_current(cursor, scope=scope)
                )
                with (
                    self.provider.session(readonly=True) as foreign,
                    self.assertRaises(ProfilePreparationChangesUnavailable),
                ):
                    foreign.preparation_changes.require_runtime_current(cursor, scope=scope)
                self.append(session)
                self.assertIsNone(
                    session.preparation_changes.require_runtime_current(cursor, scope=scope)
                )
                session.events.append(
                    event_type=PLUGIN_DISABLED_EVENT_TYPE,
                    source=PLUGIN_EVENT_SOURCE,
                    actor_id="local.node.operator",
                    payload={"plugin_id": "ai.fixture.plugin"},
                )
                with self.assertRaises(ProfilePreparationChangesUnavailable):
                    session.preparation_changes.require_runtime_current(cursor, scope=scope)
            with self.assertRaises(ProfilePreparationChangesUnavailable):
                session.preparation_changes.require_runtime_current(cursor, scope=scope)
            with (
                session.transaction() as next_scope,
                self.assertRaises(ProfilePreparationChangesUnavailable),
            ):
                session.preparation_changes.require_runtime_current(cursor, scope=next_scope)
        with self.provider.session(readonly=True) as session:
            with session.read_snapshot():
                self.assertGreater(session.preparation_changes.read().cursor.sequence, 0)
            with self.assertRaises(ProfilePreparationChangesUnavailable):
                session.preparation_changes.read()

    def test_one_snapshot_does_not_mix_namespace_frontier_and_concurrent_publication(self):
        written = Event()

        def publish():
            with self.provider.session() as writer, writer.transaction():
                self.append(writer)
                written.set()

        with ThreadPoolExecutor(max_workers=1) as executor:
            with self.provider.session(readonly=True) as reader, reader.read_snapshot():
                before = reader.preparation_changes.read().cursor
                pending = executor.submit(publish)
                self.assertTrue(written.wait(timeout=5))
                observed = reader.preparation_changes.read(cursor=before)
                self.assertEqual(observed.cursor, before)
                self.assertEqual(observed.changed_keys, frozenset())
            pending.result(timeout=5)
        changed = self.reader().read(cursor=before)
        self.assertFalse(changed.invalidate_all)
        self.assertEqual(changed.changed_keys, frozenset({("plugin", "ai.fixture.plugin")}))
        self.assertGreater(changed.cursor.sequence, before.sequence)

    def test_rollback_and_unrelated_runtime_filter_do_not_invalidate_configuration(self):
        reader = self.reader()
        before = reader.read().cursor
        with (
            self.assertRaisesRegex(RuntimeError, "abort"),
            self.provider.session() as session,
            session.transaction(),
        ):
            self.append(session)
            raise RuntimeError("abort")
        self.assertEqual(reader.read(cursor=before).cursor, before)
        with self.provider.session() as session, session.transaction():
            self.append(session)
        runtime = reader.read(cursor=before, runtime_only=True)
        self.assertFalse(runtime.invalidate_all)
        self.assertEqual(runtime.changed_keys, frozenset())
        self.assertGreater(runtime.cursor.sequence, before.sequence)

    def test_bounded_configuration_overflow_rebuilds_from_current_prefix(self):
        reader = self.reader()
        cursor = reader.read().cursor
        with self.provider.session() as session, session.transaction():
            for index in range(3):
                self.append(session, f"ai.fixture.p{index}")
        changed = reader.read(cursor=cursor, max_events=2)
        self.assertTrue(changed.invalidate_all)
        self.assertEqual(changed.reason, "configuration_batch_overflow")
        stable = reader.read(cursor=changed.cursor, max_events=2)
        self.assertFalse(stable.invalidate_all)


class SQLitePreparationChangesTests(PreparationChangesContract, unittest.TestCase):
    def setUp(self):
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory())) / "home"
        initialize_selected_core(self.home)
        selected = select_core_storage(self.home)
        self.addCleanup(selected.close)
        self.provider = selected.plugin_configuration_storage()
        self.identity = (selected.binding.store_id, selected.binding.history_id)


@unittest.skipUnless(
    os.environ.get("BRANESPACE_TEST_POSTGRES_ENV")
    and os.environ.get("BRANESPACE_TEST_POSTGRES_PORT"),
    "disposable PostgreSQL not supplied",
)
class PostgreSQLPreparationChangesTests(PreparationChangesContract, unittest.TestCase):
    def pin_selection(self):
        from branespace.data_layer.postgresql.agents.composition.provider import (
            PostgreSQLConversationProofProvider,
        )
        from branespace.data_layer.postgresql.database.connection import open_connection
        from branespace.data_layer.postgresql.database.schema import inspect_core_identity

        with open_connection(self.provider.destination) as connection:
            identity = inspect_core_identity(connection, expected_store_id=self.identity[0])
        revision = CoreStorageRevision(identity, 1, "c" * 64, identity.bootstrap_digest)
        self.provider = replace(self.provider, expected_revision=revision)
        return PostgreSQLConversationProofProvider(
            self.provider.destination, self.identity[0], expected_revision=revision
        )

    def test_selected_admission_reads_changed_package_on_each_new_operation(self):
        from branespace.data_layer.postgresql.database import migrations

        conversation = self.pin_selection()
        reader = self.reader()
        cursor = reader.read().cursor
        package = Path(self.enterContext(tempfile.TemporaryDirectory())) / "migrations"
        shutil.copytree(
            migrations.resources.files("branespace.data_layer.postgresql.migrations"), package
        )
        existing = next((package / "substrate").glob("*.sql"))
        original = existing.read_text()
        pending = package / "substrate/9999_fixture.sql"
        with patch.object(migrations.resources, "files", return_value=package):
            for kind in ("changed checksum", "pending migration"):
                with self.subTest(kind=kind):
                    if kind == "changed checksum":
                        existing.write_text(original + "\n-- changed packaged bytes\n")
                    else:
                        pending.write_text("CREATE TABLE forbidden_implicit_upgrade (value TEXT);")
                    try:
                        for provider, error in (
                            (conversation, ConversationStorageError),
                            (self.provider, PluginConfigurationStorageError),
                        ):
                            with self.assertRaises(error), provider.session(readonly=True):
                                self.fail("Changed package was admitted.")
                        with self.assertRaises(ProfilePreparationChangesUnavailable):
                            reader.read(cursor=cursor)
                    finally:
                        existing.write_text(original)
                        pending.unlink(missing_ok=True)
                    self.assertEqual(reader.read(cursor=cursor).cursor, cursor)
                    with conversation.session(readonly=True) as session, session.read_snapshot():
                        self.assertEqual(session.preparation_changes.read().cursor, cursor)

    def test_new_provider_admission_invalidates_warm_readers_and_previous_selection(self):
        from branespace.data_layer.postgresql.database.migrations import manifest_digest

        conversation = self.pin_selection()
        before = self.provider.expected_revision
        after = replace(before, revision=2, artifact_digest="d" * 64, binding_digest="e" * 64)
        reader = self.reader()
        cursor = reader.read().cursor
        held = self.enterContext(conversation.session(readonly=True))
        with held.read_snapshot():
            self.assertEqual(held.preparation_changes.read().cursor, cursor)
        # The fixture's operator publishes a canonical admission independently
        # of the runtime selection that must become stale.
        with (
            replace(conversation, expected_revision=None).session() as operator,
            operator.transaction(),
        ):
            operator.events.append(
                event_type=CORE_PROVIDER_ADMITTED_EVENT,
                source=CORE_STORE_EVENT_SOURCE,
                actor_id="local.node.operator",
                payload={
                    **after.to_payload(),
                    "previous_binding_digest": before.binding_digest,
                    "migration_digest": manifest_digest(),
                },
            )
        with self.assertRaises(ProfilePreparationChangesUnavailable):
            reader.read(cursor=cursor)
        with self.assertRaises(ProfilePreparationChangesUnavailable), held.read_snapshot():
            held.preparation_changes.read()
        with self.assertRaises(CoreStorageUnavailable), conversation.session(readonly=True):
            self.fail("Previous provider revision was admitted.")
        with (
            self.assertRaises(PluginConfigurationStorageError),
            self.provider.session(readonly=True),
        ):
            self.fail("Previous configuration revision was admitted.")
        self.provider = replace(self.provider, expected_revision=after)
        advanced = self.reader().read().cursor
        self.assertGreater(advanced.sequence, cursor.sequence)
        with (
            replace(conversation, expected_revision=after).session(readonly=True) as session,
            session.read_snapshot(),
        ):
            self.assertEqual(session.preparation_changes.read().cursor, advanced)

    def test_selected_admission_rejects_foreign_store_revision_and_history(self):
        conversation = self.pin_selection()
        revision = self.provider.expected_revision
        identity = replace(revision.identity, initialization_id=str(uuid4()))
        cursor = self.reader().read().cursor
        for changes, conversation_error in (
            ({"expected_store_id": str(uuid4())}, ConversationStorageError),
            ({"expected_revision": replace(revision, identity=identity)}, CoreStorageUnavailable),
            (
                {"expected_history": CoreHistoryAdmission(identity, identity.history_id)},
                CoreStorageUnavailable,
            ),
        ):
            with self.subTest(changes=tuple(changes)):
                for provider, error in (
                    (conversation, conversation_error),
                    (self.provider, PluginConfigurationStorageError),
                ):
                    with self.assertRaises(error), replace(provider, **changes).session():
                        self.fail("Mismatched admission yielded a session.")
                reader = replace(self.provider, **changes).preparation_reader()
                self.addCleanup(reader.close)
                with self.assertRaises(ProfilePreparationChangesUnavailable):
                    reader.read(cursor=cursor)
        self.assertEqual(self.reader().read().cursor, cursor)

    def test_selected_runtime_fence_retains_exact_scope_and_uncommitted_change_checks(self):
        self.pin_selection()
        self.test_runtime_fence_is_scope_owned_and_rejects_uncommitted_runtime_change()

    def test_selected_snapshot_retains_one_frontier_during_concurrent_publication(self):
        self.pin_selection()
        self.test_one_snapshot_does_not_mix_namespace_frontier_and_concurrent_publication()

    @contextmanager
    def observed_connections(self):
        from branespace.data_layer.postgresql.extensions import preparation_changes as changes

        original, opened = changes.open_connection, []

        @contextmanager
        def observe(*args, **kwargs):
            with original(*args, **kwargs) as connection:
                opened.append(connection)
                yield connection

        with patch.object(changes, "open_connection", observe):
            yield opened

    def test_observer_reuses_transport_but_reads_fresh_snapshots_and_history(self):
        from psycopg.pq import TransactionStatus

        reader = self.reader()
        with self.observed_connections() as opened:
            cursor = reader.read().cursor
            self.assertFalse(reader.read(cursor=cursor).invalidate_all)
            first = self.activation()
            changed = reader.read(cursor=cursor)
            self.assertGreater(changed.cursor.sequence, cursor.sequence)
            self.assertEqual(
                reader.read_runtime_history(cursor=cursor, **self.history_selectors()), (first,)
            )
            self.assertEqual(len(opened), 1)
            self.assertFalse(opened[0].closed)
            self.assertEqual(opened[0].info.transaction_status, TransactionStatus.IDLE)
            reader.close()
            self.assertTrue(opened[0].closed)
            with self.assertRaises(ProfilePreparationChangesUnavailable):
                reader.read(cursor=cursor)
            self.assertEqual(len(opened), 1)

    def test_broken_observer_transport_is_discarded_without_implicit_retry(self):
        reader = self.reader()
        with self.observed_connections() as opened:
            cursor = reader.read().cursor
            opened[0].close()
            with self.assertRaises(ProfilePreparationChangesUnavailable):
                reader.read(cursor=cursor)
            self.assertEqual(len(opened), 1)
            self.assertEqual(reader.read(cursor=cursor).cursor, cursor)
            self.assertEqual(len(opened), 2)
            reader.close()
            self.assertTrue(all(connection.closed for connection in opened))

    def test_failed_or_interrupted_observation_cannot_reuse_its_connection(self):
        from branespace.data_layer.postgresql.extensions import preparation_changes as changes

        for failure in (ValueError("synthetic read failure"), KeyboardInterrupt()):
            with self.subTest(failure=type(failure).__name__):
                reader = self.reader()
                with self.observed_connections() as opened:
                    cursor = reader.read().cursor
                    expected = (
                        ProfilePreparationChangesUnavailable
                        if isinstance(failure, Exception)
                        else KeyboardInterrupt
                    )
                    with (
                        patch.object(changes, "_read", side_effect=failure),
                        self.assertRaises(expected),
                    ):
                        reader.read(cursor=cursor)
                    self.assertEqual(len(opened), 1)
                    self.assertTrue(opened[0].closed)
                    self.assertEqual(reader.read(cursor=cursor).cursor, cursor)
                    self.assertEqual(len(opened), 2)
                    reader.close()

    def test_lost_snapshot_rollback_acknowledgement_discards_transport(self):
        from psycopg import Connection

        reader = self.reader()
        with self.observed_connections() as opened:
            cursor = reader.read().cursor
            original = Connection.execute

            def lose_ack(connection, query, *args, **kwargs):
                result = original(connection, query, *args, **kwargs)
                if connection is opened[0] and query == "ROLLBACK":
                    raise RuntimeError("synthetic read rollback acknowledgement loss")
                return result

            with (
                patch.object(Connection, "execute", lose_ack),
                self.assertRaises(ProfilePreparationChangesUnavailable),
            ):
                reader.read(cursor=cursor)
            self.assertEqual(len(opened), 1)
            self.assertTrue(opened[0].closed)
            self.assertEqual(reader.read(cursor=cursor).cursor, cursor)
            self.assertEqual(len(opened), 2)

    def test_retained_transport_rejects_changed_canonical_identity(self):
        from branespace.data_layer.postgresql.database.connection import open_connection

        reader = self.reader()
        with self.observed_connections() as opened:
            cursor = reader.read().cursor
            with open_connection(self.provider.destination) as operator:
                operator.execute("UPDATE core_storage_identity SET store_id = %s", (str(uuid4()),))
            for attempt in range(2):
                with self.assertRaises(ProfilePreparationChangesUnavailable):
                    reader.read(cursor=cursor)
                self.assertEqual(len(opened), attempt + 1)
                self.assertTrue(all(connection.closed for connection in opened))

    def test_close_waits_for_the_active_snapshot_and_prevents_reopening(self):
        from branespace.data_layer.postgresql.extensions import preparation_changes as changes

        reader = self.reader()
        entered, release, closing = Event(), Event(), Event()
        original = changes._read

        def hold(*args, **kwargs):
            entered.set()
            if not release.wait(timeout=5):
                raise RuntimeError("synthetic observation was not released")
            return original(*args, **kwargs)

        def close():
            closing.set()
            reader.close()

        with (
            self.observed_connections() as opened,
            patch.object(changes, "_read", hold),
            ThreadPoolExecutor(max_workers=2) as workers,
        ):
            pending = workers.submit(reader.read)
            try:
                self.assertTrue(entered.wait(timeout=5))
                closed = workers.submit(close)
                self.assertTrue(closing.wait(timeout=5))
                self.assertFalse(closed.done())
            finally:
                release.set()
            cursor = pending.result(timeout=5).cursor
            closed.result(timeout=5)
            self.assertTrue(opened[0].closed)
            with self.assertRaises(ProfilePreparationChangesUnavailable):
                reader.read(cursor=cursor)
            self.assertEqual(len(opened), 1)

    def setUp(self):
        from branespace.data_layer.postgresql.database.connection import (
            PostgreSQLDestination,
            open_connection,
        )
        from branespace.data_layer.postgresql.database.schema import (
            initialize_conversation_proof,
            inspect_core_identity,
        )
        from branespace.data_layer.postgresql.extensions.composition import (
            PostgreSQLPluginConfigurationProofProvider,
        )

        settings = dict(
            line.split("=", 1)
            for line in Path(os.environ["BRANESPACE_TEST_POSTGRES_ENV"]).read_text().splitlines()
            if line and not line.startswith("#")
        )
        destination = PostgreSQLDestination(
            host="127.0.0.1",
            port=int(os.environ["BRANESPACE_TEST_POSTGRES_PORT"]),
            database=settings["POSTGRES_DB"],
            user=settings["POSTGRES_USER"],
            namespace="rd_preparation_" + uuid4().hex,
            password=lambda: settings["POSTGRES_PASSWORD"],
            local_tcp=True,
        )
        store_id = initialize_conversation_proof(destination)
        self.provider = PostgreSQLPluginConfigurationProofProvider(destination, store_id)
        with open_connection(destination) as connection:
            identity = inspect_core_identity(connection, expected_store_id=store_id)
        self.identity = (identity.store_id, identity.history_id)


class SQLiteCurrentAdmissionTests(unittest.TestCase):
    """Current facts and explicit phase lifetime; fixture construction is not measured."""

    def setUp(self):
        from branespace.data_layer.sqlite.database.manager import connect_existing_database
        from branespace.data_layer.sqlite.runtime.initialization import SQLiteCoreStorageBootstrap
        from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork

        self.path = Path(self.enterContext(tempfile.TemporaryDirectory())) / "core.sqlite3"
        self.identity = CoreStoreIdentity(str(uuid4()), str(uuid4()), str(uuid4()), "a" * 64)
        SQLiteCoreStorageBootstrap(self.path).initialize(self.identity)
        self.db = connect_existing_database(self.path)
        self.addCleanup(self.db.close)
        self.transactions = SQLiteUnitOfWork(self.db)
        self.revision = CoreStorageRevision(self.identity, 1, "b" * 64, "a" * 64)

    def provider(self):
        from branespace.data_layer.sqlite.agents.conversation_turns.provider import (
            SQLiteConversationStorageProvider,
        )

        return SQLiteConversationStorageProvider(
            self.path,
            expected_identity=self.identity,
            expected_revision=self.revision,
        )

    def read(self, db=None, **changes):
        from branespace.data_layer.sqlite.runtime.history import read_current_admission

        return read_current_admission(
            self.db if db is None else db,
            **{"expected_identity": self.identity, "expected_revision": self.revision, **changes},
        )

    def append(self, session, kind="fixture.observed", source="fixture"):
        return session.events.append(event_type=kind, source=source, actor_id="fixture", payload={})

    def test_current_read_is_one_statement_and_does_not_grow_with_admission_history(self):
        from branespace.data_layer.common.transactions.schema_current.maintenance import complete
        from branespace.data_layer.sqlite.runtime import provider_selection
        from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
        from branespace.data_layer.sqlite.transactions.snapshots import sqlite_read_snapshot

        store, measurements = SQLiteEventStore(self.db), []
        for target in (1, 10, 1000):
            with self.transactions.transaction() as scope:
                while self.revision.revision < target:
                    before = self.revision
                    self.revision = replace(
                        before,
                        revision=before.revision + 1,
                        binding_digest=f"{before.revision + 1:064x}",
                    )
                    event = store.append(
                        event_type=CORE_PROVIDER_ADMITTED_EVENT,
                        source=CORE_STORE_EVENT_SOURCE,
                        actor_id="local.node.operator",
                        payload={
                            **self.revision.to_payload(),
                            "previous_binding_digest": before.binding_digest,
                            "migration_digest": provider_selection.migration_manifest_digest(),
                        },
                    )
                    complete(
                        self.db,
                        dialect="sqlite",
                        identity=self.identity,
                        source_event_id=event.id,
                        transactions=self.transactions,
                        scope=scope,
                    )
            statements, steps = [], []
            with sqlite_read_snapshot(self.db):
                self.db.set_trace_callback(statements.append)
                self.db.set_progress_handler(lambda steps=steps: steps.append(1) or 0, 1)
                result = self.read()
                self.db.set_trace_callback(None)
                self.db.set_progress_handler(None, 0)
            self.assertEqual(result.revision, self.revision)
            self.assertEqual(len(statements), 1)
            measurements.append(len(steps))
        self.assertLess(measurements[-1], measurements[1] * 1.05)

    def test_foreign_identity_history_and_later_provider_admission_are_rejected(self):
        from branespace.data_layer.sqlite.transactions.snapshots import sqlite_read_snapshot

        with sqlite_read_snapshot(self.db):
            current = self.read()
            for values in (
                {"expected_identity": replace(self.identity, initialization_id=str(uuid4()))},
                {"expected_revision": replace(self.revision, revision=2)},
                {
                    "expected_history": CoreHistoryAdmission(
                        replace(self.identity, store_id=str(uuid4())), self.identity.history_id
                    )
                },
                {"cursor": replace(current.cursor, event_id=str(uuid4()))},
            ):
                with self.subTest(values=tuple(values)), self.assertRaises(CoreStorageUnavailable):
                    self.read(**values)

    def test_phase_reads_twice_and_rejects_callback_writes_even_after_savepoint_rollback(self):
        provider = self.provider()
        reader = provider.preparation_reader()
        self.addCleanup(reader.close)
        reader.observe_current()
        with provider.phase_session() as owner:
            session = owner._session

            def acquire(scope):
                return self.read(session._connection), "loaded"

            statements = []
            session._connection.set_trace_callback(statements.append)
            borrow = reader._borrow

            @contextmanager
            def traced_borrow(*args, **kwargs):
                with borrow(*args, **kwargs) as connection:
                    connection.set_trace_callback(statements.append)
                    try:
                        yield connection
                    finally:
                        connection.set_trace_callback(None)

            with (
                patch.object(reader, "_borrow", traced_borrow),
                session.observation_phase(
                    acquire, lambda cursor: reader.observe_current(cursor=cursor)
                ) as (scope, facts),
            ):
                self.assertIsNone(scope)
                self.assertEqual(facts, "loaded")
                session.require_coherent_read()
            reads = [
                sql for sql in statements if sql.lstrip().upper().startswith(("SELECT", "WITH"))
            ]
            self.assertEqual(len(reads), 2)
            session._connection.set_trace_callback(None)
            with (
                self.assertRaises(TransactionScopeError),
                session.observation_phase(
                    acquire, lambda cursor: reader.observe_current(cursor=cursor), writer=True
                ) as (scope, _),
            ):
                checkpoint = session.transactions.phase_checkpoint(scope)
                session._connection.execute("SAVEPOINT callback")
                self.append(session)
                session._connection.execute("ROLLBACK TO callback")
                session._connection.execute("RELEASE callback")
                session.transactions.require_phase_unchanged(scope, checkpoint)
            with self.assertRaises(TransactionScopeError):
                session.transactions.require_phase_unchanged(scope, checkpoint)

    def test_only_acknowledged_owner_writes_commit_and_nested_phase_is_denied(self):
        provider, ids = self.provider(), []
        reader = provider.preparation_reader()
        self.addCleanup(reader.close)
        with provider.phase_session() as owner:
            session = owner._session

            def acquire(scope):
                return self.read(session._connection), None

            def confirm(cursor):
                return reader.observe_current(cursor=cursor)

            with session.observation_phase(acquire, confirm, writer=True) as (scope, _):
                session.require_active(scope)
                ids.append(self.append(session).id)
                session.transactions.accept_phase_owned_writes(scope)
                with (
                    self.assertRaises(TransactionScopeError),
                    session.observation_phase(acquire, confirm),
                ):
                    self.fail("A nested phase was admitted.")
            with (
                self.assertRaises(TransactionScopeError),
                session.observation_phase(acquire, confirm, writer=True),
            ):
                ids.append(self.append(session).id)
            self.assertIsNotNone(session.events.get_event(ids[0]))
            self.assertIsNone(session.events.get_event(ids[1]))

    def test_callback_checkpoint_rejects_rolled_back_dml_without_observation_phase(self):
        with self.provider().session() as session, session.transaction() as scope:
            checkpoint = session.transactions.phase_checkpoint(scope)
            session.transactions.require_phase_unchanged(scope, checkpoint)
            session._connection.execute("SAVEPOINT callback")
            self.append(session)
            session._connection.execute("ROLLBACK TO callback")
            session._connection.execute("RELEASE callback")
            with self.assertRaises(TransactionScopeError):
                session.transactions.require_phase_unchanged(scope, checkpoint)

    def test_acquisition_cannot_write_or_adopt_a_foreign_observation(self):
        provider = self.provider()
        reader = provider.preparation_reader()
        self.addCleanup(reader.close)
        with provider.phase_session() as owner:
            session = owner._session

            def acquire_with_write(scope):
                observation = self.read(session._connection)
                self.append(session)
                return observation, None

            def acquire_foreign(scope):
                observation = self.read(session._connection)
                return replace(observation, revision=replace(self.revision, revision=2)), None

            for acquire, error in (
                (acquire_with_write, TransactionScopeError),
                (acquire_foreign, CoreStorageUnavailable),
            ):
                with (
                    self.subTest(acquire=acquire.__name__),
                    self.assertRaises(error),
                    session.observation_phase(
                        acquire, lambda cursor: reader.observe_current(cursor=cursor), writer=True
                    ),
                ):
                    self.fail("An untrusted acquisition released owner facts.")

    def test_exit_fence_observes_runtime_revocation_outside_the_old_snapshot(self):
        provider = self.provider()
        reader = provider.preparation_reader()
        self.addCleanup(reader.close)
        with provider.phase_session(readonly=True) as owner:
            session = owner._session

            def acquire(scope):
                return self.read(session._connection), None

            def confirm(cursor):
                self.assertFalse(session._connection.in_transaction)
                with provider.session() as writer, writer.transaction():
                    self.append(writer, PLUGIN_DISABLED_EVENT_TYPE, PLUGIN_EVENT_SOURCE)
                return reader.observe_current(cursor=cursor)

            with (
                self.assertRaises(ProfilePreparationChangesUnavailable),
                session.observation_phase(acquire, confirm),
            ):
                # The old SQL snapshot cannot certify the still-live publication.
                self.read(session._connection)

    def test_deferred_owner_does_not_release_participants_before_admission(self):
        import sqlite3

        from branespace.data_layer.sqlite.agents.conversation_turns.composition import (
            SQLiteConversationSession,
        )

        provider = self.provider()
        reader = provider.preparation_reader()
        self.addCleanup(reader.close)
        statements, connect = [], sqlite3.connect

        def observed_connect(*args, **kwargs):
            connection = connect(*args, **kwargs)
            connection.set_trace_callback(statements.append)
            return connection

        with (
            patch("sqlite3.connect", observed_connect),
            patch.object(
                SQLiteConversationSession,
                "_require_selection",
                side_effect=AssertionError("legacy admission"),
            ),
        ):
            with provider.phase_session(readonly=True) as owner:
                self.assertFalse(
                    any(sql.lstrip().upper().startswith(("SELECT", "WITH")) for sql in statements)
                )
                self.assertFalse(hasattr(owner, "events"))
                self.assertFalse(hasattr(owner, "transactions"))

                def acquire(private, scope):
                    return self.read(private._connection), "validated"

                def confirmation(connection, *, dialect, **pins):
                    self.assertEqual(dialect, "sqlite")
                    observation = self.read(connection, **pins)
                    return observation, observation

                with owner.observation_phase(
                    acquire, lambda cursor: reader.observe_phase(confirmation, cursor=cursor)
                ) as (session, scope, facts):
                    self.assertIsNone(scope)
                    self.assertEqual(facts, "validated")
                    session.require_coherent_read()
                self.assertEqual(
                    sum(sql.lstrip().upper().startswith(("SELECT", "WITH")) for sql in statements),
                    2,
                )
                with self.assertRaises(ProfilePreparationChangesUnavailable):
                    reader.observe_phase(
                        lambda connection, **_: (
                            replace(
                                self.read(connection), revision=replace(self.revision, revision=2)
                            ),
                            "must not escape",
                        )
                    )
            with (
                self.assertRaises(TransactionScopeError),
                owner.observation_phase(acquire, reader.observe_current),
            ):
                self.fail("Closed opaque owner released its session.")
            with self.assertRaises(TransactionScopeError), owner.transaction():
                self.fail("Closed opaque owner released a generic writer.")
