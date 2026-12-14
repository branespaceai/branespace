"""An unattended occurrence reaches the normal HTTP MCP approval ceremony."""

import json
import os
import tempfile
import threading
import time
import unittest
from contextlib import ExitStack, contextmanager
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from http.server import ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit
from uuid import uuid4

from fastapi.testclient import TestClient

from branespace.app.runtime.storage.selection import initialize_selected_core, select_core_storage
from branespace.app.server.application.main import create_server_app
from branespace.app.server.features.agents.agent_sessions.composition import AppAgentSessionEndpoint
from branespace.app.server.features.agents.agent_sessions.routing import AppRoutingSessionEndpoint
from branespace.app.server.features.agents.scheduling.endpoint import AppSchedulerEndpoint
from branespace.app.services.agents.routing.invocation import RoutingInvocationResult
from branespace.app.services.agents.scheduling.service import ScheduledTasks
from branespace.kernel.domain.agents.presets.routing_presets import RoutingProfileCandidate
from branespace.kernel.domain.agents.scheduling.contract import timestamp
from branespace.kernel.domain.agents.sessions.session_turns import (
    AGENT_SESSION_CONVERSATION_HISTORY_EXECUTION_PROFILE,
)
from branespace.surfaces.http.application.asgi import create_asgi_app
from branespace.surfaces.http.features.agents.agent_sessions.function_tool_contracts import (
    FunctionToolWebEndpointConflict,
    FunctionToolWebEndpointUnavailable,
)
from tests.integration.agents.function_tool_preparation.submissions import test_submission as worker
from tests.integration.agents.function_tool_preparation.submissions.test_web_controls import (
    _HttpControls,
)
from tests.integration.agents.function_tools.profiles.test_http_presets import services
from tests.integration.agents.pending_inputs.test_scheduled_tasks import Calendar
from tests.integration.onboarding import test_first_run_runtime_expansion as foundation
from tests.integration.substrate.runtime import test_core_storage_bootstrap as startup
from tests.support.http.fakes import FakeAuthorityVerifier


