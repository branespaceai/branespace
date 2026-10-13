"""Native registry-source parity; PostgreSQL requires a disposable explicit fixture."""

from __future__ import annotations

import os
import tempfile
import unittest
import uuid
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from dataclasses import replace
from pathlib import Path
from threading import Barrier
from unittest.mock import patch

from branespace.data_layer.sqlite.database.manager import connect_database, initialize_database
from branespace.data_layer.sqlite.extensions.configuration.composition import (
    SQLitePluginConfigurationSession,
)
from branespace.kernel.domain.extensions.registry_sources import (
    PLUGIN_REGISTRY_SOURCE_CREATED_EVENT_TYPE,
    PLUGIN_REGISTRY_SOURCE_EVENT_SOURCE,
    PLUGIN_REGISTRY_SOURCE_REPLACED_EVENT_TYPE,
    plugin_registry_source_event_payload,
)
from branespace.kernel.ports.extensions.plugin_registry_sources import (
    PluginRegistrySourceProjectionError,
)
from branespace.kernel.ports.substrate.transactions import (
    TransactionCommitOutcomeUnknownError,
    TransactionScopeError,
)
from branespace.kernel.services.extensions.plugin_registry_sources import (
    PluginRegistrySourceCapacityExceeded,
    PluginRegistrySourceRevisionConflict,
    PluginRegistrySourceService,
    PluginRegistrySourceUniquenessConflict,
)
from tests.integration.extensions.registry_sources.test_registry_source_persistence import (
    CREATED_AT,
    REVISION_2,
    REVISION_3,
    SECOND_SOURCE_ID,
    SOURCE_ID,
    UPDATED_AT,
    active_record,
    source_document,
)


