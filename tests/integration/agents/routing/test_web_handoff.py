"""Routed decisions enter existing HTTP and hosted Agent execution boundaries."""

import time
import unittest
from contextlib import ExitStack, contextmanager, nullcontext
from dataclasses import replace
from threading import Event
from types import SimpleNamespace
from unittest.mock import patch

from fastapi.testclient import TestClient

from branespace.app.server.features.agents.agent_sessions.composition import AppAgentSessionEndpoint
from branespace.app.server.features.agents.agent_sessions.routing import AppRoutingSessionEndpoint
from branespace.app.services.agents.routing.invocation import RoutingInvocationResult
from branespace.app.services.agents.routing.storage import routing_session
from branespace.kernel.domain.agents.presets.routing_presets import RoutingProfileCandidate
from branespace.surfaces.http.application.asgi import create_asgi_app
from branespace.surfaces.http.features.agents.agent_sessions.function_tool_contracts import (
    FunctionToolWebEndpointConflict,
    FunctionToolWebEndpointOutcomeUnknown,
)
from branespace.surfaces.http.features.agents.agent_sessions.routing_contracts import (
    RoutingSubmissionRejected,
)
from tests.integration.agents.function_tool_preparation.submissions import (
    test_submission as hosted_fixture,
)
from tests.integration.agents.routing import test_submission as routing_fixture
from tests.integration.agents.sessions.http_session_fixtures import route_services
from tests.support.extensions.mcp_gateway import fault_server, reply, tool


class RoutingHttpTests(unittest.TestCase):
    def setUp(self):
        self.f = routing_fixture.RoutingSubmissionTests()
        self.f.addCleanup = self.addCleanup
        self.f.setUp()
        self.client = TestClient(
            create_asgi_app(
                services=replace(
                    route_services(self.f.sessions), routing_submission_endpoint=self.f.owner
                )
            )
        )
        self.addCleanup(self.client.close)
        self.path = f"/api/v1/agent-sessions/{self.f.session}/routing-turns"
        self.headers = {
            "Authorization": "Bearer local-secret",
            "Origin": self.f.surface["shell_origin"],
            "Branespace-Presenter-Session-Id": self.f.surface["presenter_session_id"],
            "Idempotency-Key": "routed-request",
        }
        self.body = dict(
            router_profile_id=self.f.profile.profile_id,
            expected_revision=self.f.profile.revision,
            goal=[{"type": "text", "text": "task"}],
            computer_allowance=1,
            delegation_lifetime_seconds=60,
        )

    def test_http_quick_receipt_poll_and_lazy_provenance_preserve_target_identity(self):
        response = self.client.post(self.path, headers=self.headers, json=self.body)
        self.assertEqual(response.status_code, 202, response.text)
        self.assertEqual(response.json()["state"], "reserved")
        self.assertEqual(response.headers["cache-control"], "no-store")
        self.assertTrue(self.f.started.wait(5))
        owner = self.f.owner
        with patch(routing_fixture._OWNER + ".routing_session", wraps=routing_session) as visits:
            pending = self.client.get(self.path + "/submission", headers=self.headers)
            self.assertEqual(pending.status_code, 200, pending.text)
            visits.assert_called_once_with(owner._execution, readonly=True)
        self.assertEqual(pending.json()["state"], "classifying")
        self.assertIsNone(pending.json()["submission"])
        foreign = self.path.replace(self.f.session, self.f.surface["presenter_session_id"])
        with patch(
            "branespace.app.services.models.context.progress.routing_context_progress"
        ) as progress:
            self.assertEqual(
                self.client.get(foreign + "/submission", headers=self.headers).status_code, 404
            )
            progress.assert_not_called()
        final = self.f.wait()
        polled = self.client.get(self.path + "/submission", headers=self.headers)
        self.assertEqual(polled.status_code, 200, polled.text)
        self.assertEqual(polled.json()["state"], "submitted")
        turn = final["submission"].turn
        with patch(routing_fixture._OWNER + ".routing_session", wraps=routing_session) as visits:
            provenance = self.client.get(
                f"/api/v1/agent-sessions/{self.f.session}/turns/{turn.turn_id}/routing",
                headers=self.headers,
            )
            visits.assert_called_once_with(owner._execution, readonly=True)
        self.assertEqual(provenance.status_code, 200, provenance.text)
        self.assertEqual(
            provenance.json()["selected_target"]["preset_id"], self.f.candidate.preset_id
        )

    def test_deadline_uses_writer_state_if_classifier_started_after_status_read(self):
        release_worker = Event()
        self.addCleanup(release_worker.set)
        serve = self.f.owner._serve_admitted
        read_progress = self.f.owner._read_progress

        def wait_to_start(*args):
            if release_worker.wait(5):
                serve(*args)

        def start_after_snapshot(*args):
            observed = read_progress(*args)
            if not release_worker.is_set():
                self.assertEqual(observed[0].state, "reserved")
                release_worker.set()
                self.assertTrue(self.f.started.wait(5))
                with self.f.owner._lock:
                    attempt = observed[0].attempt_id
                    cancellation, thread, _ = self.f.owner._owners[attempt]
                    self.f.owner._owners[attempt] = cancellation, thread, 0
            return observed

        with (
            patch.object(self.f.owner, "_serve_admitted", side_effect=wait_to_start),
            patch.object(self.f.owner, "_read_progress", side_effect=start_after_snapshot),
        ):
            accepted = self.client.post(self.path, headers=self.headers, json=self.body)
            self.assertEqual(accepted.status_code, 202, accepted.text)
            polled = self.client.get(self.path + "/submission", headers=self.headers)
            self.assertEqual(polled.status_code, 200, polled.text)
            expired = polled.json()
        self.assertEqual(
            (expired["state"], expired["reason_code"]),
            ("outcome_unknown", "routing_deadline_exceeded"),
        )
        self.assertEqual(self.f.wait()["state"], "outcome_unknown")
        self.assertEqual(self.f.service.get_session(session_id=self.f.session).turns, ())

    def test_closed_input_and_trusted_presenter_headers_precede_classification(self):
        for body in (
            {**self.body, "target_alias": "invented"},
            {**self.body, "preset_id": self.f.candidate.preset_id},
            {**self.body, "app_document_grant": self.f.session},
        ):
            rejected = self.client.post(self.path, headers=self.headers, json=body)
            self.assertEqual(rejected.status_code, 422, rejected.text)
        missing = self.client.post(
            self.path,
            headers={
                key: value
                for key, value in self.headers.items()
                if key != "Branespace-Presenter-Session-Id"
            },
            json=self.body,
        )
        self.assertEqual(missing.status_code, 422)
        self.assertEqual(self.f.calls, [])