class ScheduledApprovalTests(unittest.TestCase):
    def test_unattended_run_requires_signed_consent_and_has_one_durable_turn(self):
        self.exercise(routed=False)

    def test_scheduled_tool_preparation_can_outlive_the_http_receipt_window(self):
        from branespace.app.services.agents.sessions.runtime import function_tool_web as web

        submit = web.FunctionToolWebTurn.submit

        def no_http_wait(owner, **options):
            with patch.object(web, "_MAX_WAIT_MS", 0):
                return submit(owner, **options)

        with patch.object(web.FunctionToolWebTurn, "submit", no_http_wait):
            self.exercise(routed=False)

    def test_routed_occurrence_links_acceptance_atomically_and_preserves_mcp_consent(self):
        self.exercise(routed=True)

    def test_update_pause_preserves_scheduled_run_http_consent_and_one_effect(self):
        self.exercise(routed=False, http_pause=True)

    def exercise(self, *, routed, http_pause=False):
        f = worker.FunctionToolHostedWebEndpointTests()
        self.addCleanup(f.doCleanups)
        # The hosted endpoint fixture installs the compactor before reviewing grants.
        f.setUp()
        tools = f.endpoint
        profile = SimpleNamespace(
            profile_id="preset_" + "e" * 32,
            revision="rev_" + "f" * 32,
            status="active",
            document=SimpleNamespace(
                router_provider_id="fixture.router",
                fallback_alias=None,
                candidates=(
                    RoutingProfileCandidate(
                        "agent",
                        "agent.run.composition_preset.sequential_function_tools_trusted_host.v1",
                        f.f.roles.profile.record.preset_id,
                        f.f.roles.profile.record.revision,
                        "Selected agent",
                    ),
                ),
            ),
        )
        stack = ExitStack()
        self.addCleanup(stack.close)
        if routed:
            from tests.support.agents.inputs.routing import persist_synthetic_router

            profile = persist_synthetic_router(f.f.f.sessions, profile)
            stack.enter_context(
                patch.object(AppRoutingSessionEndpoint, "_profile", return_value=profile)
            )
            stack.enter_context(
                patch(
                    "branespace.app.server.features.agents.agent_sessions.routing.inspect_router_binding",
                    return_value=SimpleNamespace(classifier=None),
                )
            )
            stack.enter_context(
                patch(
                    "branespace.app.server.features.agents.agent_sessions.routing.routing_context",
                    return_value=((), None),
                )
            )
            stack.enter_context(
                patch(
                    "branespace.app.services.agents.routing_profiles.authority.require_routing_profile_authority",
                    return_value=(),
                )
            )
            stack.enter_context(
                patch(
                    "branespace.app.services.agents.routing.invocation.invoke_profile_route",
                    return_value=RoutingInvocationResult("selected", target_alias="agent"),
                )
            )
        scheduler = AppSchedulerEndpoint(
            home=f.h.home,
            roots=tools._configuration["plugin_source_roots"],
            mounted=tools._mounted,
            sessions=AppAgentSessionEndpoint(service=f.f.f.sessions, worker=None),
            tools=tools,
            routing=SimpleNamespace(
                _execution=f.f.f.sessions._execution,
                _roots=tools._configuration["plugin_source_roots"],
                _mounted=tools._mounted,
                _vault=None,
                _catalog=f.f.f.f.catalog,
            ),
        )
        self.addCleanup(scheduler.stop)
        now = [datetime(2026, 10, 4, 8, tzinfo=UTC)]
        scheduler.service = ScheduledTasks(
            f.h.home,
            Calendar(),
            execution=scheduler.sessions._service._execution,
            clock=lambda: now[0],
        )
        client = TestClient(
            create_asgi_app(
                services=replace(
                    services(
                        None,
                        verifier=FakeAuthorityVerifier(
                            authority_scope=f.surface["authority_scope"]
                        ),
                    ),
                    function_tool_web_endpoint=tools,
                    agent_session_endpoint=scheduler.sessions,
                    scheduler_endpoint=scheduler,
                )
            )
        )
        self.addCleanup(client.close)
        f.endpoint = _HttpControls(f, client)
        headers = f.endpoint.headers(dict(f.surface), mutation=True)
        publication_started, resume_publication = threading.Event(), threading.Event()
        self.addCleanup(resume_publication.set)
        acknowledge = scheduler.service.acknowledge

        def held_acknowledgement(occurrence_id, turn_id):
            publication_started.set()
            if not resume_publication.wait(10):
                raise RuntimeError("The test did not release scheduled presentation publication.")
            return acknowledge(occurrence_id, turn_id)

        stack.enter_context(
            patch.object(scheduler.service, "acknowledge", side_effect=held_acknowledgement)
        )
        scheduler.start()
        cached = []
        http_holds = []

        def submit(**changes):
            if cached:
                if changes:
                    raise FunctionToolWebEndpointConflict()
                return cached[0]
            command = dict(
                schedule_id=str(uuid4()),
                expected_revision=0,
                active=True,
                definition=dict(
                    title="Scheduled MCP test",
                    provider_id="fixture.calendar",
                    conversation_mode="new",
                    family="routing" if routed else "function_tools",
                    rule=dict(
                        frequency="hourly",
                        timezone="UTC",
                        hour=0,
                        minute=0,
                        weekday=0,
                        monthday=1,
                        once_at="",
                    ),
                    submission=dict(
                        **(
                            dict(
                                router_profile_id=profile.profile_id,
                                expected_revision=profile.revision,
                            )
                            if routed
                            else dict(
                                preset_id=f.f.roles.profile.record.preset_id,
                                expected_revision=f.f.roles.profile.record.revision,
                            )
                        ),
                        goal=[dict(type="text", text="Use the selected tool, then answer.")],
                        computer_allowance=1,
                        delegation_lifetime_seconds=600,
                    ),
                ),
            )
            self.assertEqual(client.post("/api/v1/scheduled-tasks", json=command).status_code, 401)
            invalid = command | {"definition": command["definition"] | {"rule": {}}}
            self.assertEqual(
                client.post("/api/v1/scheduled-tasks", json=invalid, headers=headers).status_code,
                422,
            )
            definition = command["definition"]
            with_grant = definition["submission"] | {"app_document_grant": str(uuid4())}
            invalid = command | {"definition": definition | {"submission": with_grant}}
            self.assertEqual(
                client.post("/api/v1/scheduled-tasks", json=invalid, headers=headers).status_code,
                422,
            )
            created = client.post("/api/v1/scheduled-tasks", json=command, headers=headers)
            self.assertEqual(created.status_code, 200, created.text)
            normalized = command["definition"] | {
                "submission": command["definition"]["submission"]
                | {"attachments": [], "attachment_egress_confirmed": False, "read_requests": []}
            }
            self.assertEqual(created.json()["tasks"][0]["definition"], normalized)
            self.assertEqual(
                client.post("/api/v1/scheduled-tasks", json=command, headers=headers).status_code,
                409,
            )
            now[0] += timedelta(hours=1)
            self.assertTrue(publication_started.wait(10))
            try:
                with scheduler._lock:
                    execution = next(iter(scheduler._executions.values()))
                with scheduler.service.transaction(readonly=True) as store:
                    before = store.occurrence(execution.occurrence.occurrence_id)
                path = f"/api/v1/scheduled-tasks/presentation/{before.session_id}/{before.turn_id}"
                self.assertIsNone(execution._submitted)
                self.assertEqual(client.get(path).status_code, 401)
                pending = client.get(path, headers=headers)
                self.assertEqual(pending.status_code, 200, pending.text)
                self.assertEqual(pending.headers["cache-control"], "no-store")
                self.assertEqual(
                    pending.json(),
                    dict(
                        state="pending",
                        occurrence_id=before.occurrence_id,
                        session_id=before.session_id,
                        turn_id=before.turn_id,
                    ),
                )
                self.assertEqual(
                    client.get(
                        path, headers=headers | {"Branespace-Presenter-Session-Id": str(uuid4())}
                    ).status_code,
                    503,
                )
                for session_id, turn_id in (
                    (str(uuid4()), before.turn_id),
                    (before.session_id, str(uuid4())),
                ):
                    self.assertEqual(
                        client.get(
                            f"/api/v1/scheduled-tasks/presentation/{session_id}/{turn_id}",
                            headers=headers,
                        ).status_code,
                        409,
                    )
                with patch.object(execution, "_closed", True):
                    self.assertEqual(client.get(path, headers=headers).status_code, 409)
                with scheduler.service.transaction(readonly=True) as store:
                    self.assertEqual(store.occurrence(before.occurrence_id), before)
                self.assertIsNone(execution._submitted)
            finally:
                resume_publication.set()
            deadline = time.monotonic() + 10
            while time.monotonic() < deadline:
                with scheduler._lock:
                    executions = tuple(scheduler._executions.values())
                if executions and executions[0]._submitted is not None:
                    execution = executions[0]
                    break
                time.sleep(0.02)
            else:
                self.fail("The scheduled occurrence was not admitted by the host clock.")
            if routed:
                with scheduler.service.transaction() as store:
                    self.assertEqual(
                        store.occurrence(execution.occurrence.occurrence_id).state, "running"
                    )
            cached.append(execution._submitted)
            turn = cached[0].turn
            path = f"/api/v1/scheduled-tasks/presentation/{turn.session_id}/{turn.turn_id}"
            self.assertEqual(client.get(path).status_code, 401)
            self.assertEqual(
                client.get(
                    path, headers=headers | {"Branespace-Presenter-Session-Id": str(uuid4())}
                ).status_code,
                503,
            )
            response = client.get(path, headers=headers)
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.headers["cache-control"], "no-store")
            self.assertEqual(
                response.json()["presenter"]["presenter_session_id"],
                execution._session.presenter_session_id,
            )
            # The occurrence identity can prove only this private run. It is not
            # admitted as an HTTP/browser session or a general submission grant.
            self.assertEqual(
                client.get(
                    path,
                    headers=headers
                    | {"Branespace-Presenter-Session-Id": execution._session.presenter_session_id},
                ).status_code,
                503,
            )
            f.f.session = execution._session
            f.f.registry = execution.presentation_registry
            f.f.f.session_id = turn.session_id
            if http_pause:
                gate = client.app.state.http_update_admission
                http_holds.append(gate.pause_for_update())
                denied = client.post("/api/v1/scheduled-tasks", json=command, headers=headers)
                self.assertEqual(denied.status_code, 503, denied.text)
                self.assertEqual(denied.json()["code"], "runtime_update_pending")
            return cached[0]

        f.submit = submit
        f.exercise_hosted_tool_worker(retire=False, terminal_from_history=True)
        if http_pause:
            gate = client.app.state.http_update_admission
            self.assertEqual(len(http_holds), 1)
            self.assertTrue(gate.seal_for_update(http_holds[0]))
            gate.resume_after_update(http_holds[0])
        # The running clock retires presentation custody after completion.
        # Read the durable result independently, and require old controls to fail.
        deadline = time.monotonic() + 5
        while scheduler.owners() and time.monotonic() < deadline:
            time.sleep(0.02)
        self.assertEqual(scheduler.owners(), ())
        turn = cached[0].turn
        with self.assertRaises(FunctionToolWebEndpointUnavailable):
            f.initial(turn, 0)
        self.assertEqual(
            f.f.f.sessions.get_turn(session_id=turn.session_id, turn_id=turn.turn_id).state,
            "completed",
        )
        scheduler.service.reconcile()
        self.assertEqual(scheduler.service.snapshot()[0]["occurrences"][0]["state"], "completed")
        task = client.get("/api/v1/scheduled-tasks", headers=headers).json()["tasks"][0]
        control = f"/api/v1/scheduled-tasks/{task['schedule_id']}/control"
        pause = {"expected_revision": task["revision"], "action": "pause"}
        paused = client.post(control, headers=headers, json=pause)
        self.assertEqual(paused.status_code, 200, paused.text)
        self.assertEqual(paused.json()["tasks"][0]["state"], "paused")
        self.assertEqual(client.post(control, headers=headers, json=pause).status_code, 409)
        deleted = client.post(
            control,
            headers=headers,
            json={
                "expected_revision": paused.json()["tasks"][0]["revision"],
                "action": "delete",
            },
        )
        self.assertEqual(deleted.status_code, 200, deleted.text)
        self.assertEqual(deleted.json()["tasks"], [])


