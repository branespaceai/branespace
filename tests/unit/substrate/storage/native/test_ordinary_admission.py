"""Actual ordinary boundaries acquire fresh bounded evidence; audits remain explicit."""

import importlib.util
import sqlite3
import tempfile
import unittest
from contextlib import ExitStack, closing, contextmanager
from dataclasses import replace
from itertools import product
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

from branespace.data_layer.common.transactions.schema_current import compiled_manifest
from branespace.data_layer.common.transactions.schema_current.maintenance import complete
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
from branespace.data_layer.sqlite.transactions.resources import SQLiteConnectionOwner
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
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
from branespace.kernel.ports.substrate.transactions import (
    TransactionAdmissionBusy,
    TransactionError,
    TransactionOutcomeUnknownError,
)
from tests.unit.substrate.storage.schema import test_current_maintenance as maintenance


class SQLiteWriterReleaseTests(unittest.TestCase):
    def setUp(self):
        directory = self.enterContext(tempfile.TemporaryDirectory())
        self.path = Path(directory) / "refusal.sqlite3"
        self.identity = CoreStoreIdentity(str(uuid4()), str(uuid4()), str(uuid4()), "a" * 64)
        SQLiteCoreStorageBootstrap(self.path).initialize(self.identity)
        self.holder = self.enterContext(closing(sqlite3.connect(self.path, isolation_level=None)))

    def provider(self, pooled):
        pool = SQLiteConnectionOwner(self.path) if pooled else None
        if pool is not None:

            def close_pool():
                if pool.state().cleanup_failures:
                    with self.assertRaises(CoreStorageUnavailable):
                        pool.close()
                else:
                    pool.close()

            self.addCleanup(close_pool)
        return conversation.SQLiteConversationStorageProvider(
            self.path, expected_identity=self.identity, connection_owner=pool
        )

    def break_transport_exit(self, stack, pool):
        from branespace.data_layer.sqlite.database import manager

        target, name = (pool._owner, "_opener") if pool else (manager, "closing")
        open_transport = getattr(target, name)

        @contextmanager
        def lost_acknowledgement(*args):
            try:
                with open_transport(*args) as connection:
                    yield connection
            finally:
                raise OSError("SQLite transport close was unconfirmed")

        stack.enter_context(patch.object(target, name, lost_acknowledgement))

    @staticmethod
    def writer(owner, *, phase, defer):
        if phase:
            return owner.admitted_transaction(defer_unstarted=defer)
        return owner.admission_transaction() if defer else owner.transaction()

    def test_refusal_is_retryable_only_after_native_retirement_and_transport_release(self):
        for pooled, phase, defer, fault in product(
            (False, True), (False, True), (False, True), (None, "retirement", "transport")
        ):
            with (
                self.subTest(pooled=pooled, phase=phase, defer=defer, fault=fault),
                ExitStack() as stack,
            ):
                provider = self.provider(pooled)
                pool = provider.connection_owner
                if fault == "transport":
                    self.break_transport_exit(stack, pool)
                entry = provider.phase_session if phase else provider.session
                expected = TransactionOutcomeUnknownError if fault else TransactionAdmissionBusy
                refused = None
                with (
                    self.assertRaises(expected) as caught,
                    entry(wait_for_locks=False) as owner,
                ):
                    session = owner._session if phase else owner
                    self.holder.execute("BEGIN IMMEDIATE").close()
                    stack.callback(self.holder.rollback)
                    boundary = self.writer(owner, phase=phase, defer=defer)
                    try:
                        with boundary:
                            self.fail("Refused writer entered its body")
                    except TransactionAdmissionBusy as error:
                        refused = error
                        if phase:
                            self.assertTrue(owner.writer_admission_refused(error))
                            self.assertFalse(
                                owner.writer_admission_refused(
                                    TransactionAdmissionBusy("another writer")
                                )
                            )
                        if fault == "retirement":
                            stack.enter_context(
                                patch.object(session.transactions, "retire", return_value=False)
                            )
                        if fault == "transport" and pooled:
                            session._connection._lease.discard()
                        raise
                self.assertIsNotNone(refused)
                self.assertEqual(session._fact_cleanup_receipt.confirmed, fault is None)
                if phase:
                    self.assertEqual(owner.closed_cleanup_confirmed, fault is None)
                if fault is None:
                    self.assertIs(caught.exception, refused)
                if pooled and fault == "transport":
                    self.assertEqual(pool.state().cleanup_failures, 1)

    def test_later_read_or_write_cannot_release_a_replayed_refusal(self):
        for pooled in (False, True):
            for phase in (False, True):
                for writer in (False, True):
                    with self.subTest(pooled=pooled, phase=phase, writer=writer):
                        provider = self.provider(pooled)
                        entry = provider.phase_session if phase else provider.session
                        with (
                            self.assertRaises(TransactionError) as caught,
                            entry(wait_for_locks=False) as owner,
                        ):
                            session = owner._session if phase else owner
                            self.holder.execute("BEGIN IMMEDIATE").close()
                            try:
                                boundary = self.writer(owner, phase=phase, defer=True)
                                with (
                                    self.assertRaises(TransactionAdmissionBusy) as refused,
                                    boundary,
                                ):
                                    self.fail("Refused writer entered its body")
                            finally:
                                self.holder.rollback()
                            if phase:
                                next_boundary = (
                                    owner.admitted_transaction if writer else owner.admitted_read
                                )
                            else:
                                next_boundary = (
                                    session.transaction if writer else session.read_snapshot
                                )
                            with next_boundary():
                                pass
                            raise refused.exception
                        self.assertIs(type(caught.exception), TransactionError)
                        self.assertFalse(session._fact_cleanup_receipt.confirmed)
                        if phase:
                            self.assertFalse(owner.closed_cleanup_confirmed)

    def test_refused_second_writer_cannot_make_previous_work_retryable(self):
        with (
            self.assertRaises(TransactionError) as caught,
            self.provider(True).phase_session(wait_for_locks=False) as owner,
        ):
            with owner.admitted_transaction():
                pass
            self.holder.execute("BEGIN IMMEDIATE").close()
            try:
                with owner.admitted_transaction():
                    self.fail("An externally blocked second writer entered its body")
            except TransactionAdmissionBusy as error:
                self.assertFalse(owner.writer_admission_refused(error))
                raise
            finally:
                self.holder.rollback()
        self.assertIs(type(caught.exception), TransactionError)
        self.assertFalse(owner.closed_cleanup_confirmed)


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
                        None
                        if index == 0
                        else CoreHistoryAdmission(self.identity, self.identity.history_id),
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


