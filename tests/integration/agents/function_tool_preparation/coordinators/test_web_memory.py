"""Bound Memory and three MCP tools through the actual hosted HTTP workflow."""

from __future__ import annotations

import sys
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack, closing, contextmanager
from threading import Event, Lock, Thread, get_ident
from unittest.mock import Mock, patch
from uuid import uuid4

from branespace.app.runtime.plugins import snapshot_imports
from branespace.app.runtime.plugins import sources as plugin_sources
from branespace.app.services.agents.tools.authority.operation_approval import (
    FunctionToolOperationApprovals,
)
from branespace.data_layer.sqlite.database import manager
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from tests.integration.agents.function_tool_preparation.profiles import (
    test_preparation as profile_fixture,
)
from tests.integration.agents.function_tool_preparation.submissions import (
    test_web_controls as http_fixture,
)


class FunctionToolWebMemoryHttpTests(unittest.TestCase):
    def setUp(self):
        self.http = http_fixture.FunctionToolWebHttpWorkerTests(
            "test_hosted_endpoint_completes_the_real_model_tool_model_worker_flow"
        )
        self.http.addCleanup = self.enterContext(ExitStack()).callback
        harness = profile_fixture.FunctionToolProfilePreparationTests.harness

        def native_harness(owner, **values):
            return harness(owner, **(values | {"native": True}))

        with patch.object(
            profile_fixture.FunctionToolProfilePreparationTests, "harness", native_harness
        ):
            self.http.setUp(with_memory=True, tool_names=("first", "second", "third"))
        self.source_discovery_count = 0
        discovery_lock = Lock()
        original_discover = plugin_sources.discover_source_plugins

        def count_discovery(*args, **kwargs):
            with discovery_lock:
                self.source_discovery_count += 1
            return original_discover(*args, **kwargs)

        # Count the whole permission-review/HTTP/worker path, including imported
        # aliases. Later imports receive the wrapped canonical module function.
        def aliases(function):
            for module_name, module in tuple(sys.modules.items()):
                if not module_name.startswith("branespace.") or module is None:
                    continue
                for name, value in tuple(vars(module).items()):
                    if value is function:
                        yield module, name

        patches = self.enterContext(ExitStack())
        for module, name in aliases(original_discover):
            patches.enter_context(patch.object(module, name, count_discovery))

        def restore_later_imports():
            for module, name in aliases(count_discovery):
                setattr(module, name, original_discover)

        self.addCleanup(restore_later_imports)

    def test_bound_memory_turn_completes_while_other_conversations_commit(self):
        from branespace.app.services.agents.sessions.runtime import function_tool_preparation

        prepare = function_tool_preparation._prepare_sequential_bound_memory
        sessions = self.http.f.f.sessions
        overlapped = []
        with ThreadPoolExecutor(max_workers=1) as peer:

            def create_conversation():
                created = peer.submit(
                    sessions.create_session,
                    command_origin="local.http",
                    authority_scope=self.http.surface["authority_scope"],
                    idempotency_key=str(uuid4()),
                ).result(timeout=10)
                return created.session.session_id

            def prepare_with_commits(**options):
                observations = options["host_observations"]
                admission = observations.admission
                create_conversation()  # Invalidate any warm cancellation proof.

                @contextmanager
                def overlap(storage, **selectors):
                    if len(overlapped) < 2:
                        overlapped.append(create_conversation())
                    with admission(storage, **selectors) as read:
                        yield read

                with patch.object(observations, "admission", overlap):
                    return prepare(**options)

            with patch.object(
                function_tool_preparation, "_prepare_sequential_bound_memory", prepare_with_commits
            ):
                self.http.exercise_hosted_tool_worker(retire=False)

        self.assertEqual(len(set(overlapped)), 2)
        self.assertEqual(
            self.http.f.f.f.memory_log.read_text().splitlines(),
            ["recall provider call sentinel", "observe provider call sentinel"],
        )

    def test_pending_tool_review_keeps_writer_free_while_waiting_for_callback_gate(self):
        refresh = FunctionToolOperationApprovals._refresh
        observed = []
        outcomes = []

        def refresh_with_competing_callback(owner):
            if observed:
                return refresh(owner)
            observed.append(True)
            held, waiting_for_callback = Event(), Event()
            callback_gate = snapshot_imports._PLUGIN_RUNTIME_IMPORT_LOCK
            run_thread = get_ident()

            class ObservedLock:
                def __enter__(self):
                    if get_ident() == run_thread:
                        waiting_for_callback.set()
                    return callback_gate.__enter__()

                def __exit__(self, *values):
                    return callback_gate.__exit__(*values)

            def competing_callback():
                try:
                    # Force the same gate-before-writer order as another Run's
                    # initialization. The pending review must not hold SQLite's
                    # writer while it waits for this callback to finish.
                    with callback_gate:
                        held.set()
                        if not waiting_for_callback.wait(5):
                            raise AssertionError("tool review did not approach the callback gate")
                        with (
                            closing(
                                manager.connect_existing_database(
                                    manager.database_path(self.http.h.home), busy_timeout_ms=750
                                )
                            ) as connection,
                            SQLiteUnitOfWork(connection).transaction(),
                        ):
                            SQLiteEventStore(connection).append(
                                event_type="fixture.concurrent_run.progress",
                                source="fixture.concurrent_run",
                                actor_id=None,
                                payload={},
                            )
                    outcomes.append("committed")
                except BaseException as error:
                    outcomes.append(error)

            with patch.object(snapshot_imports, "_PLUGIN_RUNTIME_IMPORT_LOCK", ObservedLock()):
                callback = Thread(target=competing_callback, daemon=True)
                callback.start()
                try:
                    if not held.wait(5):
                        raise AssertionError("competing callback did not acquire its gate")
                    return refresh(owner)
                finally:
                    waiting_for_callback.set()
                    callback.join(5)
                    if callback.is_alive():
                        outcomes.append("callback_did_not_finish")

        with patch.object(
            FunctionToolOperationApprovals, "_refresh", refresh_with_competing_callback
        ):
            self.http.exercise_hosted_tool_worker(retire=False)
        self.assertEqual(observed, [True])
        self.assertEqual(outcomes, ["committed"])


