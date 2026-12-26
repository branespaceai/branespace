"""Lost acceptance acknowledgements recover through one retained Web owner."""

from __future__ import annotations

import unittest
from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import replace
from threading import Event
from unittest.mock import patch
from uuid import uuid4

from fastapi.testclient import TestClient

from branespace.app.server.features.agents.agent_sessions.function_tools import (
    AppFunctionToolWebEndpoint,
    submit_claimed_tool_turn,
)
from branespace.app.services.agents.runs.sequential.preparation.initial.persistence import (
    read_durable_sequential_run_challenge,
)
from branespace.app.services.agents.sessions.runtime import function_tool_web
from branespace.app.services.agents.sessions.runtime.function_tool_web import (
    FunctionToolWebTurnUnavailable,
)
from branespace.app.services.governance.local_access.web_shell_presenter import (
    WebShellPresenterBootstrap,
)
from branespace.kernel.domain.agents.sequential.admission.sequential_run_challenges import (
    SequentialRunApprovalDecisionValue,
)
from branespace.surfaces.http.application.asgi import create_asgi_app
from branespace.surfaces.http.features.agents.agent_sessions.schemas import (
    AgentSessionTurnSubmissionResponse,
)
from tests.integration.agents.function_tool_preparation.submissions import (
    test_submission as fixture,
)
from tests.integration.agents.function_tool_preparation.submissions import (
    test_web_controls as http_fixture,
)
from tests.integration.agents.function_tools.profiles.test_http_presets import (
    AUTHORIZATION,
    services,
)
from tests.integration.agents.runs.sequential.admission import (
    test_http_preparation as proof_fixture,
)
from tests.support.http.fakes import FakeAuthorityVerifier
from tests.support.substrate.home import sqlite_storage_provider