@unittest.skipUnless(importlib.util.find_spec("oracledb"), "requires the optional Oracle driver")
class OracleStagedAdmissionTests(unittest.TestCase):
    """The fresh set preserves raw evidence and rejects an incomplete native result."""

    def acquire(self, read):
        from branespace.data_layer.oracle.runtime.history import acquire_current_admission_records

        return acquire_current_admission_records(read=read)

    @staticmethod
    def record(role="storage_initialization", key=None, position=0, **values):
        from branespace.data_layer.oracle.runtime.history import _CURRENT_ADMISSION_COLUMNS

        return {
            **{column.rpartition(" AS ")[2]: None for column in _CURRENT_ADMISSION_COLUMNS},
            "record_role": role,
            "record_key": key,
            "record_position": position,
            **values,
        }

    def audit(self, count, **values):
        return self.record("storage_locator_audit", position=count, **values)

    def test_queue_snapshot_and_claim_bind_each_parts_deletion_scope_independently(self):
        from branespace.data_layer.common.agent_custody.inputs.personal_reads import input_query
        from branespace.data_layer.common.agent_custody.inputs.snapshot import queue_heads_query
        from branespace.data_layer.common.agent_custody.turns.graph import _Native
        from branespace.kernel.domain.governance.identity import PrincipalScope

        native = _Native("oracle")
        session_id = str(uuid4())
        principal = PrincipalScope(str(uuid4()), str(uuid4()))
        heads_sql, heads = queue_heads_query(native, session_id, principal, True, "NULL")
        for claim in (False, True):
            with self.subTest(claim=claim):
                ctes, selection, _, inputs, _ = input_query(
                    native,
                    principal,
                    (),
                    session_id,
                    joined_links=True,
                    include_claim_command=claim,
                )
                self.assertTrue(heads.keys().isdisjoint(inputs), heads.keys() & inputs.keys())
                for sql, bindings in ((heads_sql, heads), (ctes + selection, inputs)):
                    for value in (principal.principal_id, principal.private_space_id):
                        (key,) = [name for name, bound in bindings.items() if bound == value]
                        self.assertIn(native.bind(key), sql)

    def test_duplicate_locators_and_raw_payload_survive_one_read_for_decoder_rejection(self):
        key = str(uuid4())
        payload = self.record(key=key, storage_e_id=key, storage_e_payload_json='{"x":1,"x":2}')
        duplicate = dict(payload)
        calls = []

        def read(sql, parameters):
            calls.append((sql, parameters))
            return payload, duplicate, self.audit(2)

        result = self.acquire(read)
        self.assertEqual(result, (payload, duplicate))
        self.assertIs(result[0], payload)
        self.assertIs(result[1], duplicate)
        self.assertEqual(result[0]["storage_e_payload_json"], '{"x":1,"x":2}')
        self.assertEqual(len(calls), 1)

    def test_missing_duplicate_dirty_or_overflow_audit_refuses_complete_result(self):
        payload = self.record(key=str(uuid4()))
        for label, values in (
            ("missing", (payload,)),
            ("duplicate", (payload, self.audit(1), self.audit(1))),
            ("empty", (self.audit(0),)),
            ("overflow", (*((payload,) * 65), self.audit(65))),
            ("boolean_count", (payload, self.audit(True))),
            ("nonintegral_count", (payload, self.audit(1.5))),
            ("key", (payload, self.audit(1, record_key="unexpected"))),
            ("payload", (payload, self.audit(1, storage_e_payload_json="{}"))),
        ):
            with self.subTest(case=label):
                calls = []

                def read(sql, parameters, calls=calls, values=values):
                    calls.append(sql)
                    return values

                with self.assertRaises(CoreStorageUnavailable):
                    self.acquire(read)
                self.assertEqual(len(calls), 1)

    def test_malformed_columns_and_locator_coordinates_refuse_the_whole_result(self):
        payload = self.record(key=str(uuid4()))
        missing = dict(payload)
        del missing["storage_e_id"]
        for label, changed in (
            ("not_record", None),
            ("missing_column", missing),
            ("extra_column", dict(payload, unexpected=1)),
            ("unknown_role", dict(payload, record_role="foreign")),
            ("nontext_role", dict(payload, record_role=None)),
            ("key_bytes", dict(payload, record_key="é" * 257)),
            ("nontext_key", dict(payload, record_key=1)),
            ("position_overflow", dict(payload, record_position=2**63)),
            ("position_underflow", dict(payload, record_position=-(2**63) - 1)),
            ("boolean_position", dict(payload, record_position=True)),
        ):
            calls = []

            def read(sql, parameters, calls=calls, changed=changed):
                calls.append(sql)
                return changed, self.audit(1)

            with self.subTest(case=label), self.assertRaises(CoreStorageUnavailable):
                self.acquire(read)
            self.assertEqual(len(calls), 1)

    def test_missing_or_extra_payload_row_never_returns_partial_evidence(self):
        payload = self.record(key=str(uuid4()))
        for values in (
            (self.audit(1),),
            (payload, self.audit(2)),
            (payload, dict(payload), self.audit(1)),
        ):
            calls = []

            def read(sql, parameters, calls=calls, values=values):
                calls.append(sql)
                return values

            with self.subTest(rows=len(values)), self.assertRaises(CoreStorageUnavailable):
                self.acquire(read)
            self.assertEqual(len(calls), 1)

    def test_absent_target_remains_a_null_payload_row_for_the_original_decoder(self):
        missing = self.record(key=str(uuid4()))
        calls = []

        def read(sql, parameters):
            calls.append(sql)
            return missing, self.audit(1)

        self.assertEqual(self.acquire(read), (missing,))
        self.assertEqual(len(calls), 1)

    def test_native_read_failure_propagates_without_retry_or_partial_evidence(self):
        failure, calls = OSError("synthetic native failure"), []

        def read(sql, parameters):
            calls.append(sql)
            raise failure

        with self.assertRaises(OSError) as refused:
            self.acquire(read)
        self.assertIs(refused.exception, failure)
        self.assertEqual(len(calls), 1)