class RoutingFunctionToolHandoffTests(unittest.TestCase):
    def test_selected_catalog_lineage_uses_one_snapshot_without_renewing_expired_readiness(self):
        from branespace.app.services.governance.connections.catalog import saved_observations
        from branespace.data_layer.sqlite.governance.connections.remote_catalog import (
            SQLiteCatalogOperationStore,
        )
        from tests.support.connections.fixtures import last_event_sequence

        fixture = hosted_fixture.FunctionToolHostedWebEndpointTests()
        fixture.addCleanup = self.enterContext(ExitStack()).callback
        fixture.setUp()
        remote = fixture.f.f.f
        bindings = tuple(
            item
            for item in fixture.f.roles.profile.record.document.function_tool_bindings.bindings
            if item.payload["source_class"] == "remote_mcp"
        )
        original = SQLiteCatalogOperationStore.saved_observation_with_readiness_and_authorization
        reads = []

        def observe(store, revision, *, readiness_revision=None, selected_definitions=None):
            reads.append((revision, readiness_revision, selected_definitions))
            return original(
                store,
                revision,
                readiness_revision=readiness_revision,
                selected_definitions=selected_definitions,
            )

        before = last_event_sequence(fixture.h.home)
        clock = SimpleNamespace(
            time_ns=lambda: remote.observation.expires_at_epoch_ms * 1_000_000,
            monotonic_ns=time.monotonic_ns,
        )
        with (
            patch.object(
                SQLiteCatalogOperationStore,
                "saved_observation_with_readiness_and_authorization",
                observe,
            ),
            patch.object(saved_observations, "time", clock),
            patch("socket.getaddrinfo", side_effect=AssertionError("Metadata read made DNS")),
        ):
            observed = saved_observations.selected_binding_observations(remote.catalog, bindings)
        self.assertEqual(len(observed), 1)
        definitions = tuple(
            sorted(
                {
                    (
                        item.payload["remote_tool_id"],
                        item.payload["observed_remote_definition_digest"],
                    )
                    for item in bindings
                }
            )
        )
        self.assertEqual(
            reads, [(bindings[0].payload["observed_catalog_revision"], None, definitions)]
        )
        self.assertLessEqual(observed[0].cutoff_ns, time.monotonic_ns())
        self.assertEqual(last_event_sequence(fixture.h.home), before)

    def test_existing_hosted_worker_approvals_and_effect_custody_survive_routed_acceptance(self):
        self.exercise_routed_worker(expired=False)

    def test_routed_mcp_uses_fresh_reads_with_an_explicit_storage_provider(self):
        self.exercise_routed_worker(expired=False, explicit_provider=True)

    def test_table_follow_up_completes_on_a_legacy_profile_with_its_original_receipt(self):
        self.exercise_routed_worker(expired=False, image_follow_up=True)

    def test_expired_selected_catalog_refreshes_once_before_routed_agent_acceptance(self):
        self.exercise_routed_worker(expired=True)

    def test_slow_acceptance_observes_the_same_owner_after_acknowledgement_timeout(self):
        self.exercise_routed_worker(expired=False, delayed_ack=True)

    def exercise_routed_worker(
        self, *, expired, delayed_ack=False, image_follow_up=False, explicit_provider=False
    ):
        from branespace.app.services.agents.sessions.runtime import function_tool_web
        from tests.integration.agents.function_tools.storage import test_launch

        worker = test_launch.worker_fixture.WORKER_SOURCE.replace(
            "layout=base,", "layout=(*context.conversation_history_handles, *base),"
        )
        fixture = hosted_fixture.FunctionToolHostedWebEndpointTests()
        fixture.addCleanup = self.enterContext(ExitStack()).callback
        with patch.object(test_launch.worker_fixture, "WORKER_SOURCE", worker):
            fixture.setUp()
        target = fixture.f.roles.profile.record
        candidate = RoutingProfileCandidate(
            "agent",
            "agent.run.composition_preset.sequential_function_tools_trusted_host.v1",
            target.preset_id,
            target.revision,
            "Use selected tools",
        )
        profile = SimpleNamespace(
            profile_id="preset_" + "e" * 32,
            revision="rev_" + "f" * 32,
            status="active",
            document=SimpleNamespace(
                router_provider_id="ai.example.router.default",
                preparation_timeout_seconds=300,
                candidates=(candidate,),
                fallback_alias=None,
            ),
        )
        execution = fixture.f.f.sessions._execution
        if explicit_provider:
            from branespace.app.services.agents.sessions.personal.storage import (
                select_personal_execution_storage,
            )

            execution = select_personal_execution_storage(fixture.h.home, execution.provider)
            self.assertIsNone(execution.expected_history)
        owner = AppRoutingSessionEndpoint(
            app_home=fixture.h.home,
            plugin_source_roots=fixture.f.roles.profile.source_roots,
            mounted_runtime=fixture.f.roles.profile.mounted_runtime,
            session_endpoint=AppAgentSessionEndpoint(service=fixture.f.f.sessions, worker=None),
            function_tool_endpoint=fixture.endpoint,
            remote_catalog=fixture.f.f.f.catalog,
            execution=execution,
        )
        self.addCleanup(owner.close)
        cached = []
        catalog_requests = []
        remote = fixture.f.f.f

        def routed_submit(**changes):
            command = dict(
                session_id=fixture.f.f.session_id,
                router_profile_id=profile.profile_id,
                expected_revision=profile.revision,
                text_blocks=("Use the selected tool, then answer.",),
                computer_allowance=1,
                delegation_lifetime_seconds=600,
                idempotency_key=fixture.f.f.key,
                **fixture.surface,
            )
            if image_follow_up:
                command.update(
                    text_blocks=("Put the data points in a table.",),
                    attachments=[
                        dict(
                            position=1,
                            artifact_id="00000000-0000-4000-8000-000000000001",
                            artifact_version_id="00000000-0000-4000-8000-000000000002",
                            content_object_id="a" * 64,
                            display_name="forecast.png",
                            media_type="image/png",
                            size_bytes=123,
                        )
                    ],
                    attachment_egress_confirmed=True,
                )
            command.update(changes)
            with (
                fault_server(
                    remote.http,
                    lambda body, _: reply(body, {"tools": [tool("first"), tool("second")]}),
                )
                if expired
                else nullcontext(())
            ) as requests:
                try:
                    receipt = owner.submit(**command)
                except RoutingSubmissionRejected as error:
                    raise FunctionToolWebEndpointConflict() from error
                with owner._lock:
                    retained = owner._owners.get(receipt["attempt_id"])
                if retained is not None:
                    retained[1].join(10)
                    self.assertFalse(retained[1].is_alive())
                catalog_requests.extend(requests)
            final = owner.read_submission(
                session_id=fixture.f.f.session_id,
                idempotency_key=fixture.f.f.key,
                **fixture.surface,
            )
            self.assertEqual(final["state"], "submitted")
            if not cached:
                cached.append(final["submission"])
            self.assertEqual(final["submission"].turn.turn_id, cached[0].turn.turn_id)
            return cached[0]

        fixture.submit = routed_submit
        clocks = ExitStack()
        self.addCleanup(clocks.close)
        lost_acknowledgements = []
        if delayed_ack:
            release = Event()
            self.addCleanup(release.set)
            prepare = function_tool_web.prepare_function_tool_web_roles
            submit = fixture.endpoint.submit

            @contextmanager
            def held_preparation(**selectors):
                if not release.wait(10):
                    raise AssertionError("The acknowledgement gate was not released.")
                with prepare(**selectors) as roles:
                    yield roles

            def lost_acknowledgement(**command):
                try:
                    with patch.object(function_tool_web, "_MAX_WAIT_MS", 5):
                        return submit(**command)
                except FunctionToolWebEndpointOutcomeUnknown:
                    lost_acknowledgements.append(command["idempotency_key"])
                    raise
                finally:
                    release.set()

            clocks.enter_context(
                patch.object(function_tool_web, "prepare_function_tool_web_roles", held_preparation)
            )
            clocks.enter_context(patch.object(fixture.endpoint, "submit", lost_acknowledgement))
        if expired:
            # Advance the catalog's two-clock witness, without moving the
            # independent Run/tool UTC deadline clock five minutes forward.
            catalog_clock = SimpleNamespace(
                time_ns=lambda: remote.observation.expires_at_epoch_ms * 1_000_000,
                monotonic_ns=time.monotonic_ns,
                monotonic=time.monotonic,
            )
            for module in (
                "branespace.app.services.governance.connections.catalog.discovery",
                "branespace.app.services.governance.connections.catalog.context",
                "branespace.app.services.governance.connections.catalog.runtime_observation",
                "branespace.app.services.governance.connections.catalog.saved_observations",
                "branespace.app.services.agents.routing.catalog_readiness",
            ):
                clocks.enter_context(patch(module + ".time", catalog_clock))
        with (
            patch.object(owner, "_profile", return_value=profile),
            patch(
                "branespace.app.server.features.agents.agent_sessions.routing.inspect_router_binding",
                return_value=SimpleNamespace(classifier=None),
            ),
            patch(
                "branespace.app.server.features.agents.agent_sessions.routing.routing_context",
                return_value=((), None),
            ),
            patch(
                "branespace.app.services.agents.routing_profiles.authority.require_routing_profile_authority",
                return_value=(),
            ),
            patch(
                "branespace.app.services.agents.routing.invocation.invoke_profile_route",
                return_value=RoutingInvocationResult("selected", target_alias="agent"),
            ) as invoke,
        ):
            fixture.exercise_hosted_tool_worker(retire=False)
        self.assertEqual(invoke.call_count, 1)
        self.assertEqual(len(lost_acknowledgements), 1 if delayed_ack else 0)
        self.assertEqual(len(catalog_requests), 1 if expired else 0)
        self.assertTrue(all(body["method"] == "tools/list" for _, _, body in catalog_requests))
        self.assertEqual(fixture.h.preset, target)
        route = owner.for_turn(
            session_id=fixture.f.f.session_id, turn_id=cached[0].turn.turn_id, **fixture.surface
        )
        self.assertEqual(route["router_profile_id"], profile.profile_id)
        self.assertEqual(route["submission"].turn.state, "completed")
        if image_follow_up:
            self.assertEqual(route["reason_code"], "routing_images_omitted")
            self.assertEqual(tuple(route["submission"].turn.attachments), ())
            self.assertEqual(
                route["submission"].turn.submitted_text_blocks, ("Put the data points in a table.",)
            )


