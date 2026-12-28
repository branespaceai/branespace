"""Hosted permission observations release preparation before the caller resumes."""

from __future__ import annotations

import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import asdict
from threading import Event
from unittest.mock import patch
from uuid import uuid4

from fastapi.testclient import TestClient

from branespace.app.server.features.agents.sequential_agent_run_composition_presets.function_tool_grants import (
    AppFunctionToolGrantReviews,
)
from branespace.app.services.agents.sequential_presets import (
    function_tool_grant_reviews as reviews_module,
)
from branespace.app.services.agents.sequential_presets import function_tool_grant_storage
from branespace.app.services.agents.sequential_presets.function_tool_authority import (
    FunctionToolAuthorityOutcomeUnknown,
    FunctionToolAuthorityUnavailable,
)
from branespace.data_layer.common.memory_corpus import coordination as fences
from branespace.data_layer.sqlite.governance.permissions.scoped_store import (
    SQLiteScopedPermissionGrantStore,
)
from branespace.kernel.domain.agents.presets.sequential_composition_presets import (
    SequentialAgentRunMemoryMode,
)
from branespace.kernel.domain.substrate.json_values import to_json_compatible
from branespace.kernel.domain.tools.agent.declarations.bindings import SavedToolBindingSet
from branespace.surfaces.http.application.asgi import create_asgi_app
from tests.integration.agents.function_tool_preparation.coordinators import (
    test_memory as memory_fixture,
)
from tests.integration.agents.function_tool_preparation.profiles import test_preparation as profile
from tests.integration.agents.function_tool_preparation.profiles.test_model_preparation import (
    upgrade_model_runtime,
)
from tests.integration.agents.function_tools.profiles.test_http_presets import (
    AUTHORIZATION,
    PATH,
    services,
)
from tests.support.http.fakes import FakeAuthorityVerifier