class _ScheduledModelHandler(foundation._OllamaHandler):
    """Synthetic model transport; normal registered providers still own execution."""

    def do_POST(self):
        if self.path == "/api/show":
            return super().do_POST()
        body = json.loads(self.rfile.read(int(self.headers.get("Content-Length", "0"))))
        if self.path == "/api/embed":
            self._send_json(
                {
                    "model": foundation.MODEL_ID,
                    "embeddings": [[1.0] + [0.0] * 767 for _ in body["input"]],
                }
            )
        elif self.path in ("/api/generate", "/api/chat"):
            self.server.inference_calls += 1
            self.server.inference_entered.set()
            if not self.server.inference_release.wait(20):
                self.send_error(503)
                return
            response = "Scheduled answer."
            if body.get("system"):
                self.server.classifier_calls += 1
                response = json.dumps(
                    {"schema_version": 1, "outcome": "selected", "target_alias": "answer"}
                )
            self._send_json(
                {
                    "model": foundation.MODEL_ID,
                    "response": response,
                    "done": True,
                    "done_reason": "stop",
                    "prompt_eval_count": 3,
                    "eval_count": 2,
                }
            )
        else:
            self.send_error(404)


@contextmanager
def _scheduled_model():
    server = ThreadingHTTPServer(("127.0.0.1", 0), _ScheduledModelHandler)
    server.inference_calls = 0
    server.classifier_calls = 0
    server.inference_entered = threading.Event()
    server.inference_release = threading.Event()
    server.inference_release.set()
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield server, f"http://127.0.0.1:{server.server_port}"
    finally:
        server.inference_release.set()
        server.shutdown()
        server.server_close()
        thread.join(5)