class RoutingCatalogPreflightTests(unittest.TestCase):
    """Closed preflight branching; real catalog/turn composition is exercised above."""

    def setUp(self):
        from branespace.app.services.agents.routing import catalog_readiness as readiness
        from branespace.app.services.governance.connections.catalog.discovery import (
            RemoteCatalogDiscovery,
        )

        self.readiness = readiness
        self.catalog = object.__new__(RemoteCatalogDiscovery)
        self.catalog._mounted = SimpleNamespace(
            loading_result=SimpleNamespace(activated_manifest_digests=())
        )
        self.fresh, self.calls, self.checked = set(), [], []
        self.latest = dict(
            status="observed",
            dispatch_status="completed",
            diagnostic_code=None,
            operation_deadline_epoch_ms=time.time_ns() // 1_000_000 + 60_000,
        )
        self.deadline_ns = time.monotonic_ns() + 30_000_000_000
        self.bindings = tuple(
            SimpleNamespace(
                payload={
                    "source_class": "remote_mcp",
                    "source": source,
                    "observed_catalog_revision": index + 1,
                    "remote_client_options_snapshot_id": source,
                }
            )
            for index, source in enumerate(("first", "second"))
        )
        self.profile = SimpleNamespace(
            document=SimpleNamespace(function_tool_bindings=SimpleNamespace(bindings=self.bindings))
        )
        self.review = SimpleNamespace(
            authority_requirement_id="exact-review",
            grant_status="active",
            grant_revision=3,
            selection_revision=2,
        )
        self.catalog._authority = SimpleNamespace(inspect_saved=lambda **_: self.review)
        self.catalog.inspect_latest = lambda **_: SimpleNamespace(**self.latest)
        self.catalog.discover_command = self.discover
        self.enterContext(patch.object(readiness, "selected_binding_observations", self.observe))

    def observe(self, catalog, bindings):
        self.assertIs(catalog, self.catalog)
        self.checked.append(tuple(item.payload["source"] for item in bindings))
        return tuple(
            SimpleNamespace(
                cutoff_ns=time.monotonic_ns() + (300_000_000_000 if source in self.fresh else 0),
                expires_at_epoch_ms=time.time_ns() // 1_000_000
                + (300_000 if source in self.fresh else 0),
                journal=SimpleNamespace(
                    record=SimpleNamespace(
                        payload={
                            "authority_scope": {"remote_source_id": source},
                            "connection_id": source,
                        }
                    )
                ),
            )
            for source in dict.fromkeys(item.payload["source"] for item in bindings)
        )

    def discover(self, **command):
        self.calls.append(command)
        self.fresh.add(command["source_id"])
        return SimpleNamespace(status="observed", dispatch_status="completed")

    def run_preflight(self, require_current=lambda: None):
        return self.readiness.refresh_routed_catalogs(
            self.catalog,
            profile=self.profile,
            attempt_id="exact-attempt",
            deadline_ns=self.deadline_ns,
            require_current=require_current,
        )

    def test_two_expired_targets_refresh_once_each_then_complete_set_is_fresh(self):
        self.run_preflight()
        self.assertEqual([value["source_id"] for value in self.calls], ["first", "second"])
        self.assertTrue(all(value["command_origin"] == "local.http" for value in self.calls))
        self.assertEqual(len({value["idempotency_key"] for value in self.calls}), 2)
        self.assertIn(("first", "second"), self.checked)
        self.run_preflight()
        self.assertEqual(len(self.calls), 2)

    def test_tools_sharing_a_catalog_are_checked_together_before_refresh(self):
        first, second = self.bindings
        self.profile.document.function_tool_bindings.bindings = (first, first, second)
        self.run_preflight()
        self.assertEqual(self.checked[0], ("first", "first"))
        self.assertEqual(self.checked[1], ("second",))
        self.assertEqual([value["source_id"] for value in self.calls], ["first", "second"])

    def test_latest_unknown_blocks_even_when_old_observations_are_fresh(self):
        self.fresh.update(("first", "second"))
        for state, dispatch in (
            ("outcome_unknown", "unknown"),
            ("observed", "unknown"),
        ):
            with self.subTest(state=state, dispatch=dispatch):
                self.latest.update(status=state, dispatch_status=dispatch)
                with self.assertRaises(self.readiness.RoutingCatalogPreflightFailed) as caught:
                    self.run_preflight()
                self.assertEqual(caught.exception.state, "outcome_unknown")
                self.assertEqual(caught.exception.reason_code, "routing_catalog_outcome_unknown")
        self.assertEqual(self.calls, [])

    def test_existing_refresh_settles_before_any_new_discovery(self):
        for state, dispatch in (("reserved", "not_started"), ("dispatch_started", "started")):
            with self.subTest(state=state):
                self.fresh.clear()
                self.latest.update(status=state, dispatch_status=dispatch)

                def settle(_):
                    self.latest.update(status="observed", dispatch_status="completed")
                    self.fresh.update(("first", "second"))

                with patch.object(self.readiness.time, "sleep", side_effect=settle) as sleep:
                    self.run_preflight()
                self.assertEqual(sleep.call_count, 1)
                self.assertEqual(self.calls, [])

    def test_pending_refresh_wait_is_bounded_and_never_replays(self):
        self.latest.update(status="dispatch_started", dispatch_status="started")
        clock = SimpleNamespace(now=time.monotonic_ns(), waits=[])
        self.deadline_ns = clock.now + 500_000_000

        def sleep(seconds):
            clock.waits.append(seconds)
            clock.now += int(seconds * 1_000_000_000)

        # Expire a positive wait budget without delaying the test.
        with (
            patch.object(
                self.readiness,
                "time",
                SimpleNamespace(
                    monotonic_ns=lambda: clock.now,
                    time_ns=time.time_ns,
                    sleep=sleep,
                ),
            ),
            self.assertRaises(self.readiness.RoutingCatalogPreflightFailed) as caught,
        ):
            self.run_preflight()
        self.assertEqual(sum(clock.waits), 0.5)
        self.assertEqual(caught.exception.reason_code, "routing_catalog_outcome_unknown")
        self.assertEqual(self.calls, [])

    def test_expired_pending_catalog_is_reported_without_waiting_or_rediscovery(self):
        self.latest.update(
            status="dispatch_started",
            dispatch_status="started",
            operation_deadline_epoch_ms=time.time_ns() // 1_000_000 - 1,
        )
        with (
            patch.object(self.readiness.time, "sleep") as sleep,
            self.assertRaises(self.readiness.RoutingCatalogPreflightFailed) as caught,
        ):
            self.run_preflight()
        self.assertEqual(caught.exception.reason_code, "routing_catalog_outcome_unknown")
        sleep.assert_not_called()
        self.assertEqual(self.calls, [])

    def test_pending_refresh_wait_rechecks_original_cancellation_and_deadline(self):
        for reason in ("cancelled", "preparation_expired"):
            with self.subTest(reason=reason):
                self.latest.update(status="dispatch_started", dispatch_status="started")
                state = SimpleNamespace(stopped=False)

                def stop(_, state=state):
                    state.stopped = True

                def current(state=state, reason=reason):
                    if state.stopped:
                        raise self.readiness.RoutingCatalogPreflightFailed(reason)

                with (
                    patch.object(self.readiness.time, "sleep", side_effect=stop),
                    self.assertRaises(self.readiness.RoutingCatalogPreflightFailed) as caught,
                ):
                    self.run_preflight(current)
                self.assertEqual(caught.exception.reason_code, "routing_catalog_" + reason)
                self.assertEqual(self.calls, [])

    def test_pending_refresh_that_becomes_unknown_stops_without_replay(self):
        self.latest.update(status="dispatch_started", dispatch_status="started")

        def uncertain(_):
            self.latest.update(status="outcome_unknown", dispatch_status="unknown")

        with (
            patch.object(self.readiness.time, "sleep", side_effect=uncertain) as sleep,
            self.assertRaises(self.readiness.RoutingCatalogPreflightFailed) as caught,
        ):
            self.run_preflight()
        self.assertEqual(caught.exception.reason_code, "routing_catalog_outcome_unknown")
        self.assertEqual(sleep.call_count, 1)
        self.assertEqual(self.calls, [])

    def test_changed_lineage_in_any_target_prevents_all_discovery(self):
        from branespace.app.services.governance.connections.catalog.discovery import (
            RemoteCatalogObservationChanged,
        )

        def changed(catalog, bindings):
            if self.bindings[1] in bindings:
                raise RemoteCatalogObservationChanged("private canary")
            return self.observe(catalog, bindings)

        with (
            patch.object(self.readiness, "selected_binding_observations", changed),
            self.assertRaises(self.readiness.RoutingCatalogPreflightFailed) as caught,
        ):
            self.run_preflight()
        self.assertEqual(caught.exception.reason_code, "routing_catalog_tools_changed")
        self.assertNotIn("private canary", str(caught.exception))
        self.assertEqual(self.calls, [])

    def test_revoked_exact_catalog_grant_never_discovers(self):
        self.review.grant_status = "revoked"
        with self.assertRaises(self.readiness.RoutingCatalogPreflightFailed) as caught:
            self.run_preflight()
        self.assertEqual(caught.exception.reason_code, "routing_catalog_authorization_required")
        self.assertEqual(self.calls, [])

    def test_unknown_result_wins_over_post_refresh_cancellation_and_is_not_retried(self):
        def uncertain(**command):
            self.calls.append(command)
            return SimpleNamespace(status="outcome_unknown", dispatch_status="unknown")

        def current():
            if self.calls:
                raise self.readiness.RoutingCatalogPreflightFailed("cancelled")

        self.catalog.discover_command = uncertain
        with self.assertRaises(self.readiness.RoutingCatalogPreflightFailed) as caught:
            self.run_preflight(current)
        self.assertEqual(caught.exception.reason_code, "routing_catalog_outcome_unknown")
        self.assertEqual(len(self.calls), 1)

    def test_known_conflict_and_generic_refresh_error_keep_distinct_certainty(self):
        from branespace.app.services.governance.connections.catalog.discovery import (
            RemoteCatalogDiscoveryConflict,
        )

        for error, expected in (
            (RemoteCatalogDiscoveryConflict("canary"), "failed"),
            (RuntimeError("canary"), "outcome_unknown"),
        ):
            with self.subTest(error=type(error).__name__):
                with (
                    patch.object(self.catalog, "discover_command", side_effect=error) as call,
                    self.assertRaises(self.readiness.RoutingCatalogPreflightFailed) as caught,
                ):
                    self.run_preflight()
                self.assertEqual(caught.exception.state, expected)
                self.assertNotIn("canary", str(caught.exception))
                self.assertEqual(call.call_count, 1)

    def test_cancel_or_deadline_after_settled_refresh_stops_before_next_target(self):
        for reason in ("cancelled", "preparation_expired"):
            with self.subTest(reason=reason):
                self.fresh.clear()
                self.calls.clear()

                def current(reason=reason):
                    if self.calls:
                        raise self.readiness.RoutingCatalogPreflightFailed(reason)

                with self.assertRaises(self.readiness.RoutingCatalogPreflightFailed) as caught:
                    self.run_preflight(current)
                self.assertEqual(caught.exception.reason_code, "routing_catalog_" + reason)
                self.assertEqual(len(self.calls), 1)


if __name__ == "__main__":
    unittest.main()