class FunctionToolGrantReviewResourceTests(unittest.TestCase):
    harness = profile.FunctionToolProfilePreparationTests.harness
    arguments = profile.FunctionToolProfilePreparationTests.arguments
    web_review = profile.FunctionToolProfilePreparationTests.web_review
    replace_profile = profile.FunctionToolProfilePreparationTests.replace_profile

    def setup_review(self, *, memory=False):
        harness = self.harness()
        if memory:
            harness.memory_log = memory_fixture.install_memory(harness)
            self.replace_profile(
                harness,
                memory_mode=SequentialAgentRunMemoryMode.BOUND,
                memory_plugin_id=memory_fixture.memory.PROVIDER_ONE_PLUGIN_ID,
                memory_recall_provider_id=memory_fixture.memory._provider_id(1, "recall"),
                memory_observe_provider_id=memory_fixture.memory._provider_id(1, "observe"),
                memory_scope_id="fixture.memory.scope.v1",
                function_tool_bindings=SavedToolBindingSet(()),
            )
        _, service, _, request = self.web_review(harness)
        clock = [100.0]
        service._clock = lambda: clock[0]
        harness.review_preparations = set(harness.mounted.computer_resources._preparations)
        return harness, service, request, clock

    @staticmethod
    def authorize_command(request, review):
        return {
            key: request[key]
            for key in ("authority_scope", "shell_origin", "presenter_session_id", "preset_id")
        } | {
            "expected_preset_revision": review.inspection.preset_revision,
            "grant_requirements_snapshot_id": review.inspection.grant_requirements_snapshot_id,
            "idempotency_key": str(uuid4()),
        }

    @staticmethod
    def revoke_command(request, review, requirement):
        return {
            key: request[key]
            for key in ("authority_scope", "shell_origin", "presenter_session_id", "preset_id")
        } | {
            "expected_preset_revision": review.inspection.preset_revision,
            "requirement_id": requirement.requirement_id,
            "expected_grant_revision": requirement.grant_revision,
            "idempotency_key": str(uuid4()),
        }

    def assert_released(self, harness, *, memory=False):
        self.assertEqual(
            set(harness.mounted.computer_resources._preparations), harness.review_preparations
        )
        if memory:
            # A 100 ms SQLite fence budget makes a retained review fail promptly,
            # instead of waiting for production's 60-second lock timeout.
            with patch.object(fences, "_LOCK_TIMEOUT_MS", 100):
                fence = fences.acquire_memory_active_generation_exclusive_scope_fence(
                    app_home=harness.home,
                    provider_plugin_id=memory_fixture.memory.PROVIDER_ONE_PLUGIN_ID,
                    memory_scope_id="fixture.memory.scope.v1",
                )
                fence.release()
            self.assertFalse(harness.memory_log.exists())
            self.assertFalse((harness.home / "embedding-calls").exists())
            self.assertFalse((harness.home / "retention-calls").exists())
        self.assertEqual(harness.requests(), [])
        self.assertFalse(harness.computer_calls.exists())

    def states(self, harness, review):
        store = SQLiteScopedPermissionGrantStore(harness.connection)
        return tuple(
            store.get_current_with_event_revision(**asdict(item.grant))
            for item in review.inspection.requirements
        )

    @staticmethod
    def snapshot_values(snapshot):
        return (
            snapshot.identity,
            snapshot.deadline,
            tuple(
                (
                    asdict(item.view),
                    asdict(item.request.grant),
                    to_json_compatible(item.request.authority_scope),
                )
                for item in snapshot.requirements
            ),
        )

    def _review_observations(self, module, method):
        from branespace.data_layer.sqlite.transactions import fixed_reads

        harness, service, request, _ = self.setup_review(memory=True)
        before = harness.events.list_events()
        observations = []
        original = getattr(module, method)

        def validate(**values):
            observation = values["runtime_observation"]
            self.assertIsNotNone(observation)
            observations.append(observation)
            count = reads.call_count
            original(**values)
            self.assertEqual(reads.call_count, count)

        with (
            patch.object(
                fixed_reads,
                "observe_preparation_current",
                wraps=fixed_reads.observe_preparation_current,
            ) as reads,
            patch.object(module, method, side_effect=validate),
        ):
            self.assertTrue(service.inspect(**request).inspection.requirements)
        return harness, before, observations

    def _assert_observations_released(self, harness, before, observations):
        seen = set()
        for observation in observations:
            if id(observation) in seen:
                self.assertIsNotNone(observation._refresh_host_changes)
            seen.add(id(observation))
        for observation in observations:
            with self.assertRaises(ValueError):
                observation.finish()
        self.assertEqual(harness.events.list_events(), before)
        self.assert_released(harness, memory=True)

    def test_overlapping_reviews_wait_boundedly_and_prepare_independent_snapshots(self):
        harness, service, request, _ = self.setup_review()
        before = harness.events.list_events()
        entered, release, queued = Event(), Event(), Event()
        original_dispatch, original_put = service._dispatch, service._queue.put_nowait
        calls = []

        def dispatch(action, values):
            calls.append(action)
            if len(calls) == 1:
                entered.set()
                if not release.wait(10):
                    raise AssertionError("test did not release the first review")
            return original_dispatch(action, values)

        def enqueue(call):
            original_put(call)
            if entered.is_set():
                queued.set()

        with (
            patch.object(service, "_dispatch", side_effect=dispatch),
            patch.object(service._queue, "put_nowait", side_effect=enqueue),
            ThreadPoolExecutor(max_workers=2) as executor,
        ):
            first = executor.submit(service.inspect, **request)
            try:
                self.assertTrue(entered.wait(5))
                second = executor.submit(service.inspect, **request)
                self.assertTrue(queued.wait(5))
                self.assertEqual(calls, ["inspect"])
                with self.assertRaises(FunctionToolAuthorityUnavailable):
                    service.inspect(**request)
                with self.assertRaises(FunctionToolAuthorityUnavailable):
                    service.authorize_all(**request)
            finally:
                release.set()
            first_review, second_review = first.result(10), second.result(10)
        self.assertNotEqual(
            first_review.inspection.grant_requirements_snapshot_id,
            second_review.inspection.grant_requirements_snapshot_id,
        )
        self.assertEqual(calls, ["inspect", "inspect"])
        self.assertEqual(service._pending, 0)
        self.assertEqual(harness.events.list_events(), before)
        self.assert_released(harness)

    def _assert_disable_rejected(self, module, method):
        from branespace.app.services.extensions.management.lifecycle.commands import disable_plugin

        harness, service, request, _ = self.setup_review(memory=True)
        original = getattr(module, method)
        boundaries = []
        disabled = []

        def observe(**values):
            boundaries.append(None)
            if len(boundaries) == 2:
                disable_plugin(
                    home=harness.home,
                    plugin_id=memory_fixture.memory.PROVIDER_ONE_PLUGIN_ID,
                    plugin_source_roots=(harness.root,),
                    command_origin="local.cli",
                )
                disabled.append(True)
            return original(**values)

        with (
            patch.object(module, method, observe),
            self.assertRaises(FunctionToolAuthorityUnavailable),
        ):
            service.inspect(**request)
        self.assertEqual(len(boundaries), 2)
        self.assertEqual(disabled, [True])
        self.assert_released(harness, memory=True)

    def test_memory_callback_observation_rejects_disable_before_the_next_boundary(self):
        from branespace.app.services.memory.operation_coordination.active_generation import (
            participant_materialization as participants,
        )

        self._assert_disable_rejected(
            participants, "_read_prepared_memory_profile_active_generation_pin_database"
        )

    def test_memory_final_sweep_rejects_disable_before_its_fresh_observation(self):
        from branespace.app.services.memory.operation_coordination.active_generation import (
            plan_admission as lanes,
        )

        self._assert_disable_rejected(
            lanes, "_seal_memory_profile_admitted_lanes_without_callbacks"
        )

    def _grant_endpoint(self, harness):
        registry, _, _, request = self.web_review(harness)
        endpoint = AppFunctionToolGrantReviews(
            home=harness.home,
            plugin_source_roots=(harness.root,),
            mounted_runtime=harness.mounted,
            remote_catalog=None,
            presenter_registry=registry,
            shell_origin=request["shell_origin"],
        )
        self.addCleanup(endpoint.close)
        return endpoint, request

    @staticmethod
    def _grant_client(endpoint, request):
        return TestClient(
            create_asgi_app(
                services=services(
                    endpoint,
                    verifier=FakeAuthorityVerifier(authority_scope=request["authority_scope"]),
                )
            )
        )

    @staticmethod
    def _get_requirements(client, harness, request):
        return client.get(
            f"{PATH}/{harness.preset.preset_id}/grant-requirements",
            headers=AUTHORIZATION
            | {
                "Origin": request["shell_origin"],
                "Branespace-Presenter-Session-Id": request["presenter_session_id"],
            },
            params={
                key: request[key]
                for key in (
                    "expected_revision",
                    "computer_allowance",
                    "delegation_lifetime_seconds",
                )
            },
        )

    def test_provider_upgrade_grant_review_reports_changed_profile_without_writes(self):
        harness = self.harness()
        registry, service, _, request = self.web_review(harness)
        self.assertTrue(service.inspect(**request).inspection.requirements)
        service.close()
        registry.close()
        upgrade_model_runtime(harness)
        endpoint, request = self._grant_endpoint(harness)
        before = harness.events.list_events()
        grants = SQLiteScopedPermissionGrantStore(harness.connection).list_grants()
        with (
            self._grant_client(endpoint, request) as client,
            patch("socket.getaddrinfo", side_effect=AssertionError("Unexpected network lookup")),
        ):
            response = self._get_requirements(client, harness, request)
        self.assertEqual(response.status_code, 409, response.text)
        self.assertEqual(response.json(), {"detail": "profile_tools_changed"})
        self.assertEqual(response.headers["cache-control"], "no-store")
        self.assertEqual(harness.events.list_events(), before)
        self.assertEqual(SQLiteScopedPermissionGrantStore(harness.connection).list_grants(), grants)
        self.assertEqual(harness.requests(), [])
        self.assertFalse(harness.computer_calls.exists())

    def test_expired_catalog_is_recoverable_http_state_without_discovery_or_writes(self):
        from branespace.app.services.agents.tools.preparation.profile import (
            FunctionToolProfileToolsExpired,
            FunctionToolProfileUnavailable,
        )

        harness = self.harness()
        endpoint, request = self._grant_endpoint(harness)
        before = harness.events.list_events()
        with (
            self._grant_client(endpoint, request) as client,
            patch("socket.getaddrinfo", side_effect=AssertionError("Unexpected discovery")),
        ):
            for error, status, detail in (
                (FunctionToolProfileToolsExpired, 409, "profile_catalog_expired"),
                (
                    FunctionToolProfileUnavailable,
                    503,
                    "Function tool profile service is unavailable.",
                ),
            ):
                with (
                    self.subTest(error=error.__name__),
                    patch(
                        "branespace.app.services.agents.sessions.runtime."
                        "function_tool_preparation.prepare_function_tool_profile",
                        side_effect=error,
                    ),
                ):
                    response = self._get_requirements(client, harness, request)
                    self.assertEqual(response.status_code, status, response.text)
                    self.assertEqual(response.json(), {"detail": detail})
                    self.assertEqual(response.headers["cache-control"], "no-store")
        self.assertEqual(harness.events.list_events(), before)
        self.assertEqual(harness.requests(), [])
        self.assertFalse(harness.computer_calls.exists())

    def test_duplicate_and_stale_profile_revocation_need_no_preparation(self):
        harness, service, request, _ = self.setup_review()
        review = service.inspect(**request)
        command = self.authorize_command(request, review)
        service.authorize_all(**command)
        active = service.inspect(**request)
        self.replace_profile(harness, display_name="Changed after permission review")
        before = harness.events.list_events()
        with patch.object(
            reviews_module,
            "prepare_function_tool_web_roles",
            side_effect=AssertionError("Prepared stale resources"),
        ) as prepare:
            self.assertTrue(service.authorize_all(**command).duplicate)
            self.assertEqual(harness.events.list_events(), before)
            selected = active.inspection.requirements[0]
            service.revoke(**self.revoke_command(request, active, selected))
            after_revoke = harness.events.list_events()
            self.assertTrue(service.authorize_all(**command).duplicate)
            self.assertEqual(harness.events.list_events(), after_revoke)
            self.assertEqual(self.states(harness, active)[0][0].status.value, "revoked")
            prepare.assert_not_called()
        self.assertEqual(self.states(harness, active)[0][0].status.value, "revoked")
        self.assertEqual(len(harness.events.list_events()), len(before) + 1)
        self.assert_released(harness)

    def test_expiry_during_new_preparation_never_renews_review_deadline(self):
        harness, service, request, clock = self.setup_review()
        review = service.inspect(**request)
        before = harness.events.list_events()
        prepare = reviews_module.prepare_function_tool_web_roles

        @contextmanager
        def delayed(**values):
            with prepare(**values) as roles:
                clock[0] += review.inspection.expires_in_seconds
                yield roles

        with (
            patch.object(reviews_module, "prepare_function_tool_web_roles", delayed),
            self.assertRaises(FunctionToolAuthorityUnavailable),
        ):
            service.authorize_all(**self.authorize_command(request, review))
        self.assertEqual(harness.events.list_events(), before)
        self.assert_released(harness)

    def test_postcommit_cleanup_failure_preserves_same_key_reconciliation(self):
        harness, service, request, _ = self.setup_review()
        self.addCleanup(setattr, service, "_cleanup_failed", False)
        review = service.inspect(**request)
        command = self.authorize_command(request, review)
        prepare = reviews_module.prepare_function_tool_web_roles

        @contextmanager
        def cleanup_failure(**values):
            with prepare(**values) as roles:
                yield roles
            raise RuntimeError("Synthetic cleanup failure after grant commit")

        with (
            patch.object(reviews_module, "prepare_function_tool_web_roles", cleanup_failure),
            self.assertRaises(FunctionToolAuthorityOutcomeUnknown),
        ):
            service.authorize_all(**command)
        self.assertTrue(service._cleanup_failed)
        self.assertTrue(
            all(record.status.value == "active" for record, _ in self.states(harness, review))
        )
        self.assert_released(harness)
        before = harness.events.list_events()
        with patch.object(
            reviews_module,
            "prepare_function_tool_web_roles",
            side_effect=AssertionError("Duplicate prepared after cleanup failure"),
        ) as forbidden_prepare:
            self.assertTrue(service.authorize_all(**command).duplicate)
            forbidden_prepare.assert_not_called()
        self.assertEqual(harness.events.list_events(), before)
        with self.assertRaisesRegex(FunctionToolAuthorityUnavailable, "cleanup_unavailable"):
            service.close()

    def test_unknown_acknowledgement_releases_resources_and_duplicate_does_not_write(self):
        harness, service, request, _ = self.setup_review(memory=True)
        review = service.inspect(**request)
        command = self.authorize_command(request, review)
        original = function_tool_grant_storage.grant_writer

        @contextmanager
        def lose_ack(*args):
            with original(*args) as phase:
                yield phase
            raise FunctionToolAuthorityOutcomeUnknown("tool_profile_grant_outcome_unknown")

        with (
            patch(
                "branespace.app.services.agents.sequential_presets.function_tool_authority.grant_writer",
                lose_ack,
            ),
            self.assertRaises(FunctionToolAuthorityOutcomeUnknown),
        ):
            service.authorize_all(**command)
        self.assertTrue(
            all(record.status.value == "active" for record, _ in self.states(harness, review))
        )
        self.assert_released(harness, memory=True)
        before = harness.events.list_events()
        with patch.object(
            reviews_module,
            "prepare_function_tool_web_roles",
            side_effect=AssertionError("Duplicate prepared resources"),
        ) as prepare:
            self.assertTrue(service.authorize_all(**command).duplicate)
            prepare.assert_not_called()
        self.assertEqual(harness.events.list_events(), before)
        self.assert_released(harness, memory=True)
