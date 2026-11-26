"""Construction and abandoned cleanup keep native credentials out of effects/logs."""

import importlib.util
import unittest
from contextlib import contextmanager
from unittest.mock import MagicMock, Mock, patch


@unittest.skipUnless(importlib.util.find_spec("oracledb"), "requires the optional Oracle driver")
class OracleTextParameterTests(unittest.TestCase):
    def test_bounded_stream_fetches_batches_and_closes_on_partial_consumption(self):
        from types import SimpleNamespace
        from unittest.mock import MagicMock

        from branespace.data_layer.oracle.database.statements import iter_rows

        cursor = MagicMock()
        cursor.__enter__.return_value = cursor
        cursor.description = (SimpleNamespace(name="POSITION"),)
        cursor.fetchmany.side_effect = [[(i,) for i in range(64)], [(64,)], []]
        connection = Mock(cursor=Mock(return_value=cursor))
        stream = iter_rows(connection, "SELECT fixture")
        self.assertEqual(next(stream), {"position": 0})
        cursor.fetchmany.assert_called_once_with(64)
        stream.close()
        cursor.__exit__.assert_called_once()
        cursor.__iter__.assert_not_called()
        cursor.reset_mock()
        cursor.fetchmany.side_effect = [[(i,) for i in range(64)], [(64,)], []]
        self.assertEqual(
            tuple(iter_rows(connection, "SELECT fixture")),
            tuple({"position": i} for i in range(65)),
        )
        self.assertEqual(cursor.fetchmany.call_count, 3)
        cursor.__exit__.assert_called_once()

    def test_short_nonempty_text_uses_value_binds_without_mutating_parameters(self):
        from branespace.data_layer.oracle.database.statements import _read_parameters

        for value in ("synthetic   ", "x" * 4000, "🪐" * 1000, None):
            for parameters, names in (({"text": value}, ("text",)), ([value], ("1",))):
                with self.subTest(value_length=None if value is None else len(value), names=names):
                    connection = Mock()
                    result = _read_parameters(connection, parameters, names)
                    self.assertEqual(result, parameters)
                    self.assertIsNot(result, parameters)
                    connection.createlob.assert_not_called()

    def test_empty_and_long_text_keep_temporary_lob_semantics(self):
        from oracledb import DB_TYPE_CLOB

        from branespace.data_layer.oracle.database.statements import _read_parameters

        for value in ("", "x" * 4001, "🪐" * 1001):
            with self.subTest(value_length=len(value)):
                connection = Mock()
                parameters = {"text": value}
                result = _read_parameters(connection, parameters, ("text",))
                connection.createlob.assert_called_once_with(DB_TYPE_CLOB, value)
                self.assertIs(result["text"], connection.createlob.return_value)
                self.assertEqual(parameters, {"text": value})


