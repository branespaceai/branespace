"""Transaction currentness must never wait for a plugin callback's import lock."""

from __future__ import annotations

import ast
import tempfile
import threading
import unittest
from contextlib import closing, contextmanager
from pathlib import Path
from unittest.mock import patch

from branespace.app.runtime.plugins import snapshot_imports
from branespace.app.runtime.storage.selection import select_core_storage
from branespace.app.services.agents.runs.sequential.execution.currentness.contracts import (
    SEQUENTIAL_EXECUTION_CURRENT,
    SEQUENTIAL_EXECUTION_CURRENTNESS_DENIED,
    SequentialExecutionLifecycleCurrentnessPhase,
)
from branespace.app.services.agents.runs.sequential.execution.currentness.transactions import (
    runtime_currentness_transaction,
)
from branespace.app.services.extensions.management.lifecycle.commands import (
    disable_plugin,
)
from branespace.app.services.models.inference.authority_commands import (
    revoke_model_inference_authority,
)
from branespace.data_layer.sqlite.database import manager
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from branespace.kernel.domain.governance.commands import LOCAL_CLI_COMMAND_ORIGIN
from branespace.kernel.ports.substrate.transactions import TransactionOutcomeUnknownError
from tests.support.agents.sequential.runtime import AGENT_PLUGIN_ID, sequential_runtime_fixture
from tools.repository.repository_paths import REPOSITORY_ROOT


class TransactionCurrentnessTests(unittest.TestCase):
    def fixture(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        return self.enterContext(
            sequential_runtime_fixture(
                root, handler_source="def handle(request, context):\n    return None\n"
            )
        )

    def inspect(self, fixture):
        prepared = fixture.custody._prepared
        return prepared.currentness.inspect_lifecycle_currentness(
            phase=SequentialExecutionLifecycleCurrentnessPhase.TERMINAL_TRANSACTION,
            job=prepared.session.job,
            run=prepared.session.run,
            delegation=prepared.session.delegation,
        )

    def test_callback_holding_import_lock_can_write_after_conversation_currentness(self):
        fixture = self.fixture()
        held = threading.Event()
        waiting_for_plugin = threading.Event()
        import_lock = snapshot_imports._PLUGIN_RUNTIME_IMPORT_LOCK
        caller_thread = threading.get_ident()

        class ObservedLock:
            def __enter__(self):
                if threading.get_ident() == caller_thread:
                    waiting_for_plugin.set()
                return import_lock.__enter__()

            def __exit__(self, *values):
                return import_lock.__exit__(*values)

        outcomes = []

        def indexing_callback():
            try:
                # This is the actual runtime lock retained by a host-local
                # indexing callback. Event gates force the former lock cycle.
                with import_lock:
                    held.set()
                    if not waiting_for_plugin.wait(5):
                        raise AssertionError("conversation did not approach the plugin gate")
                    with (
                        closing(
                            manager.connect_existing_database(
                                manager.database_path(fixture.app_home), busy_timeout_ms=750
                            )
                        ) as connection,
                        SQLiteUnitOfWork(connection).transaction(),
                    ):
                        SQLiteEventStore(connection).append(
                            event_type="fixture.indexing.progress",
                            actor_id=None,
                            source="fixture.indexing",
                            payload={},
                        )
                outcomes.append("committed")
            except BaseException as error:
                outcomes.append(error)

        with patch.object(snapshot_imports, "_PLUGIN_RUNTIME_IMPORT_LOCK", ObservedLock()):
            worker = threading.Thread(target=indexing_callback, daemon=True)
            worker.start()
            try:
                self.assertTrue(held.wait(5))
                with (
                    closing(
                        manager.connect_existing_database(manager.database_path(fixture.app_home))
                    ) as connection,
                    runtime_currentness_transaction(SQLiteUnitOfWork(connection)),
                ):
                    result = self.inspect(fixture)
            finally:
                waiting_for_plugin.set()
                worker.join(5)
        self.assertFalse(worker.is_alive())
        self.assertIs(result, SEQUENTIAL_EXECUTION_CURRENT)
        self.assertEqual(outcomes, ["committed"])

    def test_live_model_permission_is_rechecked_after_successful_currentness(self):
        fixture = self.fixture()
        self.assertIs(self.inspect(fixture), SEQUENTIAL_EXECUTION_CURRENT)
        child = fixture.model_child
        revoke_model_inference_authority(
            storage_provider=select_core_storage(fixture.app_home).conversation_storage(),
            home=fixture.app_home,
            caller_plugin_id=child.caller_activation.plugin_id,
            provider_id=child.provider.provider_id,
            model_id=child.authority_scope.payload["model"]["model_id"],
            command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            plugin_source_roots=(fixture.source_root,),
            actor_id="fixture.operator",
        )
        self.assertIs(self.inspect(fixture), SEQUENTIAL_EXECUTION_CURRENTNESS_DENIED)

    def test_disabled_agent_cannot_continue_sealed_run(self):
        fixture = self.fixture()
        self.assertIs(self.inspect(fixture), SEQUENTIAL_EXECUTION_CURRENT)
        values = dict(
            home=fixture.app_home,
            plugin_id=AGENT_PLUGIN_ID,
            command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            plugin_source_roots=(fixture.source_root,),
        )
        disable_plugin(**values)
        self.assertIs(self.inspect(fixture), SEQUENTIAL_EXECUTION_CURRENTNESS_DENIED)


class CurrentnessTransactionBoundaryTests(unittest.TestCase):
    def test_unknown_commit_remains_unknown_and_transaction_is_not_repeated(self):
        failure = TransactionOutcomeUnknownError("fixture uncertain commit")
        entries = []
        scope = object()

        class Manager:
            @contextmanager
            def transaction(self):
                entries.append("begin")
                yield scope
                entries.append("commit")
                raise failure

        with (
            self.assertRaises(TransactionOutcomeUnknownError) as caught,
            runtime_currentness_transaction(Manager()) as received,
        ):
            self.assertIs(received, scope)
        self.assertIs(caught.exception, failure)
        self.assertEqual(entries, ["begin", "commit"])

    def test_sequential_write_boundaries_cannot_bypass_callback_lock_order(self):
        root = REPOSITORY_ROOT / "branespace/app/services/agents/runs/sequential"
        bypasses = []
        for path in root.rglob("*.py"):
            if path == root / "execution/currentness/transactions.py":
                continue
            for node in ast.walk(ast.parse(path.read_text())):
                if (
                    isinstance(node, ast.Call)
                    and isinstance(node.func, ast.Attribute)
                    and node.func.attr == "transaction"
                ):
                    bypasses.append(f"{path.relative_to(root)}:{node.lineno}")
        self.assertEqual(bypasses, [])