class FunctionToolHttpReadPollingTests(unittest.TestCase):
    def controls(self, *responses):
        client = Mock()
        client.request.side_effect = [
            Mock(
                status_code=200,
                headers={"cache-control": "no-store"},
                json=Mock(return_value=response),
                text="synthetic response",
            )
            for response in responses
        ]
        return http_fixture._HttpControls(self, client), client

    def test_unchanged_running_revision_repeats_only_the_read(self):
        controls, client = self.controls(
            {"state": "running", "revision": 4}, {"state": "finished", "revision": 5}
        )
        result = controls.request(
            "GET", "/initial-consent", params={"wait_ms": 30_000, "after_revision": 4}
        )
        self.assertEqual(result, {"state": "finished", "revision": 5})
        self.assertEqual(client.request.call_count, 2)
        self.assertEqual(client.request.call_args_list[0], client.request.call_args_list[1])

    def test_idle_tool_review_repeats_only_the_read(self):
        controls, client = self.controls({"state": "idle"}, {"state": "pending"})
        result = controls.request(
            "GET", "/function-tool-operation-approval", params={"wait_ms": 30_000}
        )
        self.assertEqual(result, {"state": "pending"})
        self.assertEqual(client.request.call_count, 2)
        self.assertEqual(client.request.call_args_list[0], client.request.call_args_list[1])

    def test_read_polling_stays_bounded(self):
        controls, client = self.controls(*({"state": "idle"} for _ in range(4)))
        result = controls.request(
            "GET", "/function-tool-operation-approval", params={"wait_ms": 30_000}
        )
        self.assertEqual(result, {"state": "idle"})
        self.assertEqual(client.request.call_count, 4)

    def test_pending_decision_is_never_replayed(self):
        controls, client = self.controls({"state": "pending"})
        self.assertEqual(
            controls.request("POST", "/initial-consent/approve", json={"wait_ms": 30_000}),
            {"state": "pending"},
        )
        self.assertEqual(client.request.call_count, 1)