@unittest.skipUnless(importlib.util.find_spec("oracledb"), "requires the optional Oracle driver")
class OracleObservedReadTests(unittest.TestCase):
    """Native ownership bridge; real-store behavior is covered by the shared contract."""

    def setUp(self):
        from types import SimpleNamespace

        from branespace.data_layer.oracle.transactions import unit_of_work

        self.connection = SimpleNamespace(autocommit=False, transaction_in_progress=False)
        self.connection.rollback = lambda: setattr(
            self.connection, "transaction_in_progress", False
        )
        self.owner = unit_of_work.OracleUnitOfWork(self.connection)
        self.native = ["fixture-native-transaction", 10]
        self.witness = self.enterContext(
            patch.object(self.owner, "_native_witness", side_effect=lambda: tuple(self.native))
        )
        self.enterContext(
            patch.object(
                unit_of_work,
                "execute",
                side_effect=lambda *args: setattr(self.connection, "transaction_in_progress", True),
            )
        )

    def phase(self):
        from types import SimpleNamespace
        from uuid import uuid4

        from branespace.data_layer.oracle.agents.composition.session import (
            OracleConversationSession,
        )
        from branespace.data_layer.transactions.admission import CurrentStorageObservation
        from branespace.kernel.domain.extensions.preparation_changes import (
            ProfilePreparationChangeCursor,
        )
        from branespace.kernel.domain.substrate.storage import (
            CoreHistoryAdmission,
            CoreStoreIdentity,
        )

        identity = CoreStoreIdentity(*(str(uuid4()) for _ in range(3)), "a" * 64)
        history = CoreHistoryAdmission(identity, identity.history_id)
        observation = CurrentStorageObservation(
            history,
            None,
            ProfilePreparationChangeCursor(
                identity.store_id, identity.history_id, 0, None, None, None
            ),
        )
        session = SimpleNamespace(
            transactions=self.owner,
            _connection=self.connection,
            _expected_revision=None,
            _expected_history=history,
            _require_read_participants=Mock(),
            _idle_proof=None,
        )
        return OracleConversationSession.observation_phase(
            session,
            lambda scope: (observation, "facts"),
            lambda cursor: observation,
        )

    def test_getters_share_snapshot_but_checkpoints_and_exit_observe_native_state(self):
        with self.phase():
            self.witness.reset_mock()
            for _ in range(20):
                with self.owner.coherent_read():
                    self.owner.require_readable(self.connection)
            self.witness.assert_not_called()
            phase = self.owner._storage_phase
            checkpoint = phase.checkpoint(None)
            phase.require_unchanged(None, checkpoint)
            self.assertEqual(self.witness.call_count, 2)
        self.assertEqual(
            self.witness.call_count, 3
        )  # Immediate snapshot exit consumes the final phase check.

    def test_changed_native_transaction_is_withheld_at_the_phase_boundary(self):
        from branespace.kernel.ports.substrate.transactions import TransactionScopeError

        with self.assertRaises(TransactionScopeError), self.phase():
            self.native[0] = "different-native-transaction"
            with self.owner.coherent_read():
                self.owner.require_readable(self.connection)
        self.assertTrue(self.owner._observation_retired)

    def test_snapshot_step_change_cannot_be_hidden_by_rolled_back_rows(self):
        from branespace.kernel.ports.substrate.transactions import TransactionScopeError

        with self.assertRaises(TransactionScopeError), self.phase():
            phase = self.owner._storage_phase
            checkpoint = phase.checkpoint(None)
            self.native[1] += 1
            self.owner.require_readable(self.connection)
            phase.require_unchanged(None, checkpoint)
        self.assertTrue(self.owner._observation_retired)

    def test_foreign_local_owner_retires_snapshot_without_native_query(self):
        from branespace.kernel.ports.substrate.transactions import TransactionScopeError

        with self.assertRaises(TransactionScopeError), self.phase():
            phase = self.owner._storage_phase
            self.witness.reset_mock()
            phase.session.transactions = object()
            try:
                with self.assertRaises(TransactionScopeError):
                    self.owner.require_readable(self.connection)
            finally:
                phase.session.transactions = self.owner
            self.witness.assert_not_called()
        self.assertTrue(self.owner._observation_retired)

    def test_foreign_thread_cannot_retire_an_owned_snapshot_or_query_native_state(self):
        import threading

        from branespace.kernel.ports.substrate.transactions import TransactionScopeError

        failures = []

        def foreign_read():
            try:
                self.owner.require_readable(self.connection)
            except TransactionScopeError as error:
                failures.append(error)

        with self.phase():
            self.witness.reset_mock()
            thread = threading.Thread(target=foreign_read)
            thread.start()
            thread.join(timeout=2)
            self.assertFalse(thread.is_alive())
            self.assertEqual(len(failures), 1)
            self.assertFalse(self.owner._observation_retired)
            self.witness.assert_not_called()
            self.owner.require_readable(self.connection)

    def test_ordinary_snapshots_still_check_each_getter_and_exit(self):
        with self.owner.read_snapshot():
            self.witness.reset_mock()
            with self.owner.coherent_read():
                self.owner.require_readable(self.connection)
            self.assertEqual(self.witness.call_count, 2)
        self.assertEqual(self.witness.call_count, 3)

    def test_unowned_read_retires_participant_before_any_native_query(self):
        from branespace.kernel.ports.substrate.transactions import TransactionScopeError

        with self.assertRaises(TransactionScopeError):
            self.owner.require_readable(self.connection)
        self.assertTrue(self.owner._observation_retired)
        with self.assertRaises(TransactionScopeError), self.owner.read_snapshot():
            self.fail("An unowned read participant was reused.")
        self.witness.assert_not_called()


