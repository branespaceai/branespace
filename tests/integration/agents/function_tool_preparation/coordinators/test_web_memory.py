"""Bound Memory and three MCP tools through the actual hosted HTTP workflow."""

from __future__ import annotations

import sys
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack, closing, contextmanager
from threading import Event, Lock, Thread, get_ident, local
from unittest.mock import Mock, patch
from uuid import uuid4

from branespace.app.runtime.plugins import snapshot_imports
from branespace.app.runtime.plugins import sources as plugin_sources
from branespace.app.services.agents.runs.function_tools.inspection.runs import (
    inspect_function_tool_run,
)
from branespace.app.services.agents.runs.sequential.execution.currentness.contracts import (
    SEQUENTIAL_EXECUTION_CURRENT,
)
from branespace.app.services.agents.runs.sequential.memory.execution.observation import (
    SEQUENTIAL_OBSERVATION_TERMINAL_EVENT_TYPE,
    SequentialMemoryObservation,
)
from branespace.app.services.agents.runs.sequential.memory.preparation.currentness import (
    SequentialADR121MemoryPairCurrentness,
)
from branespace.app.services.agents.sequential_presets.function_tool_grant_reviews import (
    FunctionToolGrantReviews,
)
from branespace.app.services.agents.tools.authority.operation_approval import (
    FunctionToolOperationApprovals,
)
from branespace.app.services.memory.operation_authority.caller_execution_identity import (
    _MemoryProfileCallerExecutionIdentity,
)
from branespace.data_layer.common.memory_corpus import coordination as fences
from branespace.data_layer.sqlite.database import manager
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from tests.integration.agents.function_tool_preparation.profiles import (
    test_preparation as profile_fixture,
)
from tests.integration.agents.function_tool_preparation.submissions import (
    test_web_controls as http_fixture,
)
from tests.integration.agents.function_tools.profiles.test_http_presets import AUTHORIZATION
from tests.support.substrate.home import sqlite_storage_provider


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

    def test_closed_approval_channels_remain_readable_during_post_response_memory(self):
        entered, release = Event(), Event()
        observe = SequentialMemoryObservation.observe_known_terminal
        tool_session = self.http.endpoint.tool_session
        descriptors = []

        def capture_session(**command):
            result = tool_session(**command)
            descriptors.append(result["session"])
            return result

        def delayed_observation(owner, **values):
            entered.set()
            self.assertTrue(release.wait(15), "HTTP inspection did not release Memory")
            return observe(owner, **values)

        def inspect_tail(turn, _challenge):
            try:
                self.assertTrue(entered.wait(15), "worker did not reach Memory tail")
                canonical = self.http.f.f.sessions.get_turn(
                    session_id=turn.session_id, turn_id=turn.turn_id
                )
                self.assertEqual(canonical.state, "running")
                self.assertIsNone(canonical.output_message_id)
                activity = self.http.activity_hub.snapshot(
                    session_id=turn.session_id, after_by_turn={}
                )
                self.assertTrue(any(item.kind == "output_text_snapshot" for item in activity))
                self.assertEqual(len(descriptors), 1)
                child = descriptors[0]
                headers = AUTHORIZATION | {
                    "Branespace-Presenter-Session-Id": self.http.surface["presenter_session_id"]
                }
                initial_path = (
                    f"/api/v1/agent-sessions/{turn.session_id}/function-tool-turns/"
                    f"{turn.turn_id}/initial-consent"
                )
                initial = self.http.client.get(
                    initial_path, headers=headers, params={"after_revision": 0, "wait_ms": 0}
                )
                self.assertEqual(initial.status_code, 200, initial.text)
                self.assertEqual(initial.json()["state"], "running")
                self.assertIsNone(
                    self.http.f.registry.resolve_tool_operation_session(
                        job_id=child["job_id"],
                        presenter_session_id=child["presenter_session_id"],
                    )
                )
                query = {
                    "tool_presenter_session_id": child["presenter_session_id"],
                    "after_revision": 0,
                    "wait_ms": 0,
                }
                paths = tuple(
                    f"/api/v1/agent-runs/{child['job_id']}/{channel}"
                    for channel in (
                        "function-tool-operation-approval",
                        "computer-artifact-approval",
                    )
                )
                responses = tuple(
                    self.http.client.get(path, headers=headers, params=query) for path in paths
                )
                self.assertEqual(tuple(item.status_code for item in responses), (200, 200))
                for path, response in zip(paths, responses, strict=True):
                    with self.subTest(path=path):
                        self.assertEqual(response.headers.get("cache-control"), "no-store")
                        closed = response.json()
                        self.assertEqual(closed["state"], "closed")
                        self.assertEqual(closed["job_id"], child["job_id"])
                        self.assertEqual(
                            closed["presenter_session_id"], child["presenter_session_id"]
                        )
                        self.assertGreater(closed["approval_revision"], 0)
                        self.assertIsNone(closed["approval_id"])
                        for field in ("approval", "rendering", "review"):
                            self.assertIsNone(closed.get(field))
                        self.assertNotIn("hosted Web argument", response.text)
                        self.assertNotIn("hosted Web result", response.text)
                        wrong = self.http.client.get(
                            path,
                            headers=headers,
                            params=query | {"tool_presenter_session_id": str(uuid4())},
                        )
                        self.assertEqual(wrong.status_code, 503)
                self.assertFalse(self.http.h.computer_calls.exists())
            finally:
                release.set()

        with (
            patch.object(self.http.endpoint, "tool_session", capture_session),
            patch.object(
                SequentialMemoryObservation, "observe_known_terminal", delayed_observation
            ),
        ):
            self.http.exercise_hosted_tool_worker(retire=False, after_tool=inspect_tail)

    def test_bound_memory_and_three_tools_complete_without_structural_amplification(self):
        profile = self.http.f.roles.profile
        self.assertEqual(profile.record.document.memory_mode.value, "bound")
        self.assertEqual(len(profile.remote_tools), 3)
        self.assertIsNotNone(profile.image_generation)
        self.assertIsNotNone(profile.web_search)
        reviews = FunctionToolGrantReviews(
            home=profile.home,
            plugin_source_roots=profile.source_roots,
            mounted_runtime=profile.mounted_runtime,
            remote_catalog=self.http.f.f.f.catalog,
            presenter_registry=self.http.f.registry,
            shell_origin=self.http.surface["shell_origin"],
            # Keep the reviewed metadata alive through the full Run. Releasing
            # Memory custody must not depend on the review's idle timer firing.
            monotonic=lambda: 100.0,
        )
        self.addCleanup(reviews.close)
        before_review = self.http.h.events.list_events()
        with patch("socket.getaddrinfo", side_effect=AssertionError("Permission GET used DNS")):
            reviewed = reviews.inspect(
                **self.http.surface,
                preset_id=profile.record.preset_id,
                expected_revision=profile.record.revision,
                computer_allowance=1,
                delegation_lifetime_seconds=600,
            )
        self.assertTrue(
            all(item.grant_status == "active" for item in reviewed.inspection.requirements)
        )
        self.assertEqual(self.http.h.events.list_events(), before_review)
        with patch.object(fences, "_LOCK_TIMEOUT_MS", 100):
            fence = fences.acquire_memory_active_generation_exclusive_scope_fence(
                app_home=profile.home,
                provider_plugin_id=profile.record.document.memory_plugin_id,
                memory_scope_id=profile.record.document.memory_scope_id,
            )
            fence.release()
        self.assertEqual(self.http.h.requests(), [])
        self.assertFalse(self.http.h.computer_calls.exists())
        self.assertFalse(self.http.f.f.f.memory_log.exists())
        self.assertFalse((self.http.h.home / "embedding-calls").exists())
        self.assertFalse((self.http.h.home / "retention-calls").exists())
        pair_counts, probe = [], local()
        inspect_pair = SequentialADR121MemoryPairCurrentness.inspect_bound_memory_pair_currentness
        revalidate = _MemoryProfileCallerExecutionIdentity._revalidate_structure

        def count_structure(identity):
            if getattr(probe, "active", False):
                probe.count += 1
            return revalidate(identity)

        def inspect_once(pair, **values):
            if pair_counts or getattr(probe, "active", False):
                return inspect_pair(pair, **values)
            probe.active, probe.count = True, 0
            try:
                result = inspect_pair(pair, **values)
                if result is SEQUENTIAL_EXECUTION_CURRENT:
                    pair_counts.append(probe.count)
                return result
            finally:
                probe.active = False

        with (
            patch.object(
                _MemoryProfileCallerExecutionIdentity, "_revalidate_structure", count_structure
            ),
            patch.object(
                SequentialADR121MemoryPairCurrentness,
                "inspect_bound_memory_pair_currentness",
                inspect_once,
            ),
        ):
            # Reuses exact HTTP consent, worker model/tool/model, activity delivery,
            # one tool effect, two model calls, and the completed canonical receipt.
            self.http.test_hosted_endpoint_completes_the_real_model_tool_model_worker_flow()

        self.assertFalse(reviews._stopping.is_set())
        self.assertIn(reviewed.inspection.grant_requirements_snapshot_id, reviews._reviews)
        self.assertEqual(len(pair_counts), 1)
        self.structural_check_count = pair_counts[0]
        self.assertGreater(self.structural_check_count, 0)
        # The old nested validation tree required 343 full identity validations
        # for one pair inspection. Leave room for additional real boundary checks.
        self.assertLessEqual(self.structural_check_count, 96)
        completed = self.http.f.f.sessions.get_session(session_id=self.http.f.f.session_id).turns[
            -1
        ]
        inspected = inspect_function_tool_run(
            storage_provider=sqlite_storage_provider(self.http.h.home),
            home=self.http.h.home,
            job_id=completed.job_id,
        )
        self.assertEqual(inspected["classification"], "completed", inspected)
        self.assertEqual(inspected["record"]["move_count"], 4)
        self.assertEqual(inspected["record"]["known_attempt_count"], 1)
        self.assertEqual(
            self.http.f.f.f.memory_log.read_text().splitlines(),
            ["recall provider call sentinel", "observe provider call sentinel"],
        )
        observation_events = tuple(
            event
            for event in self.http.h.events.list_events_by_type(
                event_types=(SEQUENTIAL_OBSERVATION_TERMINAL_EVENT_TYPE,)
            )
            if event.payload["run_id"] == completed.run_id
        )
        self.assertEqual(len(observation_events), 1)
        self.observation_lane_state = observation_events[0].payload["observation_lane_state"]
        self.assertEqual(self.observation_lane_state, "succeeded")
        self.assertIsNotNone(observation_events[0].payload["memory_outcome_event_id"])
        self.assertIn("Synthetic remembered preference.", repr(self.http.h.requests()))
        self.assertGreater(self.source_discovery_count, 0)
        # This complete fixed profile previously required 2,359 discoveries.
        # Keep room for new boundaries without restoring repeated join scans.
        self.assertLessEqual(self.source_discovery_count, 1150)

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
