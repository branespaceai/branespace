"""Actual ordinary boundaries acquire fresh bounded evidence; audits remain explicit."""

import tempfile
import unittest
from contextlib import ExitStack, contextmanager
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

from branespace.data_layer.sqlite.agents.conversation_turns import (
    composition as conversation_session,
)
from branespace.data_layer.sqlite.agents.conversation_turns import provider as conversation
from branespace.data_layer.sqlite.database.manager import connect_existing_database, load_migrations
from branespace.data_layer.sqlite.extensions.configuration import composition as configuration
from branespace.data_layer.sqlite.runtime.initialization import SQLiteCoreStorageBootstrap
from branespace.data_layer.sqlite.runtime.provider_selection import (
    require_admission_chain,
    require_current_session_admission,
)
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from branespace.data_layer.transactions.schema_current import compiled_manifest
from branespace.data_layer.transactions.schema_maintenance import complete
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
from tests.unit.substrate.storage.schema import test_current_maintenance as maintenance


class OrdinaryAdmissionTests(unittest.TestCase):
    @contextmanager
    def admission(self, module, **options):
        with ExitStack() as patches:
            acquire = patches.enter_context(
                patch.object(module, "require_current_session_admission", **options)
            )
            if module is conversation:
                patches.enter_context(
                    patch.object(conversation_session, "require_current_session_admission", acquire)
                )
            yield acquire

    def setUp(self):
        directory = self.enterContext(tempfile.TemporaryDirectory())
        self.path = Path(directory) / "core.sqlite3"
        self.identity = CoreStoreIdentity(str(uuid4()), str(uuid4()), str(uuid4()), "a" * 64)
        self.bootstrap = SQLiteCoreStorageBootstrap(self.path)
        self.bootstrap.initialize(self.identity)
        self.connection = connect_existing_database(self.path)
        self.addCleanup(self.connection.close)
        self.transactions = SQLiteUnitOfWork(self.connection)
        self.revision = CoreStorageRevision(self.identity, 1, "b" * 64, "a" * 64)

    def variants(self, **overrides):
        pins = dict(expected_identity=self.identity, expected_revision=self.revision)
        pins.update(overrides)
        return (
            (
                conversation,
                conversation.SQLiteConversationStorageProvider(self.path, **pins),
                ConversationStorageError,
            ),
            (
                configuration,
                configuration.SQLitePluginConfigurationProvider(self.path, **pins),
                PluginConfigurationStorageError,
            ),
        )

    def test_factory_entry_and_exit_are_three_fresh_exact_boundary_reads(self):
        for module, provider, _ in self.variants():
            with (
                self.subTest(module=module.__name__),
                self.admission(module, wraps=require_current_session_admission) as acquire,
            ):
                with provider.session(readonly=True) as session:
                    self.assertEqual(acquire.call_count, 1)
                    with session.read_snapshot():
                        self.assertEqual(acquire.call_count, 2)
                    self.assertEqual(acquire.call_count, 3)
                    with session.read_snapshot():
                        self.assertEqual(acquire.call_count, 4)
                    self.assertEqual(acquire.call_count, 5)
                for index, call in enumerate(acquire.call_args_list):
                    self.assertEqual(call.kwargs["expected_identity"], self.identity)
                    self.assertEqual(call.kwargs["expected_revision"], self.revision)
                    self.assertEqual(
                        call.kwargs["expected_history"],
                        None if index == 0 else CoreHistoryAdmission(
                            self.identity, self.identity.history_id
                        ),
                    )

    def test_factory_and_exit_failure_never_expose_a_successful_result(self):
        for module, provider, error in self.variants():
            for failing_call in (1, 2, 3):
                calls, reached = [0], []

                def acquire(*args, calls=calls, failing_call=failing_call, **kwargs):
                    calls[0] += 1
                    if calls[0] == failing_call:
                        raise CoreStorageUnavailable("synthetic current admission change")
                    return require_current_session_admission(*args, **kwargs)

                with (
                    self.subTest(module=module.__name__, failing_call=failing_call),
                    self.admission(module, side_effect=acquire),
                ):
                    with self.assertRaises(error), provider.session(readonly=True) as session:
                        reached.append("session")
                        with session.read_snapshot():
                            reached.append("body")
                        reached.append("result")
                    self.assertNotIn("result", reached)
                    self.assertEqual("session" in reached, failing_call != 1)
                    self.assertEqual("body" in reached, failing_call == 3)

    def test_missing_or_incomplete_schema_rejects_new_and_existing_leases(self):
        for mutation in (
            "UPDATE core_schema_current SET complete=0",
            "DELETE FROM core_schema_current",
        ):
            for _, provider, error in self.variants():
                with self.subTest(mutation=mutation, provider=type(provider).__name__):
                    before = dict(
                        self.connection.execute("SELECT * FROM core_schema_current").fetchone()
                    )
                    with provider.session(readonly=True) as session:
                        with session.read_snapshot():
                            pass
                        self.connection.execute(mutation)
                        with self.assertRaises(error), provider.session(readonly=True):
                            self.fail("inadmissible session escaped factory")
                        with self.assertRaises(CoreStorageUnavailable), session.read_snapshot():
                            self.fail("stale lease reused prior proof")
                    columns = tuple(before)
                    self.connection.execute("DELETE FROM core_schema_current")
                    self.connection.execute(
                        f"INSERT INTO core_schema_current ({','.join(columns)}) VALUES "
                        f"({','.join('?' for _ in columns)})",
                        tuple(before.values()),
                    )

    def test_foreign_identity_and_revision_reject_before_session_exposure(self):
        for changes in (
            dict(expected_identity=replace(self.identity, store_id=str(uuid4()))),
            dict(expected_revision=replace(self.revision, revision=2)),
        ):
            for _, provider, error in self.variants(**changes):
                with (
                    self.subTest(changes=changes, provider=type(provider).__name__),
                    self.assertRaises(error),
                    provider.session(readonly=True),
                ):
                    self.fail("wrong captured selection was admitted")

    def test_restore_keeps_exact_history_pin_and_rejects_unpinned_anchored_history(self):
        store, prior, transition = maintenance.CurrentSchemaMaintenanceTests.transition(
            self.connection, self.identity, self.transactions
        )
        with self.transactions.transaction() as scope:
            restored = store.publish(transition, scope=scope)
        for expected in (None, prior, restored):
            for _, provider, error in self.variants(expected_history=expected):
                with self.subTest(history=expected, provider=type(provider).__name__):
                    if expected != restored:
                        with self.assertRaises(error), provider.session(readonly=True):
                            self.fail("restored history adopted without exact pin")
                    else:
                        with provider.session(readonly=True) as session, session.read_snapshot():
                            self.assertEqual(session.history.require_current(restored), restored)

    def test_provider_chain_current_work_is_bounded_and_full_audit_detects_old_corruption(self):
        events = SQLiteEventStore(self.connection)
        manifest = compiled_manifest(load_migrations()).digest
        steps_by_size = []
        first = None
        for size in (1, 10, 100, 1000):
            with self.transactions.transaction() as scope:
                while self.revision.revision <= size:
                    after = replace(
                        self.revision,
                        revision=self.revision.revision + 1,
                        binding_digest=f"{self.revision.revision + 1:064x}",
                    )
                    event = events.append(
                        event_type=CORE_PROVIDER_ADMITTED_EVENT,
                        source=CORE_STORE_EVENT_SOURCE,
                        actor_id="local.node.operator",
                        payload={
                            **after.to_payload(),
                            "previous_binding_digest": self.revision.binding_digest,
                            "migration_digest": manifest,
                        },
                    )
                    first = event if first is None else first
                    self.revision = after
                    complete(
                        self.connection,
                        dialect="sqlite",
                        identity=self.identity,
                        source_event_id=event.id,
                        transactions=self.transactions,
                        scope=scope,
                    )
            statements, steps = [], [0]
            self.connection.set_trace_callback(statements.append)
            self.connection.set_progress_handler(
                lambda steps=steps: steps.__setitem__(0, steps[0] + 1) or 0, 1
            )
            try:
                require_current_session_admission(
                    self.connection,
                    expected_identity=self.identity,
                    expected_revision=self.revision,
                )
            finally:
                self.connection.set_trace_callback(None)
                self.connection.set_progress_handler(None, 0)
            self.assertEqual(
                sum(sql.lstrip().upper().startswith(("WITH", "SELECT")) for sql in statements), 1
            )
            steps_by_size.append(steps[0])
        self.current_work = steps_by_size
        self.assertLessEqual(max(steps_by_size[1:]), steps_by_size[0] + 40)
        require_admission_chain(self.connection, self.revision, migration_digest=manifest)
        # Simulated out-of-band operator corruption is outside canonical writer custody.
        self.connection.execute("DROP TRIGGER events_no_update")
        self.connection.execute("UPDATE events SET actor_id='foreign' WHERE id=?", (first.id,))
        require_current_session_admission(
            self.connection,
            expected_identity=self.identity,
            expected_revision=self.revision,
        )
        with self.assertRaises(CoreStorageUnavailable):
            require_admission_chain(self.connection, self.revision, migration_digest=manifest)