class RegistrySourceAdapterContract:
    def create(self, *, source_id=SOURCE_ID, document=None):
        return (
            PluginRegistrySourceService(
                sources=self.session.registry_sources,
                events=self.session.events,
                transactions=self.session,
            )
            .create(
                source_id=source_id,
                document=source_document() if document is None else document,
                timestamp=CREATED_AT,
                command_origin="local.cli",
                actor_id="local.node.operator",
            )
            .record
        )

    def service(self):
        return PluginRegistrySourceService(
            sources=self.session.registry_sources,
            events=self.session.events,
            transactions=self.session,
        )

    def records(self):
        return self.session.registry_sources.list_records(
            limit=101, after_source_id=None, include_deleted=False
        )

    def test_create_replace_delete_and_released_identity(self):
        first = self.create()
        second = (
            self.service()
            .replace(
                source_id=SOURCE_ID,
                expected_revision=first.revision,
                document=replace(first.document, enabled=False, priority=40),
                timestamp=UPDATED_AT,
                command_origin="local.http",
                actor_id=None,
            )
            .record
        )
        self.assertEqual(self.records(), (second,))
        deleted = (
            self.service()
            .delete(
                source_id=SOURCE_ID,
                expected_revision=second.revision,
                timestamp=UPDATED_AT,
                command_origin="local.http",
                actor_id=None,
            )
            .record
        )
        self.assertEqual(self.records(), ())
        self.assertEqual(self.session.registry_sources.get(SOURCE_ID), deleted)
        replacement = self.create(source_id=SECOND_SOURCE_ID)
        self.assertEqual(self.records(), (replacement,))

    def invalid_inventory(self, source_id):
        payload = plugin_registry_source_event_payload(
            active_record(source_document()), previous_revision=None, command_origin="local.cli"
        )
        payload["source_id"] = source_id
        with self.session.transaction():
            self.session.events.append(
                event_type=PLUGIN_REGISTRY_SOURCE_CREATED_EVENT_TYPE,
                source=PLUGIN_REGISTRY_SOURCE_EVENT_SOURCE,
                actor_id=None,
                payload=payload,
            )
        with self.assertRaises(PluginRegistrySourceProjectionError):
            self.records()
        with self.assertRaises(PluginRegistrySourceProjectionError):
            self.create(source_id=SECOND_SOURCE_ID)

    def test_null_canonical_inventory_id_cannot_hide_from_list_or_capacity(self):
        self.invalid_inventory(None)

    def test_invalid_canonical_inventory_id_is_storage_corruption(self):
        self.invalid_inventory("invalid-source")

    def test_missing_projection_cannot_hide_a_canonical_source(self):
        self.create()
        with self.session.transaction():
            self.connection.execute("DELETE FROM plugin_registry_source_trusted_keys")
            self.connection.execute("DELETE FROM plugin_registry_sources")
        for read in (lambda: self.session.registry_sources.get(SOURCE_ID), self.records):
            with self.assertRaises(PluginRegistrySourceProjectionError):
                read()

    def test_mutable_projection_substitution_is_rejected(self):
        self.create()
        with self.session.transaction():
            self.connection.execute("UPDATE plugin_registry_sources SET enabled = " + self.false)
        with self.assertRaises(PluginRegistrySourceProjectionError):
            self.records()

    def test_trusted_key_projection_substitution_is_rejected(self):
        self.create()
        with self.session.transaction():
            self.connection.execute(
                "UPDATE plugin_registry_source_trusted_keys SET status = 'retired'"
            )
        with self.assertRaises(PluginRegistrySourceProjectionError):
            self.session.registry_sources.get(SOURCE_ID)

    def test_projection_write_requires_preceding_exact_event(self):
        with self.assertRaises(PluginRegistrySourceProjectionError), self.session.transaction():
            self.session.registry_sources.create(record=active_record(source_document()))
        self.assertEqual(self.records(), ())

    def test_projection_failure_rolls_back_its_canonical_event(self):
        with (
            patch.object(
                self.session.registry_sources, "_insert_trusted_keys", side_effect=LookupError
            ),
            self.assertRaises(LookupError),
        ):
            self.create()
        self.assertEqual(self.records(), ())
        self.assertEqual(
            self.session.events.list_events_by_type(
                event_types=(PLUGIN_REGISTRY_SOURCE_CREATED_EVENT_TYPE,)
            ),
            (),
        )

    def test_history_fork_rejected_even_with_current_projection(self):
        first = self.create()
        proposed = replace(
            first,
            revision=REVISION_2,
            updated_at=UPDATED_AT,
            document=replace(first.document, enabled=False),
        )
        with self.session.transaction():
            self.session.events.append(
                event_type=PLUGIN_REGISTRY_SOURCE_REPLACED_EVENT_TYPE,
                source=PLUGIN_REGISTRY_SOURCE_EVENT_SOURCE,
                actor_id=None,
                payload=plugin_registry_source_event_payload(
                    proposed, previous_revision=REVISION_3, command_origin="local.cli"
                ),
            )
            self.connection.execute(
                "UPDATE plugin_registry_sources SET revision = "
                + self.parameter
                + ", updated_at = "
                + self.parameter
                + ", enabled = "
                + self.false,
                (proposed.revision, proposed.updated_at),
            )
        with self.assertRaises(PluginRegistrySourceProjectionError):
            self.session.registry_sources.get(SOURCE_ID)

    def test_projection_extra_inventory_is_rejected(self):
        self.create(document=source_document(trusted_keys=()))
        with self.session.transaction():
            self.connection.execute("DELETE FROM plugin_registry_source_trusted_keys")
            self.connection.execute(
                "UPDATE plugin_registry_sources SET source_id = " + self.parameter,
                (SECOND_SOURCE_ID,),
            )
        with self.assertRaises(PluginRegistrySourceProjectionError):
            self.session.registry_sources.get(SECOND_SOURCE_ID)
        with self.assertRaises(PluginRegistrySourceProjectionError):
            self.records()

    def test_foreign_session_participant_denied_before_read_or_write(self):
        original = self.session.registry_sources._connection
        self.session.registry_sources._connection = object()
        try:
            with self.assertRaises(TransactionScopeError), self.session.read_snapshot():
                self.fail("foreign read participant entered")
            with self.assertRaises(TransactionScopeError), self.session.transaction():
                self.fail("foreign write participant entered")
        finally:
            self.session.registry_sources._connection = original

    def test_long_revision_history_streams_across_native_page_boundary(self):
        current = self.create()
        service = self.service()
        for index in range(66):
            current = service.replace(
                source_id=SOURCE_ID,
                expected_revision=current.revision,
                document=replace(current.document, priority=index + 1),
                timestamp=UPDATED_AT,
                command_origin="local.cli",
                actor_id=None,
            ).record
        self.assertEqual(self.session.registry_sources.get(SOURCE_ID), current)
        self.assertEqual(self.records(), (current,))

    def concurrent(self, operation):
        barrier = Barrier(2)

        def call(ordinal):
            with self.peer() as connection:
                session = self.make_session(connection)
                service = PluginRegistrySourceService(
                    sources=session.registry_sources,
                    events=session.events,
                    transactions=session,
                )
                barrier.wait(timeout=5)
                try:
                    return operation(service, ordinal)
                except (
                    PluginRegistrySourceRevisionConflict,
                    PluginRegistrySourceUniquenessConflict,
                    PluginRegistrySourceCapacityExceeded,
                ) as error:
                    return type(error)

        with ThreadPoolExecutor(max_workers=2) as pool:
            futures = [pool.submit(call, ordinal) for ordinal in range(2)]
            return tuple(future.result(timeout=15) for future in futures)

    def test_concurrent_cas_allows_one_complete_transition(self):
        first = self.create()
        results = self.concurrent(
            lambda service, ordinal: service.replace(
                source_id=SOURCE_ID,
                expected_revision=first.revision,
                document=replace(first.document, display_name=f"Concurrent {ordinal}"),
                timestamp=UPDATED_AT,
                command_origin="local.cli",
                actor_id=None,
            )
        )
        self.assertEqual(results.count(PluginRegistrySourceRevisionConflict), 1)
        self.assertEqual(
            len(
                self.session.events.list_events_by_type(
                    event_types=(PLUGIN_REGISTRY_SOURCE_REPLACED_EVENT_TYPE,)
                )
            ),
            1,
        )
        self.assertIn(
            self.records()[0], [item.record for item in results if not isinstance(item, type)]
        )

    def test_concurrent_identity_uniqueness_keeps_one_source_and_event(self):
        results = self.concurrent(
            lambda service, ordinal: service.create(
                source_id=(SOURCE_ID, SECOND_SOURCE_ID)[ordinal],
                document=source_document(),
                timestamp=CREATED_AT,
                command_origin="local.cli",
                actor_id=None,
            )
        )
        self.assertEqual(results.count(PluginRegistrySourceUniquenessConflict), 1)
        self.assertEqual(len(self.records()), 1)
        self.assertEqual(
            len(
                self.session.events.list_events_by_type(
                    event_types=(PLUGIN_REGISTRY_SOURCE_CREATED_EVENT_TYPE,)
                )
            ),
            1,
        )

    def test_concurrent_capacity_limit_is_checked_under_shared_writer_exclusion(self):
        for ordinal in range(99):
            self.create(
                source_id="registry_source_" + f"{ordinal:032x}",
                document=source_document(
                    registry_id=f"registry-{ordinal}.example",
                    base_url=f"https://r{ordinal}.example.test",
                ),
            )
        results = self.concurrent(
            lambda service, ordinal: service.create(
                source_id=(SOURCE_ID, SECOND_SOURCE_ID)[ordinal],
                document=source_document(
                    registry_id=f"candidate-{ordinal}.example",
                    base_url=f"https://candidate{ordinal}.example.test",
                ),
                timestamp=CREATED_AT,
                command_origin="local.cli",
                actor_id=None,
            )
        )
        self.assertEqual(results.count(PluginRegistrySourceCapacityExceeded), 1)
        self.assertEqual(len(self.records()), 100)
        self.assertEqual(
            len(
                self.session.events.list_events_by_type(
                    event_types=(PLUGIN_REGISTRY_SOURCE_CREATED_EVENT_TYPE,)
                )
            ),
            100,
        )

    def test_same_snapshot_supports_repeated_reads(self):
        record = self.create()
        with self.session.read_snapshot():
            self.assertEqual(self.session.registry_sources.get(SOURCE_ID), record)
            self.assertEqual(self.records(), (record,))