@unittest.skipUnless(importlib.util.find_spec("oracledb"), "requires the optional Oracle driver")
class OracleConnectionOwnershipTests(unittest.TestCase):
    def setUp(self):
        from branespace.data_layer.oracle.database import connection

        self.adapter = connection
        self.password = ["synthetic-private-credential"]
        self.secret = Mock(side_effect=lambda: self.password[0])
        self.destination = connection.OracleDestination(
            "127.0.0.1",
            1521,
            "synthetic",
            "BRANE_RUNTIME",
            "BRANE_OWNER",
            password=self.secret,
            local_tcp=True,
        )
        self.owner = connection.OracleConnectionOwner(self.destination)
        self.opened = []

        def connect(**parameters):
            from types import SimpleNamespace

            native = SimpleNamespace(autocommit=False, transaction_in_progress=False)
            native.close = Mock()
            native.is_healthy = Mock(return_value=True)
            self.opened.append(native)
            return native

        self.connect = self.enterContext(patch("oracledb.connect", side_effect=connect))
        self.prepare = self.enterContext(patch.object(connection, "_prepare_connection"))

    def borrow(self, *, owner=None, readonly=True, confirmation=False):
        return self.adapter.open_connection(
            self.destination,
            connection_owner=owner or self.owner,
            cleanup_receipt=self.cleanup,
            readonly=readonly,
            confirmation=confirmation,
        )

    def unit(self, native):
        from branespace.data_layer.oracle.transactions.unit_of_work import OracleUnitOfWork

        return OracleUnitOfWork(native)

    def clean_call(self, *, readonly=True):
        self.cleanup = self.adapter.OracleCleanupReceipt()
        with self.borrow(readonly=readonly) as native:
            self.cleanup.transactions = self.unit(native)
            raw = native.native_for_validation()
        self.assertTrue(self.cleanup.confirmed)
        return raw

    def test_unused_owner_is_lazy_and_close_is_idempotent(self):
        self.owner.close()
        self.owner.close()
        self.secret.assert_not_called()
        self.connect.assert_not_called()

    def test_read_and_writer_share_transport_but_release_retires_the_old_uow(self):
        first = self.clean_call()
        previous = self.cleanup.transactions
        self.assertTrue(previous._observation_retired)
        self.assertIs(self.clean_call(readonly=False), first)
        self.assertEqual(self.connect.call_count, 1)
        self.assertEqual(self.secret.call_count, 2)
        self.assertEqual(self.prepare.call_count, 2)
        self.owner.close()
        first.close.assert_called_once()

    def test_only_confirmed_native_prebody_busy_returns_the_physical_connection(self):
        from types import SimpleNamespace

        from oracledb import DatabaseError

        from branespace.kernel.ports.substrate.transactions import TransactionAdmissionBusy

        first = self.clean_call()
        first.rollback = Mock()
        first.cursor = MagicMock()

        def native_execute(sql, *_args, **_options):
            if "core_write_serialization" in sql:
                raise DatabaseError(SimpleNamespace(code=54))

        cursor = first.cursor.return_value
        cursor.__enter__.return_value = cursor
        cursor.execute.side_effect = native_execute
        self.cleanup = self.adapter.OracleCleanupReceipt()
        with self.assertRaises(TransactionAdmissionBusy), self.borrow(readonly=False) as connection:
            unit = self.cleanup.transactions = self.unit(connection)
            with unit.transaction(defer_unstarted=True):
                self.fail("Busy writer entered its body")
        first.rollback.assert_called_once()
        self.assertTrue(self.cleanup.confirmed)
        self.assertIs(self.clean_call(), first)
        self.assertEqual(self.connect.call_count, 1)
        with self.assertRaises(TransactionAdmissionBusy), self.borrow(readonly=False) as connection:
            self.cleanup.transactions = self.unit(connection)
            raise TransactionAdmissionBusy("unattested")
        first.close.assert_called_once()
        self.assertIsNot(self.clean_call(), first)
        self.assertEqual(self.connect.call_count, 2)
        self.owner.close()

    def test_unattested_or_escaping_failure_discards(self):
        self.cleanup = self.adapter.OracleCleanupReceipt()
        with self.borrow() as first:
            first_raw = first.native_for_validation()
        first_raw.close.assert_called_once()
        self.cleanup = self.adapter.OracleCleanupReceipt()
        with self.assertRaisesRegex(ValueError, "body"), self.borrow() as second:
            self.cleanup.transactions = self.unit(second)
            second_raw = second.native_for_validation()
            raise ValueError("body")
        second_raw.close.assert_called_once()
        self.owner.close()

    def test_caught_uncertain_transaction_cannot_return_to_idle(self):
        self.cleanup = self.adapter.OracleCleanupReceipt()
        with self.borrow() as first:
            self.cleanup.transactions = self.unit(first)
            self.cleanup.transactions._uncertain = True
            first_raw = first.native_for_validation()
        self.assertFalse(self.cleanup.confirmed)
        first_raw.close.assert_called_once()
        self.assertIsNot(self.clean_call(), first_raw)
        self.owner.close()

    def test_cleanup_failure_preserves_body_result_and_fences_owner(self):
        from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable

        self.cleanup = self.adapter.OracleCleanupReceipt()
        with self.borrow() as first:
            self.cleanup.transactions = self.unit(first)
            first.native_for_validation().is_healthy.side_effect = OSError("private native detail")
            acknowledged = "committed"
        self.assertEqual(acknowledged, "committed")
        self.assertFalse(self.cleanup.confirmed)
        self.assertEqual(self.owner.state().cleanup_failures, 1)
        with self.assertRaises(CoreStorageUnavailable):
            self.clean_call()
        with self.assertRaises(CoreStorageUnavailable):
            self.owner.close()

    def test_close_failure_is_latched_without_replacing_acknowledged_result(self):
        from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable

        self.cleanup = self.adapter.OracleCleanupReceipt()
        with self.borrow() as native:
            native.native_for_validation().close.side_effect = OSError("private native detail")
            acknowledged = "committed"
        self.assertEqual(acknowledged, "committed")
        self.assertEqual(self.owner.state().failed_closures, 1)
        with self.assertRaises(CoreStorageUnavailable):
            self.owner.close()

    def test_credential_change_renews_binding_without_reusing_old_connection(self):
        first = self.clean_call()
        self.password[0] = "synthetic-replacement-credential"
        second = self.clean_call()
        self.assertIsNot(second, first)
        first.close.assert_called_once()
        self.owner.close()

    def test_fresh_trust_contents_replace_transport_but_context_identity_does_not(self):
        from types import SimpleNamespace

        def context(certificate):
            return SimpleNamespace(
                minimum_version=1,
                maximum_version=2,
                verify_mode=2,
                check_hostname=True,
                get_ca_certs=lambda **_: [certificate],
            )

        with patch.object(
            self.adapter,
            "_tls_context",
            side_effect=[
                context(b"synthetic-trust-a"),
                context(b"synthetic-trust-a"),
                context(b"synthetic-trust-b"),
            ],
        ):
            first = self.clean_call()
            self.assertIs(self.clean_call(), first)
            self.assertIsNot(self.clean_call(), first)
        self.assertEqual(self.connect.call_count, 2)
        first.close.assert_called_once()
        self.owner.close()

    def test_foreign_destination_and_closed_owner_fail_before_credential_access(self):
        from dataclasses import replace

        from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable
        from branespace.kernel.ports.agents.conversation_storage import ConversationStorageError

        self.cleanup = self.adapter.OracleCleanupReceipt()
        with (
            self.assertRaises(ConversationStorageError),
            self.adapter.open_connection(
                replace(self.destination, namespace="OTHER_OWNER"),
                connection_owner=self.owner,
                cleanup_receipt=self.cleanup,
            ),
        ):
            self.fail("foreign destination borrowed selected resources")
        self.owner.close()
        with self.assertRaises(CoreStorageUnavailable), self.borrow():
            self.fail("closed owner borrowed")
        self.secret.assert_not_called()

    def test_replaced_provider_destination_cannot_borrow_the_retained_owner(self):
        from dataclasses import replace

        from branespace.data_layer.oracle.agents.composition.provider import (
            OracleConversationProofProvider,
        )
        from branespace.kernel.ports.agents.conversation_storage import ConversationStorageError

        provider = OracleConversationProofProvider(
            self.destination, "synthetic-store", connection_owner=self.owner
        )
        for changes in ({"namespace": "OTHER_OWNER"}, {"service_name": "OTHER_SERVICE"}):
            changed = replace(provider, destination=replace(self.destination, **changes))
            with (
                self.subTest(changes=changes),
                self.assertRaises(ConversationStorageError),
                changed.session(readonly=True),
            ):
                self.fail("foreign provider borrowed the retained owner's database")
        self.secret.assert_not_called()
        self.connect.assert_not_called()
        self.prepare.assert_not_called()
        self.owner.close()

    def test_configured_owner_rejects_changed_or_omitted_revision_and_history_pins(self):
        from dataclasses import replace

        from branespace.data_layer.oracle.agents.composition.provider import (
            OracleConversationProofProvider,
        )
        from branespace.kernel.ports.agents.conversation_storage import ConversationStorageError

        revision, history = object(), object()
        owner = self.adapter.OracleConnectionOwner(
            self.destination, expected_revision=revision, expected_history=history
        )
        self.addCleanup(owner.close)
        provider = OracleConversationProofProvider(
            self.destination, "store", revision, history, connection_owner=owner
        )
        owner.require_selection(self.destination, revision, history)
        for changes in (
            {"expected_revision": None},
            {"expected_revision": object()},
            {"expected_history": None},
            {"expected_history": object()},
        ):
            with (
                self.subTest(changes=changes),
                self.assertRaises(ConversationStorageError),
                replace(provider, **changes).session(readonly=True),
            ):
                self.fail("changed pins borrowed the retained owner")
        self.secret.assert_not_called()
        self.connect.assert_not_called()

    def test_confirmation_borrows_reserved_capacity_and_reader_does_not_retain_it(self):
        from branespace.data_layer.oracle.extensions.preparation_changes import (
            OracleProfilePreparationChangeReader,
        )

        reader = OracleProfilePreparationChangeReader(
            self.destination,
            "synthetic-store",
            connection_owner=self.owner,
        )
        with self.owner.lease(readonly=True) as root:
            with self.owner.lease(readonly=True) as nested:
                with reader._borrow(confirmation=True) as transactions:
                    self.assertEqual(self.owner.state().active, 3)
                    self.assertIsNot(transactions._connection, root.connection)
                    self.assertIsNot(transactions._connection, nested.connection)
                self.assertIsNone(reader._connection)
                self.assertEqual(self.owner.state().active, 2)
                self.owner.finish(nested, self.unit(nested.connection))
            self.owner.finish(root, self.unit(root.connection))
        with reader._borrow() as transactions:
            self.assertIsNotNone(reader._connection)
        self.assertIsNone(reader._connection)
        reader.close()
        self.assertFalse(self.owner.state().closing)
        self.owner.close()

    def test_shared_reader_does_not_block_dependent_confirmations_behind_waiting_root(self):
        from concurrent.futures import ThreadPoolExecutor
        from threading import Barrier, Event, current_thread

        from branespace.data_layer.oracle.extensions.preparation_changes import (
            OracleProfilePreparationChangeReader,
        )
        from branespace.data_layer.oracle.transactions import fixed_reads
        from branespace.kernel.domain.extensions.preparation_changes import (
            ProfilePreparationChangeCursor,
            ProfilePreparationChanges,
        )

        reader = OracleProfilePreparationChangeReader(
            self.destination, "store", connection_owner=self.owner
        )
        self.addCleanup(reader.close)
        self.addCleanup(self.owner.close)
        self.owner._owner._wait_timeout = 0.5
        cursor = ProfilePreparationChangeCursor("store", "history", 0, None, None, None)
        changes = ProfilePreparationChanges(cursor, frozenset(), False, None)
        roots_ready, standalone_started = Barrier(3), Event()

        def confirm(operation, **_kwargs):
            if current_thread().name.startswith("standalone"):
                standalone_started.set()
            with operation._borrow(confirmation=True):
                return changes

        def dependent():
            with self.owner.lease(readonly=True) as root:
                try:
                    roots_ready.wait(timeout=2)
                    self.assertTrue(standalone_started.wait(2))
                    return reader.read(cursor=cursor, runtime_only=True)
                finally:
                    self.owner.finish(root, self.unit(root.connection))

        with (
            patch.object(fixed_reads, "confirm_admission", confirm),
            ThreadPoolExecutor(2, thread_name_prefix="dependent") as roots,
            ThreadPoolExecutor(1, thread_name_prefix="standalone") as other,
        ):
            futures = [roots.submit(dependent) for _ in range(2)]
            roots_ready.wait(timeout=2)
            futures.append(other.submit(reader.read, cursor=cursor, runtime_only=True))
            outcomes = []
            for future in futures:
                try:
                    outcomes.append(future.result(timeout=3))
                except Exception as error:
                    outcomes.append(type(error).__name__)
        self.assertEqual(outcomes, [changes] * 3)
        self.assertEqual(self.owner.state().active, 0)
        self.assertLessEqual(self.owner.state().owned, 5)

    def test_isolated_read_preserves_selection_and_rejects_close_before_release(self):
        from branespace.data_layer.oracle.extensions.preparation_changes import (
            OracleProfilePreparationChangeReader,
        )
        from branespace.kernel.domain.extensions.preparation_changes import (
            ProfilePreparationChangesUnavailable,
        )

        revision, history = object(), object()
        reader = OracleProfilePreparationChangeReader(
            self.destination,
            "store",
            expected_revision=revision,
            expected_history=history,
            connection_owner=self.owner,
        )
        self.addCleanup(reader.close)
        self.addCleanup(self.owner.close)

        def observe(operation, **_kwargs):
            self.assertIsNot(operation, reader)
            self.assertIs(operation._destination, self.destination)
            self.assertEqual(operation._expected_store_id, "store")
            self.assertIs(operation._expected_revision, revision)
            self.assertIs(operation._expected_history, history)
            self.assertIs(operation._connection_owner, self.owner)
            reader.close()
            return object()

        with (
            patch.object(OracleProfilePreparationChangeReader, "_read_with_current_head", observe),
            self.assertRaises(ProfilePreparationChangesUnavailable),
        ):
            reader.read()
        with self.assertRaises(ProfilePreparationChangesUnavailable):
            reader.read()
        self.connect.assert_not_called()

    def test_retained_direct_and_derived_readers_cannot_use_reborrowed_transport(self):
        from branespace.data_layer.oracle.extensions.domain_records import (
            OracleDomainRecordProjectionStore,
        )
        from branespace.data_layer.oracle.relevance.messages import OracleMessageRelevanceSource
        from branespace.kernel.ports.substrate.transactions import TransactionScopeError

        self.cleanup = self.adapter.OracleCleanupReceipt()
        with self.borrow() as first:
            first.native_for_validation().cursor = Mock()
            transactions = self.unit(first)
            self.cleanup.transactions = transactions
            direct = OracleMessageRelevanceSource(first)
            derived = OracleDomainRecordProjectionStore(
                first, transactions=transactions, ownership=Mock()
            ).for_private_scope(object())
            raw = first.native_for_validation()
        self.cleanup = self.adapter.OracleCleanupReceipt()
        with self.borrow() as current:
            self.assertIs(current.native_for_validation(), raw)
            self.cleanup.transactions = self.unit(current)
            with self.assertRaises(TransactionScopeError):
                direct.count()
            with self.assertRaises(TransactionScopeError):
                derived.corpus_revision()
            raw.cursor.assert_not_called()
        self.owner.close()

    def test_escaped_cursor_is_closed_and_its_bound_method_is_revoked(self):
        from branespace.kernel.ports.substrate.transactions import TransactionScopeError

        self.cleanup = self.adapter.OracleCleanupReceipt()
        with self.borrow() as first:
            native_cursor = Mock()
            raw_cursor = Mock(return_value=native_cursor)
            raw_cursor.__self__ = first.native_for_validation()
            native_cursor.execute.__self__ = native_cursor
            first.native_for_validation().cursor = raw_cursor
            self.cleanup.transactions = self.unit(first)
            cursor = first.cursor()
            retained_execute = cursor.execute
            raw = first.native_for_validation()
        native_cursor.close.assert_called_once()
        raw.close.assert_not_called()
        self.cleanup = self.adapter.OracleCleanupReceipt()
        with self.borrow() as current:
            self.cleanup.transactions = self.unit(current)
            self.assertIs(current.native_for_validation(), raw)
            with self.assertRaises(TransactionScopeError):
                retained_execute("SELECT synthetic")
            native_cursor.execute.assert_not_called()
        self.owner.close()

    def test_ordinary_facets_and_logical_readers_share_one_owner(self):
        from types import SimpleNamespace
        from uuid import uuid4

        from branespace.data_layer.oracle.agents.composition import provider as conversations
        from branespace.data_layer.oracle.extensions import composition as configuration
        from branespace.data_layer.oracle.governance.identity import browser_bindings
        from branespace.data_layer.oracle.substrate import statistics
        from branespace.kernel.domain.substrate import storage as identities

        identity = identities.CoreStoreIdentity(*(str(uuid4()) for _ in range(3)), "a" * 64)

        pins = dict(
            expected_revision=identities.CoreStorageRevision(identity, 1, "a" * 64, "a" * 64),
            expected_history=identities.CoreHistoryAdmission(identity, identity.history_id),
        )
        self.owner.close()
        self.owner = self.adapter.OracleConnectionOwner(self.destination, **pins)

        def session(connection, *_args, **_kwargs):
            return SimpleNamespace(
                transactions=self.unit(connection),
                _expected_revision=pins["expected_revision"],
                _expected_history=pins["expected_history"],
                **{
                    name: SimpleNamespace()
                    for name in ("local_identity", "scoped_permissions", "settings")
                },
            )

        @contextmanager
        def snapshot(transactions):
            transactions._reading = True
            try:
                yield
            finally:
                transactions._reading = False

        provider = conversations.OracleConversationProofProvider(
            self.destination, identity.store_id, connection_owner=self.owner, **pins
        )
        settings = configuration.OraclePluginConfigurationProofProvider(
            self.destination, identity.store_id, connection_owner=self.owner, **pins
        )
        stats = statistics.OracleNativeStatsRepository(
            self.destination, expected_identity=identity, connection_owner=self.owner, **pins
        )
        browser = browser_bindings.OracleLocalShellBrowserBindingStore(
            self.destination, identity.store_id, connection_owner=self.owner, **pins
        )
        with (
            # This ownership-only fake has no native cursor. Intercept the
            # selected-owner preparation path as well as _prepare_connection.
            patch.object(self.owner, "_audit_transport"),
            patch.object(self.owner, "_prepare_owned", return_value=None),
            patch.object(conversations, "OracleConversationSession", side_effect=session),
            patch.object(
                conversations,
                "require_current_session_admission",
                return_value=pins["expected_history"],
            ),
            patch.object(configuration, "OraclePluginConfigurationSession", side_effect=session),
            patch.object(
                configuration,
                "require_current_session_admission",
                return_value=pins["expected_history"],
            ),
            patch.object(stats, "_require_identity"),
            patch.object(
                browser_bindings,
                "require_current_session_admission",
                return_value=SimpleNamespace(history_id=identity.history_id, identity=identity),
            ),
            patch(
                "branespace.data_layer.oracle.transactions.unit_of_work.OracleUnitOfWork.read_snapshot",
                snapshot,
            ),
        ):
            with provider.session(readonly=True):
                pass
            with settings.session(readonly=True):
                pass
            with stats._read():
                pass
            with browser._session(readonly=True):
                pass
            reader = settings.preparation_reader()
            with reader._borrow():
                pass
            reader.close()
        self.assertEqual(self.connect.call_count, 1)
        self.assertEqual(self.prepare.call_count, 5)
        self.assertEqual(self.owner.state().active, 0)
        self.assertEqual(self.owner.state().idle, 1)
        self.owner.close()

    def test_native_resource_escape_is_discarded_with_acknowledged_cleanup(self):
        self.cleanup = self.adapter.OracleCleanupReceipt()
        with self.borrow() as connection:
            raw = connection.native_for_validation()
            raw.createlob = Mock(return_value=object())
            self.cleanup.transactions = self.unit(connection)
            connection.createlob("synthetic-type", "synthetic-content")
        self.assertTrue(self.cleanup.confirmed)
        raw.close.assert_called_once()
        self.assertEqual(self.owner.state().cleanup_failures, 0)
        self.assertIsNot(self.clean_call(), raw)
        self.owner.close()

    def test_forced_native_close_is_acknowledged_once_and_cannot_be_reused(self):
        self.cleanup = self.adapter.OracleCleanupReceipt()
        with self.borrow() as connection:
            raw = connection.native_for_validation()
            self.cleanup.transactions = self.unit(connection)
            connection.close()
        raw.close.assert_called_once()
        self.assertFalse(self.cleanup.confirmed)
        self.assertEqual(self.owner.state().cleanup_failures, 0)
        self.assertIsNot(self.clean_call(), raw)
        self.owner.close()

    def test_direct_utility_path_is_one_shot_and_never_constructs_a_pool(self):
        with patch("oracledb.create_pool", side_effect=AssertionError("legacy pool")):
            with self.adapter.open_connection(self.destination) as first:
                pass
            with self.adapter.open_connection(self.destination) as second:
                pass
        self.assertIsNot(first, second)
        first.close.assert_called_once()
        second.close.assert_called_once()
        self.owner.close()