class OracleStagedAdmissionTests(unittest.TestCase):
    def acquire(self, read):
        from branespace.data_layer.oracle.runtime.history import acquire_current_admission_records

        return acquire_current_admission_records(read=read)

    def test_duplicate_locators_survive_two_set_reads_for_decoder_rejection(self):
        locator = dict(record_role="storage_initialization", record_key=str(uuid4()), record_position=0)
        calls = []
        payload = dict(locator, storage_e_id=locator["record_key"])

        def read(sql, parameters):
            calls.append((sql, parameters))
            return (locator, locator) if len(calls) == 1 else (payload, payload)

        self.assertEqual(self.acquire(read), (payload, payload))
        self.assertEqual(len(calls), 2)
        self.assertEqual(sum(value == locator["record_key"] for value in calls[1][1].values()), 2)

    def test_unbounded_or_malformed_locators_reject_before_payload_read(self):
        locator = dict(record_role="storage_initialization", record_key=str(uuid4()), record_position=0)
        for values in (
            (), (locator,) * 65,
            (dict(locator, record_role="foreign"),),
            (dict(locator, record_key="é" * 257),),
            (dict(locator, record_position=2**63),),
            (dict(locator, unexpected=1),),
        ):
            with self.subTest(values=len(values)):
                calls = []

                def read(sql, parameters, calls=calls, values=values):
                    calls.append(sql)
                    return values

                with self.assertRaises(CoreStorageUnavailable):
                    self.acquire(read)
                self.assertEqual(len(calls), 1)

    def test_payload_failure_and_missing_row_never_return_partial_evidence(self):
        locator = dict(record_role="storage_initialization", record_key=str(uuid4()), record_position=0)
        for failure in (OSError("synthetic payload failure"), None):
            calls = []

            def read(sql, parameters, calls=calls, failure=failure):
                calls.append(sql)
                if len(calls) == 1:
                    return (locator,)
                if failure is not None:
                    raise failure
                return ()

            with self.subTest(failure=failure), self.assertRaises(
                OSError if failure is not None else CoreStorageUnavailable
            ):
                self.acquire(read)
            self.assertEqual(len(calls), 2)
