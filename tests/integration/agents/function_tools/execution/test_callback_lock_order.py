"""Function-tool currentness takes the callback lane before host writer locks."""

from __future__ import annotations

import ast
import threading
import unittest
from contextlib import closing
from unittest.mock import patch

from branespace.app.runtime.plugins import snapshot_imports
from branespace.data_layer.sqlite.database import manager
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from tests.integration.agents.function_tools.admission import test_invocation_journal as fixture
from tools.repository.repository_paths import REPOSITORY_ROOT


class FunctionToolCallbackLockOrderTests(unittest.TestCase):
    def test_journal_currentness_leaves_writer_free_while_waiting_for_callback(self):
        journal = fixture.ToolInvocationJournalTests()
        self.addCleanup(journal.doCleanups)
        journal.setUp()
        approved = journal.approve()
        held, waiting = threading.Event(), threading.Event()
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

        def currentness(scope, approval):
            journal.transactions.require_active(scope)
            self.assertEqual(approval, approved)
            with snapshot_imports.plugin_runtime_callback_gate():
                return None

        def callback():
            try:
                with import_lock:
                    held.set()
                    if not waiting.wait(5):
                        raise AssertionError("journal did not approach the callback gate")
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
                outcomes.append("committed")
            except BaseException as error:
                outcomes.append(error)

        journal.currentness.side_effect = currentness
        with patch.object(snapshot_imports, "_PLUGIN_RUNTIME_IMPORT_LOCK", ObservedLock()):
            worker = threading.Thread(target=callback, daemon=True)
            worker.start()
            try:
                self.assertTrue(held.wait(5))
                deadline = journal.journal.preparation_deadline(approved)
            finally:
                waiting.set()
                worker.join(5)
        self.assertFalse(worker.is_alive())
        self.assertEqual(outcomes, ["committed"])
        self.assertIsInstance(deadline, int)
        journal.currentness.assert_called_once()

    def test_callback_bearing_boundaries_keep_gate_before_transaction(self):
        # Enumerate the actual callback-bearing methods. Record-only lifecycle,
        # settlement, cancellation reads and OAuth rejection writes stay outside
        # this rule; they do not execute currentness or a retained callback.
        methods = {
            "tools/execution/operations.py": {
                "_transaction",
                "preparation_deadline",
                "_reserve",
                "_mark_dispatch_started",
                "_revalidate",
                "_settle",
            },
            "tools/execution/model.py": {"invoke_in_move"},
            "tools/execution/model_moves.py": {"_start"},
            "tools/execution/artifact_custody.py": {"admit_acquired", "admit_disclosure"},
            "runs/function_tools/execution/coordinator.py": {"_callbacks"},
            "runs/function_tools/execution/callbacks.py": {"_proposal_rejection_reason"},
            "runs/function_tools/execution/rejections.py": {"record"},
            "runs/function_tools/execution/host_session.py": {"callback_delivery_window"},
            "runs/function_tools/execution/currentness.py": {
                "prepare_computer_operation",
                "callback_delivery_is_current",
            },
        }
        root = REPOSITORY_ROOT / "branespace/app/services/agents"
        for relative, names in methods.items():
            tree = ast.parse((root / relative).read_text())
            for name in names:
                with self.subTest(module=relative, method=name):
                    matched = [
                        node
                        for node in ast.walk(tree)
                        if isinstance(node, ast.FunctionDef) and node.name == name
                    ]
                    self.assertEqual(len(matched), 1)
                    calls = [node for node in ast.walk(matched[0]) if isinstance(node, ast.Call)]
                    self.assertFalse(
                        any(
                            isinstance(node.func, ast.Attribute) and node.func.attr == "transaction"
                            for node in calls
                        )
                    )
                    journal_owner = (
                        "self"
                        if relative == "tools/execution/operations.py" and name != "_transaction"
                        else "journal"
                        if relative == "runs/function_tools/execution/callbacks.py"
                        and name == "_proposal_rejection_reason"
                        else None
                    )
                    if journal_owner is not None:
                        # The journal's _transaction is checked above too: it
                        # owns selected participant admission and gate ordering.
                        self.assertTrue(
                            any(
                                isinstance(node.func, ast.Attribute)
                                and isinstance(node.func.value, ast.Name)
                                and node.func.value.id == journal_owner
                                and node.func.attr == "_transaction"
                                for node in calls
                            )
                        )
                    else:
                        self.assertTrue(
                            any(
                                isinstance(node.func, ast.Name)
                                and node.func.id == "runtime_currentness_transaction"
                                for node in calls
                            )
                        )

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
        path = REPOSITORY_ROOT / (
            "branespace/app/services/agents/sessions/context/function_tool_context.py"
        )
        tree = ast.parse(path.read_text())
        # Selection now owns callback-bearing revalidation in two explicit
        # composition paths. _prepare's final transaction checks only records.
        for name in ("_select_personal_context", "_select_legacy_context"):
            with self.subTest(method=name):
                method = next(
                    node
                    for node in ast.walk(tree)
                    if isinstance(node, ast.FunctionDef) and node.name == name
                )
                writers = [
                    ast.unparse(item.context_expr)
                    for node in ast.walk(method)
                    if isinstance(node, ast.With)
                    for item in node.items
                    if isinstance(item.context_expr, ast.Call)
                    and (
                        isinstance(item.context_expr.func, ast.Name)
                        and item.context_expr.func.id == "runtime_currentness_transaction"
                        or isinstance(item.context_expr.func, ast.Attribute)
                        and item.context_expr.func.attr == "transaction"
                    )
                ]
                self.assertEqual(writers, ["runtime_currentness_transaction(storage)"])