class FunctionToolSubmissionReceiptTests(unittest.TestCase):
    def setUp(self):
        self.f = fixture.FunctionToolHostedWebEndpointTests()
        self.f.addCleanup = self.addCleanup
        self.f.setUp()
        self.endpoint, self.h = self.f.endpoint, self.f.h
        self.session_id, self.key = self.f.f.f.session_id, self.f.f.f.key
        self.verifier = FakeAuthorityVerifier(authority_scope=self.f.surface["authority_scope"])
        self.client = TestClient(
            create_asgi_app(
                services=replace(
                    services(None, verifier=self.verifier), function_tool_web_endpoint=self.endpoint
                )
            )
        )
        self.addCleanup(self.client.close)
        self.path = f"/api/v1/agent-sessions/{self.session_id}/function-tool-turns"
        self.headers = dict(
            AUTHORIZATION,
            **{
                "Origin": self.f.surface["shell_origin"],
                "Branespace-Presenter-Session-Id": self.f.surface["presenter_session_id"],
                "Idempotency-Key": self.key,
            },
        )
        self.body = {
            "preset_id": self.f.f.roles.profile.record.preset_id,
            "expected_revision": self.f.f.roles.profile.record.revision,
            "goal": [{"type": "text", "text": "Synthetic receipt recovery request."}],
            "computer_allowance": 1,
            "delegation_lifetime_seconds": 600,
            # This recovery test deliberately retains the explicit initial
            # ceremony; an empty constructed stack is still an opt-in variant.
            "response_construction": {
                "schema_id": "agent.run.sequential.response_construction_selection.v1",
                "schema_version": 1,
                "operator_provider_ids": [],
            },
        }

    def read(self, *, path=None, headers=None):
        return self.client.get(
            path or f"{self.path}/submission", headers=self.headers if headers is None else headers
        )

    def test_only_the_host_submission_receives_the_background_shutdown_signal(self):
        class Replacement:
            def submit(self, *, session_id):
                return session_id

        replacement = Replacement()
        self.assertEqual(
            submit_claimed_tool_turn(replacement, Future(), session_id=self.session_id),
            self.session_id,
        )
        with patch.object(self.endpoint, "submit", replacement.submit):
            self.assertEqual(
                submit_claimed_tool_turn(self.endpoint, Future(), session_id=self.session_id),
                self.session_id,
            )

    def test_background_receipt_wait_ends_on_either_shutdown_without_accepting_a_turn(self):
        from branespace.surfaces.http.features.agents.agent_sessions.function_tool_contracts import (
            FunctionToolWebEndpointOutcomeUnknown,
        )

        for stop_owner in (False, True):
            key = str(uuid4())
            entered, release = Event(), Event()
            shutdown = Future()

            def paused(*, entered=entered, release=release, **_):
                entered.set()
                self.assertTrue(release.wait(10))
                raise FunctionToolWebTurnUnavailable()

            with (
                self.subTest(stop_owner=stop_owner),
                patch.object(function_tool_web, "prepare_function_tool_web_roles", paused),
                ThreadPoolExecutor(max_workers=1) as pool,
            ):
                dispatch = pool.submit(
                    self.f.submit, idempotency_key=key, _caller_shutdown=shutdown
                )
                try:
                    self.assertTrue(entered.wait(10))
                    owner = self.endpoint._owners[key][1]
                    if stop_owner:
                        owner.begin_shutdown()
                    else:
                        shutdown.set_result(None)
                    with self.assertRaises(FunctionToolWebEndpointOutcomeUnknown):
                        dispatch.result(timeout=5)
                    self.assertFalse(owner._submitted.done())
                finally:
                    release.set()
                    if not shutdown.done():
                        shutdown.set_result(None)
        self.assertEqual(self.f.f.f.sessions.get_session(session_id=self.session_id).turns, ())

    def test_startup_failure_resolves_the_background_receipt(self):
        owner, shutdown = self.f.f.hosted, Future()
        with (
            patch.object(
                function_tool_web, "runtime_storage_provider", side_effect=OSError("fixture")
            ),
            ThreadPoolExecutor(max_workers=1) as pool,
        ):
            dispatch = pool.submit(owner.submit, _caller_shutdown=shutdown, **self.f.surface)
            try:
                with self.assertRaises(FunctionToolWebTurnUnavailable):
                    dispatch.result(timeout=5)
                self.assertTrue(owner._finished.wait(5))
            finally:
                shutdown.set_result(None)
        self.assertEqual(self.f.f.f.sessions.get_session(session_id=self.session_id).turns, ())

    def wait_initial(self, turn_id):
        value = {"revision": 0, "state": "preparing"}
        for _ in range(10):
            response = self.client.get(
                f"{self.path}/{turn_id}/initial-consent",
                headers=self.headers,
                params={"after_revision": value["revision"], "wait_ms": 1000},
            )
            self.assertEqual(response.status_code, 200, response.text)
            value = response.json()
            if value["state"] != "preparing":
                return value
        self.fail("The disposable initial review did not finish preparing within ten seconds.")

    def test_lost_post_receipt_recovers_once_without_bypassing_signed_initial_consent(self):
        entered, release = Event(), Event()
        submit = function_tool_web.submit_function_tool_web_turn

        def blocked_submission(**command):
            entered.set()
            if not release.wait(timeout=10):
                raise AssertionError("The test did not release the acceptance gate.")
            return submit(**command)

        with patch.object(
            function_tool_web, "submit_function_tool_web_turn", side_effect=blocked_submission
        ) as accepting:
            try:
                with patch.object(function_tool_web, "_MAX_WAIT_MS", 5):
                    lost = self.client.post(self.path, headers=self.headers, json=self.body)
                self.assertEqual(lost.status_code, 503, lost.text)
                self.assertIn("outcome is unknown", lost.json()["detail"])
                self.assertTrue(entered.wait(timeout=10))
                owner = self.endpoint._owners[self.key][1]
                thread = owner._thread
                before = self.h.events.list_events()
                for _ in range(2):
                    pending = self.read()
                    self.assertEqual(pending.status_code, 200, pending.text)
                    self.assertEqual(pending.json(), {"state": "pending", "submission": None})
                    self.assertEqual(pending.headers.get("cache-control"), "no-store")
                self.assertIs(owner._thread, thread)
                self.assertEqual(self.h.events.list_events(), before)
                self.assertEqual(
                    self.f.f.f.sessions.get_session(session_id=self.session_id).turns, ()
                )
                self.assertEqual(accepting.call_count, 1)
                release.set()
                owner._submitted.result(timeout=10)
                recovered = self.read()
                self.assertEqual(recovered.status_code, 200, recovered.text)
                payload = recovered.json()
                self.assertEqual(payload["state"], "accepted")
                expected = AgentSessionTurnSubmissionResponse.from_projection(
                    self.endpoint.read_submission(
                        **self.f.surface, session_id=self.session_id, idempotency_key=self.key
                    )
                ).model_dump(mode="json")
                self.assertEqual(payload["submission"], expected)
                self.assertFalse(expected["duplicate"])
                self.assertEqual(self.read().json(), payload)
                self.assertEqual(accepting.call_count, 1)
                turn_id = expected["turn"]["turn_id"]
                initial = self.wait_initial(turn_id)
                self.assertEqual(initial["state"], "prepared")
                self.assertEqual(self.h.store.list_jobs(), self.f.f.before_jobs)
                self.assertEqual(self.h.requests(), [])
                self.assertFalse(self.h.computer_calls.exists())

                packet = initial["prepare_result"]["challenge_packet"]
                challenge = read_durable_sequential_run_challenge(
                    app_home=self.h.home, challenge_id=packet["challenge_id"]
                )
                approve = proof_fixture._proof(
                    challenge=challenge,
                    session=self.f.f.session,
                    decision=SequentialRunApprovalDecisionValue.APPROVE,
                )
                invalid = replace(approve, mac="hmac-sha256:" + "0" * 64)
                decision_path = f"{self.path}/{turn_id}/initial-consent/{packet['challenge_id']}"
                rejected = self.client.post(
                    f"{decision_path}/approve",
                    headers=self.headers | {"Idempotency-Key": str(uuid4())},
                    json={"challenge_packet": packet, "presenter_proof": invalid.to_payload()},
                )
                self.assertEqual(rejected.status_code, 200, rejected.text)
                self.assertEqual(rejected.json()["state"], "rejected")
                self.assertEqual(self.h.store.list_jobs(), self.f.f.before_jobs)
                self.assertIsNone(
                    read_durable_sequential_run_challenge(
                        app_home=self.h.home, challenge_id=packet["challenge_id"]
                    ).payload["consumed_at"]
                )
                deny = proof_fixture._proof(
                    challenge=challenge,
                    session=self.f.f.session,
                    decision=SequentialRunApprovalDecisionValue.DENY,
                )
                denied = self.client.post(
                    f"{decision_path}/deny",
                    headers=self.headers | {"Idempotency-Key": str(uuid4())},
                    json={"challenge_packet": packet, "presenter_proof": deny.to_payload()},
                )
                self.assertEqual(denied.status_code, 200, denied.text)
                self.assertEqual(denied.json()["state"], "denied")
                self.assertTrue(owner._finished.wait(timeout=10))
                current = self.f.f.f.sessions.get_turn(session_id=self.session_id, turn_id=turn_id)
                self.assertEqual(current.state, "failed")
                self.assertIsNone(current.run_id)
                # Recovery returns the original receipt, not a rewritten terminal response.
                self.assertEqual(self.read().json(), payload)
                self.assertEqual(accepting.call_count, 1)
                self.assertEqual(self.h.requests(), [])
            finally:
                release.set()
                self.endpoint.close()

    def test_receipt_is_exact_to_owner_session_presenter_and_authority(self):
        submitted = self.client.post(self.path, headers=self.headers, json=self.body)
        self.assertEqual(submitted.status_code, 202, submitted.text)
        self.assertEqual(self.read().json(), {"state": "accepted", "submission": submitted.json()})
        registry = self.f.f.registry
        other = registry.redeem(
            bootstrap=WebShellPresenterBootstrap(handoff_code=registry.issue_handoff()),
            shell_origin=self.f.surface["shell_origin"],
            actor_id="local.node.operator",
            authority_scope=self.f.surface["authority_scope"],
            host_generation_id=self.f.f.roles.profile.mounted_runtime.computer_resources.host_generation_id,
        )
        with patch.object(self.endpoint, "submit", side_effect=AssertionError("GET replayed POST")):
            self.assertEqual(
                self.read(
                    path=f"/api/v1/agent-sessions/{uuid4()}/function-tool-turns/submission"
                ).status_code,
                503,
            )
            self.assertEqual(
                self.read(
                    headers=self.headers
                    | {"Branespace-Presenter-Session-Id": other.presenter_session_id}
                ).status_code,
                503,
            )
            self.verifier._authority_scope = "app_home:/unrelated-fixture-home"
            self.assertEqual(self.read().status_code, 503)
            self.verifier._authority_scope = self.f.surface["authority_scope"]
            self.assertEqual(self.read().json()["submission"], submitted.json())
        self.f.f.registry.close()
        self.assertEqual(self.read().status_code, 503)

    def test_absent_unstarted_restarted_and_closed_owners_are_unavailable_without_starting(self):
        with patch.object(
            function_tool_web.FunctionToolWebTurn,
            "submit",
            side_effect=AssertionError("GET started POST"),
        ):
            self.assertEqual(self.read().status_code, 503)
            self.assertEqual(len(self.endpoint._owners), 0)
            with self.assertRaises(FunctionToolWebTurnUnavailable):
                self.f.f.hosted.read_submission(session_id=self.session_id, **self.f.surface)
            self.assertIsNone(self.f.f.hosted._thread)
        submitted = self.client.post(self.path, headers=self.headers, json=self.body)
        self.assertEqual(submitted.status_code, 202, submitted.text)
        restarted = AppFunctionToolWebEndpoint(
            storage_provider=sqlite_storage_provider(self.h.home),
            app_home=self.h.home,
            plugin_source_roots=self.f.f.roles.profile.source_roots,
            mounted_runtime=self.f.f.roles.profile.mounted_runtime,
            remote_catalog=self.f.f.f.f.catalog,
            presenter_registry=self.f.f.registry,
            shell_origin=self.f.surface["shell_origin"],
            computer_process_gates=self.f.f.computer_gates,
        )
        self.addCleanup(restarted.close)
        from branespace.surfaces.http.features.agents.agent_sessions.function_tool_contracts import (
            FunctionToolWebEndpointUnavailable,
        )

        with self.assertRaises(FunctionToolWebEndpointUnavailable):
            restarted.read_submission(
                session_id=self.session_id, idempotency_key=self.key, **self.f.surface
            )
        owner = self.endpoint._owners[self.key][1]
        owner.close()
        self.assertEqual(self.read().status_code, 503)
        self.endpoint.close()
        self.assertEqual(self.read().status_code, 503)