@unittest.skipUnless(importlib.util.find_spec("oracledb"), "requires the optional Oracle driver")
@unittest.skipUnless(importlib.util.find_spec("oracledb"), "requires the optional Oracle driver")
class OracleAuthorizationWriterReplayTests(unittest.TestCase):
    def setUp(self):
        from branespace.data_layer.oracle.tools import authorization_ceremonies as ceremonies
        from branespace.data_layer.oracle.transactions.unit_of_work import (
            OracleUnitOfWork,
            _OracleScope,
        )

        class NativeConnectionFixture:
            autocommit = False
            transaction_in_progress = True
            step = 10
            transaction_id = "fixture-native-transaction"

        self.module = ceremonies
        self.database = NativeConnectionFixture()
        self.enterContext(patch.object(ceremonies, "Connection", NativeConnectionFixture))
        self.transactions = OracleUnitOfWork(self.database)
        self.native_witness = self.enterContext(
            patch.object(
                self.transactions,
                "_native_witness",
                side_effect=lambda: (self.database.transaction_id, self.database.step),
            )
        )
        self.transactions._write_generation = 1
        self.transactions._admission_step = 10
        self.scope = _OracleScope(self.transactions)
        self.scope.native_transaction_id = self.database.transaction_id
        self.transactions._scope = self.scope
        self.store = ceremonies.OracleAuthorizationCeremonyStore(
            self.database,
            transactions=self.transactions,
            require_parents_current=Mock(),
            require_presenter_decision=Mock(),
            require_coordinator_start=Mock(),
        )
        self.replay = self.enterContext(patch.object(ceremonies, "replay_ceremony"))
        self.replay.side_effect = lambda *args, **kwargs: ({"authorization": args[1]}, ())

    def test_historical_replay_reuse_ends_at_first_write_or_scope_exit(self):
        # Explicit history audit is separate from online phase facts. Its pure
        # fold is reusable only while this exact owned writer remains pristine.
        self.replay.side_effect = lambda *args, **kwargs: (
            {"authorization": args[1], "native_step": self.database.step},
            (),
        )
        with self.store.coherent_reads(self.scope):
            original = self.store._read("first")
            repeated = self.store._read("first")
            self.assertEqual(repeated, original)
            self.assertIsNot(repeated, original)
            self.assertEqual(self.store._read("second")[0]["authorization"], "second")
            self.database.step += 1
            changed = self.store._read("first")
            self.assertEqual(changed[0]["native_step"], self.database.step)
            self.assertNotEqual(changed, original)
            self.assertEqual(
                [call.args[1] for call in self.replay.call_args_list],
                ["first", "second", "first"],
            )
            self.assertFalse(self.transactions.observations._values)
        self.assertFalse(self.transactions.observations._values)
        with self.store.coherent_reads(self.scope):
            self.assertEqual(self.store._read("first"), changed)
        self.assertEqual(self.replay.call_count, 4)
        self.scope.outcome = "committed"
        self.transactions._scope = None
        from branespace.kernel.ports.substrate.transactions import TransactionScopeError

        with self.assertRaises(TransactionScopeError), self.store.coherent_reads(self.scope):
            self.store._read("first")
        self.assertEqual(self.replay.call_count, 4)

    def test_dml_and_rollback_never_reuse_a_post_dml_snapshot(self):
        with self.store.coherent_reads(self.scope):
            self.store._read("first")
            # A raw DML statement advances STEP_ID. ROLLBACK TO SAVEPOINT
            # changes rows again without restoring the admission baseline.
            self.database.step += 1
            changed = self.store._read("first")
            rolled_back = self.store._read("first")
            self.assertIsNot(changed, rolled_back)
            self.assertEqual(self.replay.call_count, 3)
            self.assertFalse(self.transactions.observations._values)
            self.assertTrue(self.transactions.observations._disabled)

    def test_repair_and_failure_permanently_disable_reuse_in_this_writer(self):
        from branespace.data_layer.authorization_journal.ceremony.history.ceremony_fold import (
            NativeReplayFold,
        )

        with self.store.coherent_reads(self.scope):
            self.store._read("first")
            self.assertIs(self.replay.call_args.kwargs["fold_factory"], NativeReplayFold)
            self.store._read("first", repair=True)
            self.assertIsNone(self.replay.call_args.kwargs["fold_factory"])
            self.store._read("first")
            self.store._read("first")
        self.assertEqual(self.replay.call_count, 4)
        with self.store.coherent_reads(self.scope):
            self.store._read("first")
            self.replay.side_effect = ValueError("synthetic invalid history")
            with self.assertRaises(ValueError):
                self.store._read("second")
            self.assertFalse(self.transactions.observations._values)
            self.assertTrue(self.transactions.observations._disabled)

    def test_custom_graph_event_or_journal_reads_keep_ordinary_replay(self):
        for target, attribute in (
            (self.store._graph, "operation"),
            (self.store._events, "get_event"),
            (self.store, "_facts"),
        ):
            with (
                self.subTest(attribute=attribute),
                patch.object(target, attribute, Mock()),
                self.store.coherent_reads(self.scope),
            ):
                first = self.store._read("first")
                self.assertIsNot(self.store._read("first"), first)
        self.assertEqual(self.replay.call_count, 6)

    @contextmanager
    def current_phase(self):
        from types import SimpleNamespace

        from branespace.data_layer.transactions.phase import StorageObservationPhase

        # This isolates the native witness bridge. Acquisition/admission and
        # pure current-fact decoding have separate real-store integration tests.
        def active():
            self.transactions.require_active(self.scope)
            return True

        session = SimpleNamespace(_connection=self.database, transactions=self.transactions)
        phase = StorageObservationPhase(
            session=session,
            scope=self.scope,
            observation=object(),
            observe=self.transactions._callback_witness,
            active=active,
        )
        self.transactions._storage_phase = phase
        self.assertIs(phase.session.transactions, self.transactions)
        self.assertIs(phase.session._connection, self.database)
        try:
            yield phase
        finally:
            self.transactions._storage_phase = None
            phase.close()

    def test_current_phase_native_witness_failure_permanently_retires_writer(self):
        from branespace.kernel.ports.substrate.transactions import TransactionScopeError

        with self.current_phase() as phase:
            checkpoint = self.transactions.phase_checkpoint(self.scope)
            self.transactions.require_phase_unchanged(self.scope, checkpoint)
            with (
                patch.object(self.transactions, "_native_witness", side_effect=RuntimeError),
                self.assertRaises(RuntimeError),
            ):
                self.transactions.require_phase_unchanged(self.scope, checkpoint)
            self.assertTrue(self.transactions._observation_retired)
            self.assertTrue(self.scope.native_transaction_replaced)
            self.assertTrue(self.transactions.observations._disabled)
            with self.assertRaises(TransactionScopeError):
                self.transactions.phase_checkpoint(self.scope)
            with self.assertRaises(TransactionScopeError):
                phase.finish()
        self.replay.assert_not_called()

    def test_current_phase_rejects_dml_even_after_savepoint_rollback(self):
        from branespace.kernel.ports.substrate.transactions import TransactionScopeError

        with self.current_phase() as phase:
            checkpoint = self.transactions.phase_checkpoint(self.scope)
            # Oracle STEP_ID advances across DML even if its rows are rolled
            # back to a savepoint. Neither callback nor final release may use
            # the previous phase proof after that observed native change.
            self.database.step += 1
            with self.assertRaises(TransactionScopeError):
                self.transactions.require_phase_unchanged(self.scope, checkpoint)
            with self.assertRaises(TransactionScopeError):
                phase.finish()
            self.assertFalse(self.scope.native_transaction_replaced)
        self.replay.assert_not_called()

    def test_current_phase_rejects_rolled_back_scope(self):
        from branespace.kernel.ports.substrate.transactions import TransactionScopeError

        with self.current_phase():
            self.transactions.phase_checkpoint(self.scope)
            self.scope.outcome = "rolled_back"
            with self.assertRaises(TransactionScopeError):
                self.transactions.phase_checkpoint(self.scope)
        self.replay.assert_not_called()

    def test_closed_phase_cannot_reuse_an_otherwise_active_scope(self):
        from branespace.kernel.ports.substrate.transactions import TransactionScopeError

        with self.current_phase() as phase:
            self.transactions.phase_checkpoint(self.scope)
        with self.assertRaises(TransactionScopeError):
            phase.checkpoint(self.scope)
        self.replay.assert_not_called()

    def test_zero_dml_native_transaction_replacement_retires_writer(self):
        from branespace.kernel.ports.substrate.transactions import TransactionScopeError

        with self.current_phase() as phase:
            self.transactions.phase_checkpoint(self.scope)
            self.database.transaction_id = "different-native-transaction"
            self.assertEqual(self.database.step, self.transactions._admission_step)
            with self.assertRaises(TransactionScopeError):
                self.transactions.phase_checkpoint(self.scope)
            self.assertTrue(self.scope.native_transaction_replaced)
            self.assertTrue(self.transactions._observation_retired)
            with self.assertRaises(TransactionScopeError):
                phase.finish()
        self.replay.assert_not_called()
