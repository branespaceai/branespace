"""Hosted permission observations release preparation before the caller resumes."""

from __future__ import annotations

import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import asdict, replace
from threading import Event
from unittest.mock import patch
from uuid import uuid4

from fastapi.testclient import TestClient

from branespace.app.server.features.agents.sequential_agent_run_composition_presets.function_tool_grants import (
    AppFunctionToolGrantReviews,
)
from branespace.app.services.agents.runs.sequential.callbacks.native.preparation import (
    NativeToolCompatibilityReviewRequired,
)
from branespace.app.services.agents.sequential_presets import (
    function_tool_grant_reviews as reviews_module,
)
from branespace.app.services.agents.sequential_presets import function_tool_grant_storage
from branespace.app.services.agents.sequential_presets.function_tool_authority import (
    FunctionToolAuthorityConflict,
    FunctionToolAuthorityOutcomeUnknown,
    FunctionToolAuthorityToolsChanged,
    FunctionToolAuthorityUnavailable,
    FunctionToolProfileAuthority,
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
from branespace.kernel.services.permissions.scoped_grants import ScopedPermissionGrantService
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

    def test_bound_memory_review_and_mutations_release_scope_before_return(self):
        harness, service, request, clock = self.setup_review(memory=True)
        before = harness.events.list_events()
        with patch("socket.getaddrinfo", side_effect=AssertionError("Unexpected network lookup")):
            missing = service.inspect(**request)
            self.assertTrue(
                any(item.grant_status != "active" for item in missing.inspection.requirements)
            )
            self.assertEqual(harness.events.list_events(), before)
            self.assert_released(harness, memory=True)

            snapshot_id = missing.inspection.grant_requirements_snapshot_id
            original_snapshot = self.snapshot_values(
                service._reviews[snapshot_id].metadata.snapshot
            )
            clock[0] += 1
            service.authorize_all(**self.authorize_command(request, missing))
            self.assertEqual(
                self.snapshot_values(service._reviews[snapshot_id].metadata.snapshot),
                original_snapshot,
            )
            after_authorize = harness.events.list_events()
            self.assertTrue(
                all(
                    event.event_type == "kernel.permission.scoped_granted"
                    for event in after_authorize[len(before) :]
                )
            )
            self.assert_released(harness, memory=True)

            active = service.inspect(**request)
            self.assertTrue(
                all(item.grant_status == "active" for item in active.inspection.requirements)
            )
            self.assertEqual(harness.events.list_events(), after_authorize)
            self.assert_released(harness, memory=True)

            retained = next(
                item for item in active.inspection.requirements if item.role == "memory_retention"
            )
            service.revoke(**self.revoke_command(request, active, retained))
            self.assertEqual(len(harness.events.list_events()), len(after_authorize) + 1)
            self.assert_released(harness, memory=True)

    def test_review_binding_uses_local_facts_before_the_owned_authority_read(self):
        from branespace.app.services.agents.tools.preparation.profile import (
            PreparedFunctionToolProfile,
        )

        for memory in (False, True):
            with self.subTest(memory=memory):
                harness, service, request, _ = self.setup_review(memory=memory)
                before = harness.events.list_events()
                with patch.object(
                    PreparedFunctionToolProfile,
                    "require_current",
                    side_effect=AssertionError("Independent review binding read"),
                ):
                    review = service.inspect(**request)
                self.assertTrue(review.inspection.requirements)
                self.assertEqual(harness.events.list_events(), before)
                self.assert_released(harness, memory=memory)

    def test_review_rejects_provider_disabled_after_local_binding_capture(self):
        from branespace.app.services.agents.tools.preparation.observations import (
            PreparationObservations,
        )
        from branespace.app.services.agents.tools.preparation.profile import (
            PreparedFunctionToolProfile,
        )
        from branespace.app.services.extensions.management.lifecycle.commands import disable_plugin

        harness, service, request, _ = self.setup_review()
        original = PreparedFunctionToolProfile._capture_review_binding
        original_stage = PreparationObservations.stage
        captured, changed = [], []
        before = harness.events.list_events()

        def capture(prepared, **values):
            binding = original(prepared, **values)
            captured.append(binding)
            return binding

        @contextmanager
        def stage(owner, **options):
            with original_stage(owner, **options) as current:
                yield current
            if captured and not changed:
                disable_plugin(
                    home=harness.home,
                    plugin_id=captured[-1].payload["model_provider_plugin_id"],
                    plugin_source_roots=(harness.root,),
                    command_origin="local.cli",
                )
                changed.append(True)

        with (
            patch.object(PreparedFunctionToolProfile, "_capture_review_binding", capture),
            patch.object(PreparationObservations, "stage", stage),
            self.assertRaises(FunctionToolAuthorityUnavailable),
        ):
            service.inspect(**request)
        self.assertEqual(changed, [True])
        self.assertFalse(service._reviews)
        self.assertFalse(
            any(
                event.event_type == "kernel.permission.scoped_granted"
                for event in harness.events.list_events()[len(before) :]
            )
        )
        self.assert_released(harness)

    def test_memory_callback_checks_share_one_fresh_observation_and_release_it(self):
        from branespace.app.services.memory.operation_coordination.active_generation import (
            binding_resolution as bindings,
        )
        from branespace.data_layer.sqlite.transactions import fixed_reads

        harness, service, request, _ = self.setup_review(memory=True)
        before = harness.events.list_events()
        observations = []
        original = bindings._validate_memory_profile_callback_host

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
            patch.object(bindings, "_validate_memory_profile_callback_host", side_effect=validate),
        ):
            self.assertTrue(service.inspect(**request).inspection.requirements)
        self.assertGreater(len(observations), 1)
        independent = [value for value in observations if value._refresh_host_changes is None]
        self.assertGreaterEqual(len(independent), 2)
        self.assertEqual(len({id(value) for value in independent}), len(independent))
        # Pure nested host checks share their owner's cut. Callback cuts are
        # independently acquired and must never borrow that host observation.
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

    def test_memory_final_sweep_shares_fresh_observation_and_releases_it(self):
        from branespace.app.services.memory.operation_coordination.active_generation import (
            profile_participant_admission as lanes,
        )
        from branespace.data_layer.sqlite.transactions import fixed_reads

        harness, service, request, _ = self.setup_review(memory=True)
        before = harness.events.list_events()
        observations = []
        original = lanes._validate_memory_profile_admitted_lanes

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
            patch.object(lanes, "_validate_memory_profile_admitted_lanes", side_effect=validate),
        ):
            self.assertTrue(service.inspect(**request).inspection.requirements)
        self.assertGreaterEqual(len(observations), 2)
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

    def test_memory_callback_observation_rejects_disable_before_the_next_boundary(self):
        from branespace.app.services.extensions.management.lifecycle.commands import disable_plugin
        from branespace.app.services.memory.operation_coordination.active_generation import (
            participant_materialization as participants,
        )

        harness, service, request, _ = self.setup_review(memory=True)
        original = participants._read_prepared_memory_profile_active_generation_pin_database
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
            patch.object(
                participants,
                "_read_prepared_memory_profile_active_generation_pin_database",
                observe,
            ),
            self.assertRaises(FunctionToolAuthorityUnavailable),
        ):
            service.inspect(**request)
        self.assertEqual(len(boundaries), 2)
        self.assertEqual(disabled, [True])
        self.assert_released(harness, memory=True)

    def test_memory_final_sweep_rejects_disable_before_its_fresh_observation(self):
        from branespace.app.services.extensions.management.lifecycle.commands import disable_plugin
        from branespace.app.services.memory.operation_coordination.active_generation import (
            plan_admission as lanes,
        )

        harness, service, request, _ = self.setup_review(memory=True)
        original = lanes._seal_memory_profile_admitted_lanes_without_callbacks
        boundaries = []

        def observe(**values):
            boundaries.append(None)
            if len(boundaries) == 2:
                disable_plugin(
                    home=harness.home,
                    plugin_id=memory_fixture.memory.PROVIDER_ONE_PLUGIN_ID,
                    plugin_source_roots=(harness.root,),
                    command_origin="local.cli",
                )
            return original(**values)

        with (
            patch.object(lanes, "_seal_memory_profile_admitted_lanes_without_callbacks", observe),
            self.assertRaises(FunctionToolAuthorityUnavailable),
        ):
            service.inspect(**request)
        self.assertEqual(len(boundaries), 2)
        self.assert_released(harness, memory=True)

    def test_provider_upgrade_grant_review_reports_changed_profile_without_writes(self):
        harness = self.harness()
        registry, service, _, request = self.web_review(harness)
        self.assertTrue(service.inspect(**request).inspection.requirements)
        service.close()
        registry.close()
        upgrade_model_runtime(harness)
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
        before = harness.events.list_events()
        grants = SQLiteScopedPermissionGrantStore(harness.connection).list_grants()
        with (
            TestClient(
                create_asgi_app(
                    services=services(
                        endpoint,
                        verifier=FakeAuthorityVerifier(authority_scope=request["authority_scope"]),
                    )
                )
            ) as client,
            patch("socket.getaddrinfo", side_effect=AssertionError("Unexpected network lookup")),
        ):
            response = client.get(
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
        before = harness.events.list_events()
        with (
            TestClient(
                create_asgi_app(
                    services=services(
                        endpoint,
                        verifier=FakeAuthorityVerifier(authority_scope=request["authority_scope"]),
                    )
                )
            ) as client,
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
                    response = client.get(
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
                    self.assertEqual(response.status_code, status, response.text)
                    self.assertEqual(response.json(), {"detail": detail})
                    self.assertEqual(response.headers["cache-control"], "no-store")
        self.assertEqual(harness.events.list_events(), before)
        self.assertEqual(harness.requests(), [])
        self.assertFalse(harness.computer_calls.exists())

    def test_native_compatibility_review_reason_survives_hosted_profile_preparation(self):
        harness = self.harness(native=True)
        _, service, _, request = self.web_review(harness)
        before = harness.events.list_events()
        with (
            patch(
                "branespace.app.services.agents.tools.preparation.profile."
                "prepare_sequential_native_tool",
                side_effect=NativeToolCompatibilityReviewRequired(),
            ),
            self.assertRaisesRegex(FunctionToolAuthorityToolsChanged, "^profile_tools_changed$"),
        ):
            service.inspect(**request)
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

    def test_original_review_keeps_grant_revision_compare_and_swap(self):
        harness, service, request, _ = self.setup_review()
        original = service.inspect(**request)
        other = service.inspect(**request)
        service.authorize_all(**self.authorize_command(request, other))
        before = harness.events.list_events()
        with self.assertRaises(FunctionToolAuthorityConflict):
            service.authorize_all(**self.authorize_command(request, original))
        self.assertEqual(harness.events.list_events(), before)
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

    def test_fresh_requirement_semantics_must_match_original_review(self):
        harness, service, request, _ = self.setup_review()
        review = service.inspect(**request)
        before = harness.events.list_events()
        derive = FunctionToolProfileAuthority._derive
        for change in ("destination", "approval", "order", "full_scope"):
            with self.subTest(change=change):

                def changed(authority, change=change):
                    requirements = derive(authority)
                    first = requirements[0]
                    if change == "order":
                        return tuple(reversed(requirements))
                    if change == "full_scope":
                        changed_request = replace(first.request)
                        changed_scope = to_json_compatible(changed_request.authority_scope)
                        changed_scope["model"]["model_id"] = "different-model"
                        object.__setattr__(changed_request, "authority_scope", changed_scope)
                        first = replace(first, request=changed_request)
                    else:
                        field, value = (
                            ("destination", "different-destination")
                            if change == "destination"
                            else ("operation_approval_class", "per_operation")
                        )
                        first = replace(first, view=replace(first.view, **{field: value}))
                    return (first, *requirements[1:])

                with (
                    patch.object(FunctionToolProfileAuthority, "_derive", changed),
                    patch.object(
                        ScopedPermissionGrantService, "grant_many_in_current_transaction"
                    ) as grant,
                    self.assertRaises(FunctionToolAuthorityUnavailable),
                ):
                    service.authorize_all(**self.authorize_command(request, review))
                grant.assert_not_called()
                self.assertEqual(harness.events.list_events(), before)
                self.assert_released(harness)

    def test_failed_cleanup_never_publishes_a_review(self):
        harness, service, request, _ = self.setup_review()
        # Assert the fatal cleanup report below, then let the fixture's existing
        # service.close cleanup run without reporting that same injected fault twice.
        self.addCleanup(setattr, service, "_cleanup_failed", False)
        before = harness.events.list_events()
        prepare = reviews_module.prepare_function_tool_web_roles

        @contextmanager
        def cleanup_failure(**values):
            with prepare(**values) as roles:
                yield roles
            raise RuntimeError("Synthetic cleanup failure")

        with (
            patch.object(reviews_module, "prepare_function_tool_web_roles", cleanup_failure),
            self.assertRaises(FunctionToolAuthorityUnavailable),
        ):
            service.inspect(**request)
        self.assertEqual(service._reviews, {})
        self.assertTrue(service._cleanup_failed)
        with (
            patch.object(
                reviews_module,
                "prepare_function_tool_web_roles",
                side_effect=AssertionError("Prepared after cleanup failure"),
            ) as forbidden_prepare,
            self.assertRaises(FunctionToolAuthorityUnavailable),
        ):
            service.inspect(**request)
        forbidden_prepare.assert_not_called()
        self.assertEqual(harness.events.list_events(), before)
        self.assert_released(harness)
        with self.assertRaisesRegex(FunctionToolAuthorityUnavailable, "cleanup_unavailable"):
            service.close()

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
