"""Fresh consent currentness belongs to the existing initial-consumption writer."""

import unittest
from contextlib import contextmanager
from unittest.mock import patch

from tests.integration.agents.function_tool_preparation.storage import test_profile
from tests.integration.agents.function_tools.remote_storage import fixture


class SQLiteInitialConsumptionOwnerTests(fixture.RemoteExecutionFixture, unittest.TestCase):
    from tests.integration.agents.function_tools.remote_storage.test_launch import (
        SelectedRemoteLaunchContract as _Launch,
    )

    authority = _Launch.authority
    command = _Launch.command
    arrange_intake = _Launch.arrange_intake
    prepare_context = _Launch.prepare_context
    prepare_owner = _Launch.prepare_owner
    setup_launch = _Launch.setup_launch
    prepare = _Launch.prepare
    reopen = test_profile.SQLiteProfileTests.reopen

    def setUp(self):
        self.setup_launch(test_profile.SQLiteProfileTests.setUp)

    def _consume_with_writer_probe(self, interpose=None):
        from contextlib import nullcontext

        from branespace.app.services.agents.runs.sequential.preparation.session import (
            challenge_initialization as consumption,
        )
        from branespace.data_layer.common.transactions.connections import ConnectionOwner
        from tests.integration.agents.function_tool_preparation.storage import test_live_owner

        self.arrange_profile()
        owner = self.prepare_owner()
        check = consumption._invalidate_challenge_if_consumption_authority_changed_in_current_transaction
        lease, active, acquisitions, entered = ConnectionOwner.lease, [], [], []

        def checked(**arguments):
            entered.append(True)
            active.append(arguments)
            try:
                with nullcontext() if interpose is None else interpose(arguments):
                    return check(**arguments)
            finally:
                active.pop()

        @contextmanager
        def counted(lease_owner, *args, **kwargs):
            if active:
                acquisitions.append(lease_owner)
            with lease(lease_owner, *args, **kwargs) as handle:
                yield handle

        with (
            patch(test_live_owner._PRESENTER, return_value=True),
            patch.object(consumption, check.__name__, checked),
            patch.object(ConnectionOwner, "lease", counted),
        ):
            result = owner.present_and_consume()
        self.assertEqual(entered, [True])
        if result.custody is not None:
            self.addCleanup(result.custody.close)
        return result, acquisitions

    def test_initial_consumption_keeps_currentness_inside_its_writer(self):
        result, acquisitions = self._consume_with_writer_probe()
        self.assertEqual(result.state.value, "initialized")
        self.assertEqual(acquisitions, [])
        with self.reopen().session(readonly=True) as reader, reader.read_snapshot():
            self.assertEqual(len(reader.runtime.list_jobs()), 1)
            self.assertIsNotNone(reader.turns.get(self.turn.turn_id).run_id)
        self.assertEqual(self.source.requests(), [])
        self.assertFalse(self.source.computer_calls.exists())

    def _initial_consumption_custom_capture(self, restores):
        reached = []

        @contextmanager
        def interpose(arguments):
            kind = type(self.catalog_authority._options)
            original = kind._capture

            def custom(receiver, *args, **kwargs):
                reached.append(True)
                if restores:
                    kind._capture = original
                self.assertIsNot(kwargs.get("_storage_session"), arguments["storage"])
                self.assertIsNone(kwargs.get("_transaction_scope"))
                return original(receiver, *args, **kwargs)

            with patch.object(kind, "_capture", custom):
                yield

        result, acquisitions = self._consume_with_writer_probe(interpose)
        self.assertEqual(result.state.value, "initialized")
        self.assertEqual(reached, [True])
        self.assertGreater(len(acquisitions), 0)

    def test_initial_consumption_custom_capture_keeps_ordinary_dispatch(self):
        self._initial_consumption_custom_capture(False)

    def test_initial_consumption_self_restoring_capture_keeps_ordinary_dispatch(self):
        self._initial_consumption_custom_capture(True)

    def test_initial_consumption_refuses_committed_same_head_catalog_drift(self):
        from tests.integration.agents.function_tool_preparation.storage import test_live_owner

        self.arrange_profile()
        owner = self.prepare_owner()
        journal = self.profile.remote_tools[0]._binding_observation().journal
        identity = journal.record.payload["operation_id"]
        capture, reached = test_live_owner.owners.capture_function_tool_initial_authority, []

        def drift(prepared):
            sealed = capture(prepared)
            with self.reopen().session() as writer, writer.transaction():
                head = writer.events.head_sequence()
                cursor = writer._connection.execute(
                    "DELETE FROM relation_adjacency WHERE relation_id = ?", (identity,)
                )
                try:
                    self.assertGreater(cursor.rowcount, 0)
                finally:
                    cursor.close()
                self.assertEqual(writer.events.head_sequence(), head)
            reached.append(True)
            return sealed

        try:
            with (
                patch(test_live_owner._PRESENTER, return_value=True),
                patch.object(
                    test_live_owner.owners, "capture_function_tool_initial_authority", drift
                ),
            ):
                result = owner.present_and_consume()
            self.assertEqual(reached, [True])
            self.assertEqual(result.state.value, "denied")
            self.assertEqual(result.challenge.state.value, "invalidated")
            self.assertIsNone(result.custody)
            with self.reopen().session(readonly=True) as reader, reader.read_snapshot():
                self.assertEqual(reader.runtime.list_jobs(), ())
            self.assertEqual(self.source.requests(), [])
            self.assertFalse(self.source.computer_calls.exists())
        finally:
            with self.reopen().session() as writer, writer.transaction() as scope:
                self.assertEqual(
                    writer.catalog_operations.rebuild(scope=scope, operation_id=identity), journal
                )

    def test_initial_consumption_rejects_completed_mutation_and_savepoint_rollback(self):
        import sys

        from branespace.app.services.agents.runs.function_tools.preparation.initial import (
            PreparedFunctionToolInitialConsent,
        )

        entered = []

        @contextmanager
        def interpose(arguments):
            code = PreparedFunctionToolInitialConsent.require_current.__code__
            identity = (
                self.profile.remote_tools[0]
                ._binding_observation()
                .journal.record.payload["operation_id"]
            )

            def observe(frame, event, result):
                if event != "call" or frame.f_code is not code or entered:
                    return
                connection = arguments["storage"]._connection
                connection.execute("SAVEPOINT consumption_probe").close()
                cursor = connection.execute(
                    "DELETE FROM relation_adjacency WHERE relation_id = ?", (identity,)
                )
                try:
                    self.assertGreater(cursor.rowcount, 0)
                finally:
                    cursor.close()
                connection.execute("ROLLBACK TO consumption_probe").close()
                connection.execute("RELEASE consumption_probe").close()
                entered.append(True)

            previous = sys.getprofile()
            sys.setprofile(observe)
            try:
                yield
            finally:
                sys.setprofile(previous)

        result, _ = self._consume_with_writer_probe(interpose)
        self.assertEqual(entered, [True])
        self.assertEqual(result.state.value, "unavailable")
        self.assertIsNone(result.custody)
        with self.reopen().session(readonly=True) as reader, reader.read_snapshot():
            self.assertEqual(reader.runtime.list_jobs(), ())
        self.assertEqual(self.source.requests(), [])

    def test_initial_consumption_cleanup_loss_withholds_committed_custody(self):
        from branespace.app.services.agents.runs.function_tools.execution.persistence import (
            RunStorage,
        )
        from branespace.kernel.ports.substrate.transactions import TransactionCommittedCleanupError

        write, reached = RunStorage.write, []

        @contextmanager
        def cleanup_lost(storage, operation):
            with write(storage, operation) as phase:
                yield phase
            if operation == "sequential.initialize":
                reached.append(True)
                raise TransactionCommittedCleanupError("synthetic cleanup acknowledgement lost")

        with patch.object(RunStorage, "write", cleanup_lost):
            result, _ = self._consume_with_writer_probe()
        self.assertEqual(reached, [True])
        self.assertEqual(result.state.value, "outcome_unknown")
        self.assertIsNone(result.custody)
        with self.reopen().session(readonly=True) as reader, reader.read_snapshot():
            self.assertEqual(len(reader.runtime.list_jobs()), 1)
            self.assertIsNotNone(reader.turns.get(self.turn.turn_id).run_id)
        self.assertEqual(self.source.requests(), [])

    def test_initial_consent_read_session_preserves_custom_binding_call_shape(self):
        self.arrange_profile()
        self.prepare_owner()
        reached = []

        def require_binding(receiver, binding, *, computer, memory, storage_session):
            self.assertIs(receiver, self.profile)
            self.assertEqual(binding, self.prepared.binding)
            self.assertIs(computer, self.prepared.computer)
            self.assertIsNone(memory)
            reached.append(storage_session)

        with self.reopen().session(readonly=True) as reader, reader.read_snapshot():
            with patch.object(type(self.profile), "require_binding_current", require_binding):
                self.prepared.require_current(_storage_session=reader)
            self.assertEqual(reached, [reader])
        self.assertEqual(self.source.requests(), [])

    def _provider_read_refusal(self, *, lookup=False, restores=False):
        from types import MethodType

        from branespace.kernel.ports.substrate.transactions import TransactionScopeError

        reached, lookups = [], []

        @contextmanager
        def interpose(arguments):
            provider = arguments["sealed"].storage_provider
            kind = type(provider)
            original, get = kind.phase_session, kind.__getattribute__

            def refuse(receiver, *args, **kwargs):
                if receiver is provider and kwargs.get("readonly") is True:
                    reached.append(True)
                    if restores:
                        kind.phase_session = original
                    raise TransactionScopeError("synthetic selected readonly admission refusal")
                return original(receiver, *args, **kwargs)

            def access(receiver, name):
                if receiver is provider and name == "phase_session":
                    lookups.append(True)
                    if restores:
                        kind.__getattribute__ = get
                    return MethodType(refuse, receiver)
                return get(receiver, name)

            target, replacement = (
                ("__getattribute__", access) if lookup else ("phase_session", refuse)
            )
            with patch.object(kind, target, replacement):
                yield

        result, acquisitions = self._consume_with_writer_probe(interpose)
        with self.reopen().session(readonly=True) as reader, reader.read_snapshot():
            jobs = len(reader.runtime.list_jobs())
        self.metadata_probe = {
            "provider_read_refusals": len(reached),
            "provider_lookups": len(lookups),
            "state": result.state.value,
            "custody": result.custody is not None,
            "jobs": jobs,
            "nested_acquisitions": len(acquisitions),
        }
        self.assertEqual(reached, [True])
        self.assertEqual(lookups, [True] if lookup else [])
        self.assertEqual(result.state.value, "denied")
        self.assertIsNone(result.custody)
        self.assertEqual(jobs, 0)
        self.assertEqual(self.source.requests(), [])
        self.assertFalse(self.source.computer_calls.exists())

    def test_custom_provider_read_refusal_stays_observable(self):
        self._provider_read_refusal()

    def test_self_restoring_provider_read_refusal_stays_observable(self):
        self._provider_read_refusal(restores=True)

    def test_custom_provider_lookup_preserves_read_refusal(self):
        self._provider_read_refusal(lookup=True)

    def test_self_restoring_provider_lookup_preserves_read_refusal(self):
        self._provider_read_refusal(lookup=True, restores=True)
