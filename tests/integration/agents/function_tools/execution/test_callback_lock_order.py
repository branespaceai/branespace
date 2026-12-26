"""Function-tool currentness takes the callback lane before host writer locks."""

from __future__ import annotations

import ast
import threading
import unittest
from contextlib import closing, contextmanager
from unittest.mock import Mock, patch

from branespace.app.runtime.plugins import snapshot_imports
from branespace.app.services.agents.sessions.context import function_tool_context
from branespace.data_layer.sqlite.database import manager
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from tests.integration.agents.function_tools.admission import test_invocation_journal as fixture
from tools.repository.repository_paths import REPOSITORY_ROOT


class FunctionToolCallbackLockOrderTests(unittest.TestCase):
    def journal_fixture(self):
        journal = fixture.ToolInvocationJournalTests()
        journal.addCleanup = self.addCleanup
        journal.setUp()
        return journal

    def test_journal_currentness_leaves_writer_free_while_waiting_for_callback(self):
        journal = self.journal_fixture()
        approved = journal.approve()

        def currentness(scope, approval, *, phase):
            journal.run_storage.require_phase(phase, scope=scope)
            self.assertEqual(approval, approved)
            with snapshot_imports.plugin_runtime_callback_gate():
                return None

        journal.currentness.side_effect = currentness
        deadline = self.assert_writer_progress(
            journal, lambda: journal.journal.preparation_deadline(approved)
        )
        self.assertIsInstance(deadline, int)
        journal.currentness.assert_called_once()

    def test_run_phases_take_callback_gate_before_native_acquisition(self):
        journal = self.journal_fixture()
        storage = journal.run_storage
        for kind in ("read", "write", "_tool_revalidation_readback"):
            with self.subTest(kind=kind):

                def acquire(kind=kind):
                    context = (
                        getattr(storage, kind)()
                        if kind.startswith("_")
                        else getattr(storage, kind)("fixture_lock_order")
                    )
                    with context as phase:
                        storage.require_phase(phase)
                        return phase.session.events.list_events_by_type(
                            event_types=("fixture.callback.progress",)
                        )

                self.assertTrue(self.assert_writer_progress(journal, acquire))

    def assert_writer_progress(self, journal, acquire):
        held, waiting, committed = threading.Event(), threading.Event(), threading.Event()
        import_lock = snapshot_imports._PLUGIN_RUNTIME_IMPORT_LOCK
        owner_thread = threading.get_ident()
        outcomes = []

        class ObservedLock:
            def __enter__(self):
                if threading.get_ident() == owner_thread:
                    waiting.set()
                return import_lock.__enter__()

            def __exit__(self, *values):
                return import_lock.__exit__(*values)

        phase_session = type(journal.provider).phase_session

        @contextmanager
        def after_callback(provider, **options):
            self.assertTrue(committed.is_set(), "Native acquisition preceded the callback gate")
            with phase_session(provider, **options) as phase:
                yield phase

        def callback():
            try:
                with import_lock:
                    held.set()
                    if not waiting.wait(5):
                        raise AssertionError("owner did not approach the callback gate")
                    with (
                        closing(
                            manager.connect_existing_database(journal.path, busy_timeout_ms=100)
                        ) as connection,
                        SQLiteUnitOfWork(connection).transaction(),
                    ):
                        SQLiteEventStore(connection).append(
                            event_type="fixture.callback.progress",
                            actor_id=None,
                            source="fixture.callback",
                            payload={},
                        )
                    committed.set()
                outcomes.append("committed")
            except BaseException as error:
                outcomes.append(error)

        with (
            patch.object(snapshot_imports, "_PLUGIN_RUNTIME_IMPORT_LOCK", ObservedLock()),
            patch.object(type(journal.provider), "phase_session", after_callback),
        ):
            worker = threading.Thread(target=callback, daemon=True)
            worker.start()
            try:
                self.assertTrue(held.wait(5))
                result = acquire()
            finally:
                waiting.set()
                worker.join(5)
        self.assertFalse(worker.is_alive())
        self.assertEqual(outcomes, ["committed"])
        return result

    def test_delivery_gate_precedes_the_cancellation_lock(self):
        path = REPOSITORY_ROOT / (
            "branespace/app/services/agents/runs/function_tools/execution/host_session.py"
        )
        method = next(
            node
            for node in ast.walk(ast.parse(path.read_text()))
            if isinstance(node, ast.FunctionDef) and node.name == "callback_delivery_window"
        )
        boundary = next(node for node in method.body if isinstance(node, ast.With))
        self.assertEqual(
            [ast.unparse(item.context_expr) for item in boundary.items],
            ["plugin_runtime_callback_gate()", "self._lock"],
        )

    def test_context_selection_guards_its_profile_revalidation_transaction(self):
        class ReachedSelection(Exception):
            pass

        gate = threading.RLock()
        entries = []

        @contextmanager
        def guarded(label, value):
            self.assertTrue(gate.locked(), f"{label} opened before the callback gate")
            entries.append(label)
            try:
                yield value
            finally:
                self.assertTrue(gate.locked(), f"{label} closed after the callback gate")

        for native, owned_input, writer in (
            (False, False, "compatibility writer"),
            (True, False, "native writer"),
            (True, True, "observed writer"),
        ):
            with self.subTest(writer=writer):
                entries.clear()
                storage, owner, provider, roles = Mock(), Mock(), Mock(), Mock()
                history, scope = object(), object()
                storage.require_participants.side_effect = ReachedSelection
                provider.session.return_value = guarded("session", storage)
                provider.phase_session.return_value = guarded("phase session", owner)
                admission = storage, scope, history
                storage.transaction.return_value = guarded("compatibility writer", scope)
                owner.admitted_transaction.return_value = guarded("native writer", admission)
                roles._observations.admission.return_value = guarded("observed writer", admission)

                with (
                    patch.object(snapshot_imports, "_PLUGIN_RUNTIME_IMPORT_LOCK", gate),
                    patch.object(
                        function_tool_context, "has_native_phase_reader", return_value=native
                    ),
                    self.assertRaises(ReachedSelection),
                ):
                    function_tool_context._select_personal_context(
                        profile=None,
                        computer=Mock(_storage_history=history),
                        provider=provider,
                        claimed=None,
                        binding=None,
                        origin="local.cli",
                        presenter_id=None,
                        memory=None,
                        web_roles=roles if owned_input else None,
                        actor=None,
                        remote=None,
                        owned_input=owned_input,
                    )
                storage.require_participants.assert_called_once_with(scope)
                self.assertEqual(entries, ["phase session" if native else "session", writer])
                self.assertFalse(gate.locked())