class SQLiteRegistrySourceAdapters(RegistrySourceAdapterContract, unittest.TestCase):
    parameter = "?"
    false = "0"

    def setUp(self):
        home = Path(self.enterContext(tempfile.TemporaryDirectory()))
        path = initialize_database(home)
        self.connection = self.enterContext(closing(connect_database(path)))
        self.make_session = SQLitePluginConfigurationSession
        self.peer = lambda: closing(connect_database(path))
        self.session = self.make_session(self.connection)


@unittest.skipUnless(
    os.environ.get("BRANESPACE_TEST_POSTGRES_ENV")
    and os.environ.get("BRANESPACE_TEST_POSTGRES_PORT"),
    "disposable PostgreSQL was not explicitly supplied",
)
class PostgreSQLRegistrySourceAdapters(RegistrySourceAdapterContract, unittest.TestCase):
    parameter = "%s"
    false = "false"

    def setUp(self):
        from branespace.data_layer.postgresql.database.connection import (
            PostgreSQLDestination,
            open_connection,
        )
        from branespace.data_layer.postgresql.database.schema import initialize_conversation_proof
        from branespace.data_layer.postgresql.extensions.composition import (
            PostgreSQLPluginConfigurationSession,
        )

        credentials = dict(
            line.split("=", 1)
            for line in Path(os.environ["BRANESPACE_TEST_POSTGRES_ENV"]).read_text().splitlines()
            if line and not line.startswith("#")
        )
        destination = PostgreSQLDestination(
            host="127.0.0.1",
            port=int(os.environ["BRANESPACE_TEST_POSTGRES_PORT"]),
            database=credentials["POSTGRES_DB"],
            user=credentials["POSTGRES_USER"],
            namespace="rd_registry_" + uuid.uuid4().hex,
            password=lambda: credentials["POSTGRES_PASSWORD"],
            local_tcp=True,
        )
        from psycopg import sql

        store_id = initialize_conversation_proof(destination)

        def cleanup():
            with open_connection(destination, namespace_required=False) as connection:
                connection.execute(
                    sql.SQL("DROP SCHEMA {} CASCADE").format(sql.Identifier(destination.namespace))
                )

        self.addCleanup(cleanup)
        self.connection = self.enterContext(open_connection(destination))
        self.make_session = lambda connection: PostgreSQLPluginConfigurationSession(
            connection, store_id
        )
        self.peer = lambda: open_connection(destination)
        self.session = self.make_session(self.connection)

    def test_committed_replacement_between_projection_and_history_stays_coherent(self):
        first = self.create()
        store = self.session.registry_sources
        original = store._history
        changed = []
        with self.peer() as connection:
            peer_session = self.make_session(connection)
            service = PluginRegistrySourceService(
                sources=peer_session.registry_sources,
                events=peer_session.events,
                transactions=peer_session,
            )

            def interleave(source_id):
                if not changed:
                    changed.append(
                        service.replace(
                            source_id=SOURCE_ID,
                            expected_revision=first.revision,
                            document=replace(first.document, enabled=False),
                            timestamp=UPDATED_AT,
                            command_origin="local.cli",
                            actor_id=None,
                        ).record
                    )
                return original(source_id)

            with patch.object(store, "_history", side_effect=interleave):
                self.assertEqual(store.get(SOURCE_ID), first)
        self.assertEqual(store.get(SOURCE_ID), changed[0])

    def test_read_committed_without_owned_write_scope_is_rejected(self):
        self.connection.execute("BEGIN ISOLATION LEVEL READ COMMITTED")
        try:
            with self.assertRaises(TransactionScopeError):
                self.records()
        finally:
            self.connection.execute("ROLLBACK")

    def test_post_commit_lost_ack_retains_one_exact_durable_creation(self):
        connection = self.connection

        class LostAcknowledgement:
            commits = 0

            def __getattr__(self, name):
                return getattr(connection, name)

            def execute(self, statement, *args, **kwargs):
                result = connection.execute(statement, *args, **kwargs)
                if statement == "COMMIT":
                    self.commits += 1
                    raise OSError("synthetic acknowledgement loss")
                return result

        uncertain = LostAcknowledgement()
        session = self.make_session(uncertain)
        service = PluginRegistrySourceService(
            sources=session.registry_sources,
            events=session.events,
            transactions=session,
        )
        with self.assertRaises(TransactionCommitOutcomeUnknownError):
            service.create(
                source_id=SOURCE_ID,
                document=source_document(),
                timestamp=CREATED_AT,
                command_origin="local.cli",
                actor_id=None,
            )
        self.assertEqual(uncertain.commits, 1)
        self.assertEqual(self.session.registry_sources.get(SOURCE_ID).document, source_document())
        self.assertEqual(
            len(
                self.session.events.list_events_by_type(
                    event_types=(PLUGIN_REGISTRY_SOURCE_CREATED_EVENT_TYPE,)
                )
            ),
            1,
        )

    def test_unowned_projection_write_is_rejected(self):
        with self.assertRaises(TransactionScopeError):
            self.session.registry_sources.create(record=active_record(source_document()))
