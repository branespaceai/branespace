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
from branespace.app.services.agents.runs.function_tools.execution.persistence import RunStorage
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
        with (
            closing(
                RunStorage(prepared.session._storage_provider, prepared.session._history)
            ) as storage,
            storage.read("fixture.lifecycle_currentness") as storage_phase,
        ):
            return prepared.currentness.inspect_lifecycle_currentness(
                phase=SequentialExecutionLifecycleCurrentnessPhase.TERMINAL_TRANSACTION,
                job=prepared.session.job,
                run=prepared.session.run,
                delegation=prepared.session.delegation,
                storage_phase=storage_phase,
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

    def test_native_read_keeps_its_observation_when_an_unrelated_writer_advances_the_frontier(self):
        import sqlite3
        from concurrent.futures import ThreadPoolExecutor

        from branespace.app.services.extensions.runtime.mounted.mounted_currentness import (
            _mounted_publication_state,
        )
        from branespace.kernel.domain.extensions.preparation_changes import (
            ProfilePreparationChangesUnavailable,
        )

        fixture = self.fixture()
        with closing(
            manager.connect_existing_database(manager.database_path(fixture.app_home))
        ) as connection:
            self.assertEqual(connection.execute("PRAGMA journal_mode=WAL").fetchone()[0], "wal")
        runtime = fixture.mounted_runtime.loading_result
        publication = runtime._publication_metadata
        state = _mounted_publication_state(fixture.app_home, fixture.mounted_runtime, runtime)
        selected = (AGENT_PLUGIN_ID,)
        state.require_current(selected, strict=False)

        def advance():
            # This fixture deliberately uses WAL; the ordinary writable opener
            # would restore Core's rollback-journal mode and block on the reader.
            with closing(sqlite3.connect(manager.database_path(fixture.app_home))) as connection:
                connection.row_factory = sqlite3.Row
                with SQLiteUnitOfWork(connection).transaction():
                    SQLiteEventStore(connection).append(
                        event_type="fixture.unrelated",
                        source="fixture",
                        actor_id=None,
                        payload={},
                    )
            state.require_current(selected, strict=False)

        failures = []
        with (
            publication.storage_provider.phase_session(
                readonly=True,
                expected_history=publication.history,
            ) as owner,
            owner.admitted_read() as (session, _),
            ThreadPoolExecutor(1) as worker,
        ):
            try:
                initial = session.preparation_changes.read(
                    cursor=publication.cursor, runtime_only=True
                )
                worker.submit(advance).result(timeout=5)
                advanced = state.cursor
                self.assertGreater(advanced.sequence, initial.cursor.sequence)
                state.require_current(selected, strict=False, storage_session=session)
                self.assertEqual(state.cursor, advanced)
                try:
                    incompatible = session.preparation_changes.read(
                        cursor=advanced, runtime_only=True
                    )
                except ProfilePreparationChangesUnavailable:
                    pass
                else:
                    self.assertTrue(incompatible.invalidate_all)
            except BaseException as error:
                failures.append(error)
        if failures:
            raise failures[0]


class CurrentnessTransactionBoundaryTests(unittest.TestCase):
    def test_context_selection_waits_for_callback_gate_without_holding_storage(self):
        from concurrent.futures import ThreadPoolExecutor
        from types import SimpleNamespace

        from branespace.app.services.agents.sessions.context.function_tool_context import (
            _select_personal_context,
        )

        opened = threading.Event()

        @contextmanager
        def session():
            opened.set()
            raise RuntimeError("fixture stops at storage admission")
            yield  # pragma: no cover

        def select():
            return _select_personal_context(
                profile=None,
                computer=None,
                provider=SimpleNamespace(session=session),
                claimed=None,
                binding=None,
                origin=None,
                presenter_id=None,
                memory=None,
                web_roles=None,
                actor=None,
                remote=None,
            )

        with ThreadPoolExecutor(1) as worker:
            with snapshot_imports.plugin_runtime_callback_gate():
                pending = worker.submit(select)
                self.assertFalse(opened.wait(0.1))
            with self.assertRaisesRegex(RuntimeError, "fixture stops"):
                pending.result(timeout=2)
        self.assertTrue(opened.is_set())

    def test_publication_lock_does_not_strand_live_storage_roots(self):
        from concurrent.futures import ThreadPoolExecutor
        from types import SimpleNamespace

        from branespace.app.services.extensions.runtime.mounted.mounted_currentness import (
            _PublishedCurrentness,
        )
        from branespace.kernel.domain.extensions.preparation_changes import (
            ProfilePreparationChangeCursor,
            ProfilePreparationChanges,
            ProfilePreparationChangesUnavailable,
        )

        cursor = ProfilePreparationChangeCursor("store", "history", 0, None, None, None)
        changes = ProfilePreparationChanges(cursor, frozenset(), False, None)
        roots, confirmation = threading.Semaphore(2), threading.Semaphore(1)
        roots_ready, standalone_started = threading.Barrier(3), threading.Event()

        class Reader:
            def read(self, **_kwargs):
                standalone = threading.current_thread().name.startswith("standalone")
                lane = roots if standalone else confirmation
                if standalone:
                    standalone_started.set()
                if not lane.acquire(timeout=0.5):
                    raise ProfilePreparationChangesUnavailable("fixture_pool_busy")
                try:
                    return changes
                finally:
                    lane.release()

        runtime = SimpleNamespace(_publication_metadata=SimpleNamespace(cursor=cursor))
        state = _PublishedCurrentness(runtime, None, reader=Reader())
        state._namespace_pending = False
        state.namespace_ready = True
        state.dependencies = {"fixture": {"fixture"}}

        def inspect():
            state.require_current(("fixture",), strict=False)
            return "current"

        def dependent():
            with roots:
                roots_ready.wait(timeout=2)
                self.assertTrue(standalone_started.wait(2))
                return inspect()

        with (
            ThreadPoolExecutor(2, thread_name_prefix="dependent") as workers,
            ThreadPoolExecutor(1, thread_name_prefix="standalone") as other,
        ):
            futures = [workers.submit(dependent) for _ in range(2)]
            roots_ready.wait(timeout=2)
            futures.append(other.submit(inspect))
            outcomes = []
            for future in futures:
                try:
                    outcomes.append(future.result(timeout=3))
                except Exception as error:
                    outcomes.append(type(error).__name__)
        self.assertEqual(outcomes, ["current"] * 3)

    def test_overlapping_publication_reads_preserve_newer_frontier_and_all_invalidations(self):
        from concurrent.futures import ThreadPoolExecutor
        from types import SimpleNamespace

        from branespace.app.services.extensions.runtime.mounted.mounted_currentness import (
            _PublishedCurrentness,
        )
        from branespace.kernel.domain.extensions.preparation_changes import (
            ProfilePreparationChangeCursor,
            ProfilePreparationChanges,
        )

        original = ProfilePreparationChangeCursor("store", "history", 0, None, None, None)
        older = ProfilePreparationChangeCursor("store", "history", 10, "e10", "fixture", "fixture")
        newer = ProfilePreparationChangeCursor("store", "history", 20, "e20", "fixture", "fixture")
        for changed_read in ("older", "newer", "neither", "closed"):
            entered, release = threading.Event(), threading.Event()

            class Reader:
                def read(
                    self, *, entered=entered, release=release, changed_read=changed_read, **_kwargs
                ):
                    old = threading.current_thread().name.startswith("older")
                    if old:
                        entered.set()
                        if not release.wait(2):
                            raise AssertionError("concurrent read did not finish")
                    changed = changed_read == ("older" if old else "newer")
                    return ProfilePreparationChanges(
                        older if old else newer,
                        frozenset({("plugin_runtime", "fixture")}) if changed else frozenset(),
                        False,
                        None,
                    )

                def close(self):
                    pass

            runtime = SimpleNamespace(_publication_metadata=SimpleNamespace(cursor=original))
            state = _PublishedCurrentness(runtime, None, reader=Reader())
            state._namespace_pending = False
            state.namespace_ready = True
            state.dependencies = {"fixture": {"fixture"}}
            with (
                self.subTest(changed_read=changed_read),
                ThreadPoolExecutor(1, thread_name_prefix="older") as workers,
            ):
                pending = workers.submit(state.require_current, ("fixture",), strict=False)
                try:
                    self.assertTrue(entered.wait(2))
                    if changed_read == "newer":
                        with self.assertRaises(ValueError):
                            state.require_current(("fixture",), strict=False)
                    else:
                        state.require_current(("fixture",), strict=False)
                    if changed_read == "closed":
                        state.close()
                finally:
                    release.set()
                if changed_read == "neither":
                    pending.result(timeout=2)
                else:
                    with self.assertRaises(ValueError):
                        pending.result(timeout=2)
                self.assertEqual(state.cursor, newer)
                if changed_read in ("older", "newer"):
                    self.assertEqual(state.invalidated, {"fixture"})

    def test_borrowed_snapshot_does_not_start_from_a_later_shared_frontier(self):
        from types import SimpleNamespace
        from unittest.mock import Mock

        from branespace.app.services.extensions.runtime.mounted.mounted_currentness import (
            _PublishedCurrentness,
        )
        from branespace.kernel.domain.extensions.preparation_changes import (
            ProfilePreparationChangeCursor,
            ProfilePreparationChanges,
            ProfilePreparationChangesUnavailable,
        )

        original = ProfilePreparationChangeCursor("store", "history", 0, None, None, None)
        snapshot = ProfilePreparationChangeCursor(
            "store", "history", 10, "e10", "fixture", "fixture"
        )
        newer = ProfilePreparationChangeCursor("store", "history", 20, "e20", "fixture", "fixture")
        history = object()
        for changed in (False, True):
            with self.subTest(changed=changed):
                runtime = SimpleNamespace(
                    _publication_metadata=SimpleNamespace(
                        cursor=original,
                        history=history,
                    )
                )
                state = _PublishedCurrentness(
                    runtime,
                    None,
                    reader=SimpleNamespace(
                        read=Mock(
                            return_value=ProfilePreparationChanges(newer, frozenset(), False, None)
                        ),
                    ),
                )
                state._namespace_pending = False
                state.namespace_ready = True
                state.dependencies = {"fixture": {"fixture"}}
                # A second reader completes after this caller's snapshot opened.
                state.require_current(("fixture",), strict=False)
                self.assertEqual(state.cursor, newer)

                def read(*, cursor, runtime_only, scope, changed=changed):
                    self.assertTrue(runtime_only)
                    self.assertIsNone(scope)
                    if cursor.sequence > snapshot.sequence:
                        raise ProfilePreparationChangesUnavailable("cursor_after_snapshot")
                    return ProfilePreparationChanges(
                        snapshot,
                        frozenset({("plugin_runtime", "fixture")}) if changed else frozenset(),
                        False,
                        None,
                    )

                session = SimpleNamespace(
                    require_observed_history=Mock(),
                    preparation_changes=SimpleNamespace(read=Mock(side_effect=read)),
                )
                if changed:
                    with self.assertRaisesRegex(ValueError, "mounted_runtime_participant_changed"):
                        state.require_current(("fixture",), strict=False, storage_session=session)
                else:
                    state.require_current(("fixture",), strict=False, storage_session=session)
                session.require_observed_history.assert_called_once_with(history)
                self.assertIs(session.preparation_changes.read.call_args.kwargs["cursor"], original)
                self.assertEqual(state.cursor, newer)
                self.assertFalse(state.invalidated)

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
