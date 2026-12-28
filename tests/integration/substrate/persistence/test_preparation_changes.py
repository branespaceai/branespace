"""Real committed-prefix/currentness observations on both admitted proof adapters."""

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

from branespace.app.runtime.storage.selection import select_core_storage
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
from branespace.kernel.domain.substrate.storage import (
    CORE_PROVIDER_ADMITTED_EVENT,
    CORE_STORE_EVENT_SOURCE,
    CoreHistoryAdmission,
    CoreStorageRevision,
    CoreStorageUnavailable,
)
from branespace.kernel.ports.agents.conversation_storage import ConversationStorageError
from branespace.kernel.ports.extensions.configuration import PluginConfigurationStorageError
from tests.integration.substrate.persistence.test_plugin_configuration_adapters import (
    PreparationFrontierContract,
)
from tests.support.substrate.home import initialized_home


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


class SQLitePreparationChangesTests(PreparationChangesContract, unittest.TestCase):
    def setUp(self):
        home = initialized_home(self.enterContext(tempfile.TemporaryDirectory()))
        selected = self.enterContext(select_core_storage(home))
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