class FunctionToolSubmissionReceiptBoundaryTests(unittest.TestCase):
    def setUp(self):
        self.f = http_fixture.FunctionToolWebHttpBoundaryTests()
        self.f.addCleanup = self.addCleanup
        self.f.setUp()
        self.path = f"{self.f.turn_path}/submission"

    def test_get_rejects_body_query_missing_or_duplicate_key_before_owner_read(self):
        cases = (
            {"content": b"{}"},
            {"params": {"idempotency_key": str(uuid4())}},
            {
                "headers": {
                    key: value for key, value in self.f.headers.items() if key != "Idempotency-Key"
                }
            },
            {"headers": [*self.f.headers.items(), ("Idempotency-Key", str(uuid4()))]},
        )
        for changes in cases:
            with self.subTest(changes=tuple(changes)):
                response = self.f.client.request(
                    "GET", self.path, **({"headers": self.f.headers} | changes)
                )
                self.assertEqual(response.status_code, 422, response.text)
                self.assertEqual(response.headers.get("cache-control"), "no-store")
        self.assertEqual(set(self.f.endpoint.calls), {"surface"})

    def test_get_requires_current_authority_and_presenter_before_reading_receipt(self):
        for failure in ("authority", "presenter", "retired"):
            with self.subTest(failure=failure):
                self.f.verifier.allowed = failure != "authority"
                self.f.endpoint.revoked = failure == "retired"
                headers = dict(self.f.headers)
                if failure == "presenter":
                    headers.pop("Branespace-Presenter-Session-Id")
                response = self.f.client.get(self.path, headers=headers)
                self.assertIn(response.status_code, (401, 422, 503), response.text)
                self.assertEqual(response.headers.get("cache-control"), "no-store")
        self.assertEqual(set(self.f.endpoint.calls), {"surface"})