class NativeOwnershipReadProgramTests(unittest.TestCase):
    def test_dynamic_statement_reader_replacement_ends_fixed_ownership_eligibility(self):
        from importlib import import_module

        from branespace.data_layer.common.agent_custody.turns.private_owner import (
            private_session_readers_current,
        )

        for dialect, driver in (
            ("oracle", "oracledb"),
            ("mysql", "pymysql"),
            ("sqlserver", "pyodbc"),
        ):
            with self.subTest(dialect=dialect):
                if importlib.util.find_spec(driver) is None:
                    continue
                native = import_module(
                    f"branespace.data_layer.{dialect}.agents.conversations.metadata"
                )
                statements = import_module(f"branespace.data_layer.{dialect}.database.statements")
                configuration = native._PRIVATE_SESSION_READERS
                metadata_class, ownership_class = (item[0] for item in configuration[0][:2])
                connection, transactions = object(), object()
                ownership = object.__new__(ownership_class)
                ownership._connection, ownership._transactions = connection, transactions
                ownership._local_identity = None
                metadata = metadata_class(connection, transactions, ownership)
                self.assertTrue(private_session_readers_current(metadata, configuration))
                with patch.object(statements, "rows", wraps=statements.rows):
                    self.assertFalse(private_session_readers_current(metadata, configuration))
                self.assertTrue(private_session_readers_current(metadata, configuration))
