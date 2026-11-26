"""Native connection lifecycle through the existing kernel service and ports."""

import inspect
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from threading import Barrier
from unittest.mock import patch
from uuid import uuid4

from branespace.kernel.domain.substrate.connections import (
    CONNECTION_CREATED_EVENT_TYPE,
    CONNECTION_DEFAULT_SET_EVENT_TYPE,
    CONNECTION_DISABLED_EVENT_TYPE,
    CONNECTION_EVENT_SOURCE,
    ConnectionOrigin,
    ConnectionStatus,
    ConnectionValidationError,
    connection_disabled_payload,
    new_connection_id,
)
from branespace.kernel.ports.substrate.connections import ConnectionCurrentReader, ConnectionStore
from branespace.kernel.ports.substrate.transactions import (
    TransactionCommitOutcomeUnknownError,
    TransactionScopeError,
)
from branespace.kernel.services.connections.service import ConnectionLifecycleService
from tests.support.substrate.oracle import ORACLE_AVAILABLE, ORACLE_REQUIRED, OracleFixture


class _RollbackRequested(Exception):
    pass


@unittest.skipUnless(ORACLE_AVAILABLE, ORACLE_REQUIRED)
class OracleConnectionTests(OracleFixture, unittest.TestCase):
    def setUp(self):
        self.origin = ConnectionOrigin("cli", "trusted_local_command")
        self.snapshot = {
            "connection_id": new_connection_id(),
            "display_name": "Local model",
            "connection_type_id": "fixture.t" + uuid4().hex,
            "declaring_plugin_id": "fixture.provider",
            "connection_type_digest": "sha256:" + "a" * 64,
            "settings": {"endpoint": "http://127.0.0.1:11434", "empty": "", "null": None},
            "secret_refs": {"api_key": "os:oracle-rd-synthetic-reference"},
        }

    @contextmanager
    def connections(self, **options):
        from branespace.data_layer.oracle.governance.connections.store import OracleConnectionStore

        with self.session(**options) as session:
            session.connections = OracleConnectionStore(session.connection, session.transactions)
            session.lifecycle = ConnectionLifecycleService(
                connections=session.connections,
                events=session.events,
                transactions=session.transactions,
            )
            yield session

    def create(self, session, **changes):
        return session.lifecycle.create(
            **(self.snapshot | changes), origin=self.origin, actor_id="local.node.operator"
        )

    def select(self, session, record):
        return session.lifecycle.set_global_default(
            connection_type_id=record.connection_type_id,
            connection_id=record.connection_id,
            origin=self.origin,
            actor_id="local.node.operator",
        )

    def test_empty_lookup_then_create_and_default_survive_reopen(self):
        with self.connections() as session:
            self.assertIsNone(session.connections.get(self.snapshot["connection_id"]))
            created = self.create(session)
            selected = self.select(session, created)
            current, revision = session.connections.get_active_with_event_revision(
                created.connection_id
            )
            self.assertEqual(current, created)
            self.assertGreater(revision, 0)
        with self.connections() as session:
            self.assertEqual(session.connections.get(created.connection_id), created)
            self.assertEqual(
                session.connections.get_global_default(created.connection_type_id), selected
            )
            self.assertEqual(
                session.connections.get_active_with_event_revision(created.connection_id),
                (created, revision),
            )

    def test_update_changes_canonical_revision_and_preserves_creation(self):
        with self.connections() as session:
            created = self.create(session)
            _, revision = session.connections.get_active_with_event_revision(created.connection_id)
            updated = session.lifecycle.update(
                **(self.snapshot | {"display_name": "Changed", "settings": {"empty": ""}}),
                origin=self.origin,
                actor_id="local.node.operator",
            )
            self.assertEqual(updated.created_at, created.created_at)
        with self.connections() as session:
            current, current_revision = session.connections.get_active_with_event_revision(
                created.connection_id
            )
            self.assertEqual(current, updated)
            self.assertGreater(current_revision, revision)

    def test_catalog_reader_matches_each_saved_account_to_its_own_latest_event(self):
        with self.connections() as session:
            accounts = []
            for name in ("Local model", "Hosted model", "Image model", "Cloud account"):
                record = self.create(session, connection_id=new_connection_id(), display_name=name)
                accounts.append((record, session.events.head_sequence()))
            for index in (3, 0, 3):
                record, _ = accounts[index]
                updated = session.lifecycle.update(
                    **(
                        self.snapshot
                        | {
                            "connection_id": record.connection_id,
                            "display_name": record.display_name + " updated",
                        }
                    ),
                    origin=self.origin,
                    actor_id="local.node.operator",
                )
                accounts[index] = (updated, session.events.head_sequence())
                with session.transactions.transaction():
                    for expected, revision in reversed(accounts):
                        current = session.connections.get_active_with_event_revision(
                            expected.connection_id
                        )
                        self.assertEqual(current, (expected, revision))

    def test_disable_delete_and_repetition_never_reactivate(self):
        with self.connections() as session:
            created = self.create(session)
            self.select(session, created)
            options = dict(connection_id=created.connection_id, origin=self.origin, actor_id=None)
            disabled = session.lifecycle.disable(**options)
            self.assertEqual(disabled.record.status, ConnectionStatus.DISABLED)
            head = session.events.head_sequence()
            self.assertTrue(session.lifecycle.disable(**options).already_disabled)
            self.assertEqual(session.events.head_sequence(), head)
            for operation in (
                lambda: self.select(session, created),
                lambda: session.connections.get_active_with_event_revision(created.connection_id),
            ):
                with self.assertRaises(ConnectionValidationError):
                    operation()
            deleted = session.lifecycle.delete(**options)
            self.assertEqual(deleted.record.status, ConnectionStatus.DELETED)
            head = session.events.head_sequence()
            self.assertTrue(session.lifecycle.delete(**options).already_deleted)
            self.assertTrue(session.lifecycle.disable(**options).already_deleted)
            self.assertEqual(session.events.head_sequence(), head)
            with self.assertRaises(ConnectionValidationError):
                session.lifecycle.update(**self.snapshot, origin=self.origin, actor_id=None)
        with self.connections() as session:
            self.assertEqual(session.connections.get(created.connection_id), deleted.record)
            with self.assertRaises(ConnectionValidationError):
                session.connections.get_active_with_event_revision(created.connection_id)

    def test_absent_lifecycle_commands_do_not_create_records_or_events(self):
        with self.connections() as session:
            head = session.events.head_sequence()
            options = dict(
                connection_id=self.snapshot["connection_id"], origin=self.origin, actor_id=None
            )
            self.assertFalse(session.lifecycle.disable(**options).connection_found)
            self.assertFalse(session.lifecycle.delete(**options).connection_found)
            self.assertEqual(session.events.head_sequence(), head)

    def test_default_replacement_requires_active_matching_type(self):
        with self.connections() as session:
            first = self.create(session)
            second = self.create(session, connection_id=new_connection_id())
            self.select(session, first)
            selected = self.select(session, second)
            with self.assertRaises(ConnectionValidationError):
                session.lifecycle.set_global_default(
                    connection_type_id="fixture.wrong",
                    connection_id=first.connection_id,
                    origin=self.origin,
                    actor_id=None,
                )
            self.assertEqual(
                session.connections.get_global_default(first.connection_type_id), selected
            )

    def test_event_failure_rolls_back_each_projection_mutation(self):
        with self.connections() as session:
            first = self.create(session)
            operations = (
                lambda: self.create(session, connection_id=new_connection_id()),
                lambda: session.lifecycle.update(
                    **(self.snapshot | {"display_name": "Rejected"}),
                    origin=self.origin,
                    actor_id=None,
                ),
                lambda: self.select(session, first),
                lambda: session.lifecycle.disable(
                    connection_id=first.connection_id, origin=self.origin, actor_id=None
                ),
                lambda: session.lifecycle.delete(
                    connection_id=first.connection_id, origin=self.origin, actor_id=None
                ),
            )
            head = session.events.head_sequence()
            inventory = session.connections.list_records()
            for operation in operations:
                with (
                    patch.object(session.events, "append", side_effect=RuntimeError("event fault")),
                    self.assertRaisesRegex(RuntimeError, "event fault"),
                ):
                    operation()
                self.assertEqual(session.events.head_sequence(), head)
                self.assertEqual(session.connections.list_records(), inventory)
                self.assertIsNone(session.connections.get_global_default(first.connection_type_id))

    def test_projection_without_canonical_creation_cannot_release_a_binding(self):
        with self.connections() as session:
            with session.transactions.transaction():
                session.connections.create(**self.snapshot)
            with self.assertRaises(ConnectionValidationError):
                session.connections.get_active_with_event_revision(self.snapshot["connection_id"])

    def test_modified_projection_cannot_override_canonical_snapshot(self):
        with self.connections() as session:
            created = self.create(session)
            with (
                self.assertRaises(_RollbackRequested),
                session.transactions.transaction(),
                session.connection.cursor() as cursor,
            ):
                cursor.execute(
                    "UPDATE connections SET settings_json=:body WHERE connection_id=:id",
                    body='{"endpoint":"https://changed.invalid"}',
                    id=created.connection_id,
                )
                with self.assertRaises(ConnectionValidationError):
                    session.connections.get_active_with_event_revision(created.connection_id)
                raise _RollbackRequested

    def test_later_disable_fact_fences_a_still_active_projection(self):
        with self.connections() as session:
            created = self.create(session)
            with session.transactions.transaction():
                session.events.append(
                    event_type=CONNECTION_DISABLED_EVENT_TYPE,
                    source=CONNECTION_EVENT_SOURCE,
                    actor_id="operator",
                    payload=connection_disabled_payload(
                        connection_id=created.connection_id, origin=self.origin
                    ),
                )
            with self.assertRaises(ConnectionValidationError):
                session.connections.get_active_with_event_revision(created.connection_id)

    def test_read_uses_one_snapshot_across_concurrent_disable(self):
        with self.connections() as session:
            created = self.create(session)
        with self.connections() as reader:
            original_get = reader.connections.get

            def read_then_disable(identity):
                record = original_get(identity)
                with self.connections() as writer:
                    writer.lifecycle.disable(
                        connection_id=identity, origin=self.origin, actor_id=None
                    )
                return record

            with patch.object(reader.connections, "get", side_effect=read_then_disable):
                self.assertEqual(
                    reader.connections.get_active_with_event_revision(created.connection_id)[0],
                    created,
                )
            with self.assertRaises(ConnectionValidationError):
                reader.connections.get_active_with_event_revision(created.connection_id)

    def test_large_unicode_clobs_keep_empty_strings_null_and_exact_order(self):
        prefix = "é🙂" * 2500
        with self.connections() as session:
            created = [
                self.create(
                    session,
                    connection_id=new_connection_id(),
                    display_name=prefix + suffix,
                    settings={"long": "東京" * 20000, "empty": "", "null": None},
                )
                for suffix in ("z", "é", "a", "A", "🙂")
            ]
        with self.connections() as reader:
            for record in reversed(created):
                self.assertEqual(reader.connections.get(record.connection_id), record)
            actual = tuple(
                record
                for record in reader.connections.list_records()
                if record.connection_type_id == self.snapshot["connection_type_id"]
            )
            self.assertEqual(actual, tuple(sorted(created, key=lambda r: r.display_name)))

    def test_long_type_identifiers_do_not_depend_on_native_index_width(self):
        with self.connections() as session:
            record = self.create(session, connection_type_id="fixture." + "t" * 6000)
            selected = self.select(session, record)
        with self.connections() as reader:
            self.assertEqual(
                reader.connections.get_global_default(record.connection_type_id), selected
            )
            self.assertEqual(
                reader.connections.get_active_with_event_revision(record.connection_id)[0], record
            )

    def test_raw_secret_values_are_rejected_before_writing(self):
        with self.connections() as session:
            head = session.events.head_sequence()
            for changes in (
                {"settings": {"api_key": "synthetic-raw-value"}},
                {"secret_refs": {"api_key": "synthetic-raw-value"}},
            ):
                with (
                    self.subTest(changes=tuple(changes)),
                    self.assertRaises(ConnectionValidationError),
                ):
                    self.create(session, **changes)
            self.assertIsNone(session.connections.get(self.snapshot["connection_id"]))
            self.assertEqual(session.events.head_sequence(), head)

    def test_corrupt_json_diagnostic_retains_no_decoder_context(self):
        with self.connections() as session:
            created = self.create(session)
            with (
                self.assertRaises(_RollbackRequested),
                session.transactions.transaction(),
                session.connection.cursor() as cursor,
            ):
                cursor.execute(
                    "UPDATE connections SET settings_json=:body WHERE connection_id=:id",
                    body='{"ordinary":"one","ordinary":"two"}',
                    id=created.connection_id,
                )
                with self.assertRaises(ConnectionValidationError) as captured:
                    session.connections.get(created.connection_id)
                self.assertIsNone(captured.exception.__context__)
                self.assertEqual(str(captured.exception), "persisted connection row is malformed.")
                raise _RollbackRequested

    def test_lost_commit_ack_retains_one_connection_and_canonical_event(self):
        with (
            self.connections(lost="commit") as session,
            self.assertRaises(TransactionCommitOutcomeUnknownError),
        ):
            self.create(session)
        with self.connections() as reader:
            record, _ = reader.connections.get_active_with_event_revision(
                self.snapshot["connection_id"]
            )
            self.assertEqual(record.settings, self.snapshot["settings"])
            facts = reader.events.list_events_by_type(event_types=(CONNECTION_CREATED_EVENT_TYPE,))
            self.assertEqual(
                sum(event.payload["connection_id"] == record.connection_id for event in facts), 1
            )

    def test_forced_default_index_collision_is_rejected_before_mutation(self):
        from branespace.data_layer.oracle.governance.connections import store as connections

        with self.connections() as session:
            first = self.create(session)
            second = self.create(
                session, connection_id=new_connection_id(), connection_type_id="fixture.other"
            )
            with (
                self.assertRaises(_RollbackRequested),
                session.transactions.transaction(),
                patch.object(connections, "_type_key", return_value=b"x" * 32),
            ):
                session.connections.set_global_default(
                    connection_type_id=first.connection_type_id, connection_id=first.connection_id
                )
                with self.assertRaises(ConnectionValidationError):
                    session.connections.set_global_default(
                        connection_type_id=second.connection_type_id,
                        connection_id=second.connection_id,
                    )
                self.assertEqual(
                    session.connections.get_global_default(first.connection_type_id).connection_id,
                    first.connection_id,
                )
                raise _RollbackRequested

    def test_concurrent_default_commands_keep_matching_event_and_projection(self):
        with self.connections() as session:
            records = [self.create(session, connection_id=new_connection_id()) for _ in range(2)]
        barrier = Barrier(2, timeout=3)

        def select(record):
            with self.connections() as writer:
                barrier.wait()
                return self.select(writer, record)

        with ThreadPoolExecutor(max_workers=2) as pool:
            futures = [pool.submit(select, record) for record in records]
            for future in futures:
                future.result(timeout=5)
        with self.connections() as reader:
            facts = tuple(
                event
                for event in reader.events.list_events_by_type(
                    event_types=(CONNECTION_DEFAULT_SET_EVENT_TYPE,)
                )
                if event.payload["connection_type_id"] == records[0].connection_type_id
            )
            self.assertEqual(len(facts), 2)
            self.assertEqual(
                reader.connections.get_global_default(records[0].connection_type_id).connection_id,
                facts[-1].payload["connection_id"],
            )

    def test_direct_writes_require_the_owning_transaction(self):
        with self.connections() as session:
            with self.assertRaises(TransactionScopeError):
                session.connections.create(**self.snapshot)
            self.assertIsNone(session.connections.get(self.snapshot["connection_id"]))

    def test_existing_port_parameter_contracts_match(self):
        from branespace.data_layer.oracle.governance.connections.store import OracleConnectionStore

        def shape(method):
            return tuple(
                (name, parameter.kind, parameter.default)
                for name, parameter in inspect.signature(method).parameters.items()
            )

        for interface in (ConnectionStore, ConnectionCurrentReader):
            for name, method in vars(interface).items():
                if name.startswith("_") or not callable(method):
                    continue
                with self.subTest(name=name):
                    self.assertEqual(shape(getattr(OracleConnectionStore, name)), shape(method))