class _NormalScheduledWorkflow:
    """Normal startup, onboarding, real calendar and worker; only time/model are synthetic."""

    def request(self, client, method, path, *, status=200, **kwargs):
        response = client.request(method, path, **kwargs)
        # Authentication replies contain ephemeral secrets; never print their bodies.
        self.assertEqual(response.status_code, status, f"{method} {path}")
        return response.json()

    @contextmanager
    def client(self, roots, now):
        origin = "http://127.0.0.1:5173"
        app = create_server_app(
            app_home=self.home,
            plugin_source_roots=roots,
            local_shell_authority_handoff_shell_url=origin + "/",
            reconcile_standard_agentic_foundation_on_start=True,
        )
        scheduler = app.state.services.scheduler_endpoint
        self.assertIsNotNone(scheduler)
        scheduler.service.clock = lambda: now[0]
        fragment = parse_qs(urlsplit(app.state.shell_authority_handoff_launch_url).fragment)
        with TestClient(app) as client:
            authority = self.request(
                client,
                "POST",
                "/api/v1/shell/authority-handoff",
                json={"handoff_code": fragment["branespace_handoff"][0]},
            )
            client.headers.update(
                {"Authorization": "Bearer " + authority["authority_token"], "Origin": origin}
            )
            presenter = self.request(
                client,
                "POST",
                "/api/v1/shell/presenter-sessions",
                status=201,
                json={
                    "schema_id": "agent.run.web_shell_presenter_bootstrap.v1",
                    "schema_version": 1,
                    "handoff_code": fragment["branespace_presenter_handoff"][0],
                },
            )
            client.headers["Branespace-Presenter-Session-Id"] = presenter["presenter_session_id"]
            yield client, scheduler

    def test_due_turn_completes_once_and_survives_normal_restart(self):
        self.exercise_normal_workflow(revoked=False)

    def test_revocation_pauses_due_work_and_restart_or_regrant_does_not_retry(self):
        self.exercise_normal_workflow(revoked=True)

    def test_routed_due_turn_completes_once_and_survives_normal_restart(self):
        self.exercise_normal_workflow(revoked=False, routed=True)

    def exercise_normal_workflow(self, *, revoked, routed=False, update_pause=False):
        roots = foundation.stage_first_run_bundle_catalogs(self.home / "catalogs")
        if routed:
            router_root = self.home / "catalogs/router"
            foundation.stage_manifest_plugin(
                foundation.EXTERNAL_PLUGIN_SOURCE_ROOT / "profile.router",
                router_root / "profile.router",
            )
            roots = (*roots, router_root)
        now = [datetime(2026, 10, 11, 9, tzinfo=UTC)]
        with select_core_storage(self.home) as storage:
            identity = storage.binding.identity
        expected_state = "failed" if revoked else "completed"
        expected_calls = 0 if revoked else 2 if routed else 1
        with _scheduled_model() as (model, model_url):
            if routed:
                model.context_window_tokens = 16_384  # Include the routing classifier prompt.
                with self.client(roots, now) as (client, _):
                    self.onboard(client, model_url)
                    self.install_router(client)
                # This in-process server reports the ordinary development restart
                # required to mount the newly activated plugin.
            with self.client(roots, now) as (client, scheduler):
                if not routed:
                    self.onboard(client, model_url)
                catalog = self.request(
                    client, "GET", "/api/v1/agent-run-composition-presets?limit=100"
                )
                preset = next(p for p in catalog["presets"] if p["availability"] == "available")
                authority = {
                    "agent_provider_id": preset["agent_provider_id"],
                    "expected_agent_provider_plugin_id": preset["agent_provider_plugin_id"],
                    "model_provider_id": preset["model_provider_id"],
                    "expected_model_provider_plugin_id": preset["model_provider_plugin_id"],
                    "model_id": preset["model_id"],
                    "execution_profile": AGENT_SESSION_CONVERSATION_HISTORY_EXECUTION_PROFILE,
                    "preset_id": preset["preset_id"],
                    "expected_preset_revision": preset["revision"],
                }
                review = self.request(
                    client, "GET", "/api/v1/agent-runs/model-authority", params=authority
                )
                compaction = next(
                    g for g in review["required_grants"] if g["kind"] == "context_compaction"
                )
                authority["expected_compaction_scope_digest"] = compaction["authority_scope_digest"]
                grant = self.request(
                    client, "PUT", "/api/v1/agent-runs/model-authority", json=authority
                )
                self.assertTrue(grant["conjunction_active"])
                current = self.request(client, "GET", "/api/v1/scheduled-tasks")
                self.assertTrue(current["providers"])
                command = {
                    "schedule_id": str(uuid4()),
                    "expected_revision": 0,
                    "active": True,
                    "definition": {
                        "title": "Scheduled normal startup test",
                        "provider_id": current["providers"][0]["provider_id"],
                        "rule": {
                            "frequency": "hourly" if revoked else "once",
                            "timezone": "UTC",
                            "hour": 0,
                            "minute": 0,
                            "weekday": 0,
                            "monthday": 1,
                            "once_at": "" if revoked else timestamp(now[0] + timedelta(hours=1)),
                        },
                        "conversation_mode": "new",
                        "family": "ordinary",
                        "submission": {
                            "preset_id": preset["preset_id"],
                            "preset_revision": preset["revision"],
                            "goal": [{"type": "text", "text": "Answer at the scheduled time."}],
                        },
                    },
                }
                if routed:
                    command["definition"]["family"] = "routing"
                    command["definition"]["submission"] = self.routing_submission(client, preset)
                saved = self.request(client, "POST", "/api/v1/scheduled-tasks", json=command)
                self.assertEqual(saved["tasks"][0]["state"], "active")
                self.request(client, "POST", "/api/v1/scheduled-tasks", json=command, status=409)
                self.assertEqual(model.inference_calls, 0)
                if revoked:
                    revoked_grant = self.request(
                        client,
                        "DELETE",
                        "/api/v1/agent-runs/model-authority",
                        json=authority | {"grant_kind": "conversation_history"},
                    )
                    self.assertFalse(revoked_grant["conjunction_active"])
                if update_pause:
                    hold = scheduler.pause_for_update()
                    self.wait_for_update_pause(scheduler, hold)
                now[0] += timedelta(hours=1)
                if update_pause:
                    scheduler.tick()
                    time.sleep(1.1)  # Include the real host clock while the task is due.
                    held = self.request(client, "GET", "/api/v1/scheduled-tasks")
                    self.assertEqual(held["tasks"][0]["occurrences"], [])
                    self.assertEqual(model.inference_calls, 0)
                    model.inference_release.clear()
                    try:
                        scheduler.resume_after_update(hold)
                        self.assertTrue(model.inference_entered.wait(15))
                        hold = scheduler.pause_for_update()
                        self.assertFalse(scheduler.update_pause_settled(hold))
                        admission = client.app.state.services.agent_run_command._lifecycle_admission
                        self.assertIsNone(admission.try_pause_for_update())
                    finally:
                        model.inference_release.set()
                deadline = time.monotonic() + 75
                while time.monotonic() < deadline:
                    snapshot = self.request(client, "GET", "/api/v1/scheduled-tasks")
                    task = snapshot["tasks"][0]
                    occurrence = next(iter(task["occurrences"]), None)
                    if occurrence and occurrence["state"] in {
                        "completed",
                        "failed",
                        "cancelled",
                        "outcome_unknown",
                    }:
                        break
                    time.sleep(0.2)
                else:
                    self.fail("Host clock did not settle the scheduled occurrence in 75 seconds.")
                self.assertEqual(occurrence["state"], expected_state)
                session_id, turn_id = occurrence["session_id"], occurrence["turn_id"]
                self.assert_turn(client, session_id, turn_id, revoked=revoked)
                if update_pause:
                    self.wait_for_update_pause(scheduler, hold)
                    agent_hold = admission.try_pause_for_update()
                    self.assertIsNotNone(agent_hold)
                    admission.resume_after_update(agent_hold)
                    scheduler.resume_after_update(hold)
                scheduler.tick()
                self.assertEqual(model.inference_calls, expected_calls)
                self.assertEqual(model.classifier_calls, 1 if routed else 0)
                if revoked:
                    self.assertEqual(task["state"], "paused")

            with self.client(roots, now) as (client, scheduler):
                with select_core_storage(self.home) as storage:
                    self.assertEqual(storage.binding.identity, identity)
                snapshot = self.request(client, "GET", "/api/v1/scheduled-tasks")
                self.assertEqual(snapshot["tasks"][0]["occurrences"], [occurrence])
                if revoked:
                    grant = self.request(
                        client, "PUT", "/api/v1/agent-runs/model-authority", json=authority
                    )
                    self.assertTrue(grant["conjunction_active"])
                    now[0] += timedelta(hours=3)
                scheduler.tick()
                snapshot = self.request(client, "GET", "/api/v1/scheduled-tasks")
                self.assertEqual(snapshot["tasks"][0]["occurrences"], [occurrence])
                if revoked:
                    self.assertEqual(snapshot["tasks"][0]["state"], "paused")
                self.assert_turn(client, session_id, turn_id, revoked=revoked)
                self.assertEqual(model.inference_calls, expected_calls)
                self.assertEqual(model.classifier_calls, 1 if routed else 0)

    def wait_for_update_pause(self, scheduler, hold):
        deadline = time.monotonic() + 5
        while not scheduler.update_pause_settled(hold) and time.monotonic() < deadline:
            time.sleep(0.02)
        self.assertTrue(scheduler.update_pause_settled(hold))

    def onboard(self, client, model_url):
        selection = {
            "provider_key": "ollama",
            "model_id": foundation.MODEL_ID,
            "settings": {"base_url": model_url},
            "secret_values": {},
        }
        configured = self.request(
            client,
            "POST",
            "/api/v1/onboarding/apply",
            json={"inference": selection, "embedding": selection},
        )
        self.assertEqual(configured["state"], "configured")

    def install_router(self, client):
        plugin_id = "ai.branespace.profile.router"
        for operation in ("install", "enable", "activate"):
            entries = self.request(client, "GET", "/api/v1/plugins")["entries"]
            plugin = next(p for p in entries if p["plugin_id"] == plugin_id)
            identity = {
                f"expected_{key}": plugin[key]
                for key in (
                    "source_version",
                    "source_manifest_digest",
                    "lifecycle_version",
                    "lifecycle_state",
                )
            }
            result = self.request(
                client, "POST", f"/api/v1/plugins/{plugin_id}/{operation}", json=identity
            )
        self.assertEqual(result["runtime_reconciliation"], "manual_development_restart")
        self.request(
            client,
            "PUT",
            "/api/v1/plugin-settings/" + plugin_id,
            json={
                "expected_revision": None,
                "settings": {
                    "classifier_model": {
                        "provider_id": foundation.OLLAMA_INFERENCE_PROVIDER_ID,
                        "model_id": foundation.MODEL_ID,
                    }
                },
            },
        )

    def routing_submission(self, client, preset):
        choices = self.request(client, "GET", "/api/v1/routing-profiles/choices")
        self.assertEqual(len(choices["routers"]), 1)
        self.assertIsNotNone(choices["routers"][0]["classifier"])
        compactor = next(
            provider
            for provider in choices["compaction_providers"]
            if provider["provider_id"] == foundation.COMPACTION_PROVIDER_ID
        )
        profile = self.request(
            client,
            "POST",
            "/api/v1/routing-profiles",
            status=201,
            json={
                "display_name": "Scheduled routing proof",
                "router_provider_id": choices["routers"][0]["router_provider_id"],
                "compaction_provider_id": compactor["provider_id"],
                "compaction_provider_plugin_id": compactor["provider_plugin_id"],
                "candidates": [
                    {
                        "alias": "answer",
                        "family": preset["family"],
                        "preset_id": preset["preset_id"],
                        "preset_revision": preset["revision"],
                        "description": "Answer the scheduled question.",
                    }
                ],
                "fallback_alias": None,
                "idempotency_key": str(uuid4()),
            },
        )["profile"]
        path = "/api/v1/routing-profiles/" + profile["profile_id"]
        review = self.request(
            client, "GET", path + "/review?expected_revision=" + profile["revision"]
        )
        authorized = self.request(
            client,
            "POST",
            path + "/authorize",
            json={
                "expected_revision": profile["revision"],
                "review_id": review["review_id"],
                "idempotency_key": str(uuid4()),
            },
        )
        self.assertTrue(authorized["authorized"])
        return {
            "router_profile_id": profile["profile_id"],
            "expected_revision": profile["revision"],
            "goal": [{"type": "text", "text": "Answer this scheduled question."}],
            "computer_allowance": 1,
            "delegation_lifetime_seconds": 60,
        }

    def assert_turn(self, client, session_id, turn_id, *, revoked):
        view = self.request(client, "GET", "/api/v1/agent-sessions/" + session_id)
        self.assertEqual(len(view["turns"]), 1)
        turn = view["turns"][0]
        self.assertEqual(turn["turn_id"], turn_id)
        if revoked:
            self.assertEqual(turn["state"], "failed")
            self.assertEqual(turn["reason_code"], "agent_run_authority_denied")
        else:
            self.assertEqual(turn["state"], "completed")
            self.assertEqual(turn["output_text_blocks"], ["Scheduled answer."])


class NormalSQLiteSchedulingTests(_NormalScheduledWorkflow, unittest.TestCase):
    def test_postponed_update_during_routing_finishes_exactly_once(self):
        self.exercise_normal_workflow(revoked=False, routed=True, update_pause=True)

    def test_postponed_update_allows_running_turn_to_finish_and_never_replays_it(self):
        self.exercise_normal_workflow(revoked=False, update_pause=True)

    def setUp(self):
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve() / "home"
        initialize_selected_core(self.home)


@unittest.skipUnless(
    os.environ.get("BRANESPACE_TEST_POSTGRES_TLS_ROOT"),
    "requires disposable TLS PostgreSQL fixture",
)
class NormalPostgreSQLSchedulingTests(_NormalScheduledWorkflow, unittest.TestCase):
    def setUp(self):
        fixture = startup.PersonalPostgreSQLStartupTests()
        self.addCleanup(fixture.doCleanups)
        fixture.setUp()
        fixture.cli("init")
        fixture.env.pop("BRANESPACE_BOOT_OPERATOR")
        self.enterContext(patch.dict(os.environ, fixture.env))
        self.home = fixture.home.resolve()
