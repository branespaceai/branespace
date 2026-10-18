"""Protected local context UI protocol against actual Better Auth and TLS Core."""

import asyncio
import json
import os
import socket
import threading
import time
import unittest
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit
from uuid import uuid4

import httpx2
from fastapi import FastAPI

from branespace.app.runtime.managed.client import ManagedClientError
from branespace.app.runtime.managed.login import NativeManagedLogin
from branespace.app.runtime.storage.selection import initialize_selected_core
from branespace.app.server.features.governance.local_access.contexts import (
    AppManagedContextEndpoint,
)
from branespace.app.services.governance.identity import context_join
from branespace.app.services.governance.identity.contexts import (
    LocalManagedContextError,
    LocalManagedContextOutcomeUnknown,
    join_managed_context,
    leave_managed_context,
    rejoin_managed_context,
)
from branespace.app.services.governance.identity.human_sessions import (
    ManagedHumanSessionError,
    ManagedHumanSessions,
)
from branespace.app.services.governance.identity.local import read_local_identity
from branespace.app.services.governance.local_access.http_command_authority.service import (
    LocalHttpCommandAuthorityVerifier,
)
from branespace.surfaces.http.application.services import HttpServices
from branespace.surfaces.http.features.governance.managed_contexts.routes import router

from . import test_local_context_commands as context_fixture


class OptionalManagedContextHttpTests(unittest.IsolatedAsyncioTestCase):
    async def test_absent_identity_support_is_explicit_after_local_authority(self):
        app = FastAPI()
        app.state.services = HttpServices(
            status_service=None,
            local_http_command_authority_verifier=LocalHttpCommandAuthorityVerifier(
                expected_token="synthetic-local-authority",
                authority_scope="synthetic-test-home",
            ),
        )
        app.include_router(router)
        async with httpx2.AsyncClient(
            transport=httpx2.ASGITransport(app=app), base_url="http://127.0.0.1:8000"
        ) as client:
            for headers, expected in (
                ({}, 401),
                ({"Authorization": "Bearer synthetic-local-authority"}, 401),
                (
                    {
                        "Authorization": "Bearer synthetic-local-authority",
                        "Origin": "http://127.0.0.1:5173",
                    },
                    503,
                ),
            ):
                response = await client.post(
                    "/api/v1/identity/contexts/query",
                    headers=headers,
                    content="private-invalid-input",
                )
                self.assertEqual(response.status_code, expected)
                self.assertEqual(response.headers.get("cache-control"), "no-store")
                self.assertNotIn("private-invalid-input", response.text)
                if expected == 503:
                    self.assertEqual(
                        response.json(), {"detail": "managed_context.identity_unavailable"}
                    )


@unittest.skipUnless(os.environ.get("BRANESPACE_ID_SOURCE_ROOT"), "explicit ID source not supplied")
class ManagedContextHttpTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.fixture = context_fixture.LocalManagedContextCommandTests()
        self.fixture.addCleanup = self.addCleanup
        self.fixture.setUp()
        self.opened = []
        self.account = 0
        self.hold_browser = False

        def opener(url):
            self.opened.append(url)
            return True if self.hold_browser else self.fixture.browser(self.account)(url)

        self.endpoint = AppManagedContextEndpoint(
            home=self.fixture.home,
            shell_origin="http://127.0.0.1:5173",
            opener=opener,
        )
        self.app = FastAPI()
        self.app.state.services = HttpServices(
            status_service=None,
            managed_context_endpoint=self.endpoint,
            local_http_command_authority_verifier=LocalHttpCommandAuthorityVerifier(
                expected_token="synthetic-local-authority",
                authority_scope="synthetic-test-home",
            ),
        )
        self.app.include_router(router)
        self.base = "/api/v1/identity/contexts"
        self.headers = {
            "Authorization": "Bearer synthetic-local-authority",
            "Origin": "http://127.0.0.1:5173",
        }

    async def asyncSetUp(self):
        self.http = httpx2.AsyncClient(
            transport=httpx2.ASGITransport(app=self.app), base_url="http://127.0.0.1:8000"
        )

    async def asyncTearDown(self):
        await self.endpoint.close()
        await self.http.aclose()

    async def request(self, method, suffix="", *, body=None, headers=None):
        response = await self.http.request(
            method,
            self.base + suffix,
            json=body,
            headers=self.headers if headers is None else headers,
        )
        self.assertEqual(response.headers.get("cache-control"), "no-store")
        return response

    async def review(self):
        response = await self.request(
            "POST", "/review", body={"configuration": self.fixture.configuration.payload()}
        )
        self.assertEqual(response.status_code, 200)
        return response.json()

    async def start(self, *, rejoin=None):
        review = await self.review()
        attempt = str(uuid4())
        values = {"attempt_id": attempt, "configuration_digest": review["configuration_digest"]}
        if rejoin is None:
            values.update(action="join", configuration=review["configuration"])
        else:
            values.update(
                action="rejoin",
                context_id=rejoin["context_id"],
                expected_revision=rejoin["revision"],
            )
        started = time.monotonic()
        response = await self.request("POST", "/attempts", body=values)
        self.assertEqual(response.status_code, 202)
        self.assertLess(time.monotonic() - started, 1)
        return attempt

    async def wait_state(self, attempt, states):
        deadline = time.monotonic() + 15
        while time.monotonic() < deadline:
            value = (
                await self.request("POST", "/attempts/" + attempt + "/inspect", body={})
            ).json()
            if value["state"] in states:
                return value
            await asyncio.sleep(0.02)
        self.fail("The bounded managed ceremony did not reach the expected state.")

    async def test_authentication_and_explicit_review_precede_all_network(self):
        for headers in (
            {},
            {**self.headers, "Origin": "http://127.0.0.1:6666"},
            {**self.headers, "Authorization": "Bearer wrong"},
        ):
            response = await self.request(
                "POST", "/review", body={"configuration": "private-sentinel"}, headers=headers
            )
            self.assertEqual(response.status_code, 401)
            self.assertNotIn("private-sentinel", response.text)
        await self.review()
        self.assertEqual(self.opened, [])
        self.assertEqual((await self.request("POST", "/query", body={})).json(), {"contexts": []})

        invalid = {**self.fixture.configuration.payload(), "client_secret": "private-sentinel"}
        response = await self.request("POST", "/review", body={"configuration": invalid})
        self.assertEqual(response.status_code, 422)
        self.assertNotIn("private-sentinel", response.text)
        self.assertEqual(self.opened, [])

    async def test_real_sign_in_requires_complete_then_leave_and_wrong_person_rejoin_is_denied(
        self,
    ):
        attempt = await self.start()
        await self.wait_state(attempt, {"ready", "failed"})
        self.assertEqual((await self.request("POST", "/query", body={})).json(), {"contexts": []})
        result = await self.request("POST", f"/attempts/{attempt}/complete", body={})
        self.assertEqual(result.json()["state"], "completed")
        context = result.json()["context"]
        self.assertEqual(context["local_principal_id"], self.fixture.personal.principal_id)
        self.assertEqual(read_local_identity(self.fixture.home), self.fixture.personal)
        self.assertNotIn("access_token", result.text)
        self.assertNotIn("id_token", result.text)
        cancelled = (await self.request("POST", f"/attempts/{attempt}/cancel", body={})).json()
        self.assertEqual(cancelled["state"], "completed")
        left = (
            await self.request(
                "POST", f"/{context['context_id']}/leave", body={"expected_revision": 1}
            )
        ).json()
        self.assertEqual(left["state"], "left")
        self.account = 1
        attempt = await self.start(rejoin=left)
        await self.wait_state(attempt, {"ready", "failed"})
        denied = (await self.request("POST", f"/attempts/{attempt}/complete", body={})).json()
        self.assertEqual(denied["state"], "failed")
        self.assertEqual(
            (await self.request("POST", "/query", body={})).json()["contexts"][0]["state"], "left"
        )
        self.account = 0
        attempt = await self.start(rejoin=left)
        await self.wait_state(attempt, {"ready", "failed"})
        self.assertEqual(
            (await self.request("POST", f"/attempts/{attempt}/complete", body={})).json()["state"],
            "completed",
        )

    async def test_cancel_closes_pending_listener_and_cannot_complete_late(self):
        self.hold_browser = True
        attempt = await self.start()
        await self.wait_state(attempt, {"signing_in"})
        deadline = time.monotonic() + 3
        while not self.opened and time.monotonic() < deadline:
            await asyncio.sleep(0.02)
        self.assertEqual(len(self.opened), 1)
        started = time.monotonic()
        cancelled = (await self.request("POST", f"/attempts/{attempt}/cancel", body={})).json()
        self.assertLess(time.monotonic() - started, 2)
        self.assertEqual(cancelled["state"], "cancelled")
        self.assertEqual(
            (await self.request("POST", f"/attempts/{attempt}/complete", body={})).json()["state"],
            "cancelled",
        )
        self.assertEqual((await self.request("POST", "/query", body={})).json(), {"contexts": []})
        self.assertEqual(read_local_identity(self.fixture.home), self.fixture.personal)

    async def test_cancel_after_commit_admission_reports_completed_without_rollback_claim(self):
        attempt = await self.start()
        self.assertEqual((await self.wait_state(attempt, {"ready", "failed"}))["state"], "ready")
        entered, release = threading.Event(), threading.Event()
        original = context_join.complete_managed_context

        def commit(**values):
            entered.set()
            if not release.wait(5):
                raise AssertionError("Commit gate fixture was not released.")
            return original(**values)

        with patch.object(context_join, "complete_managed_context", side_effect=commit):
            complete = asyncio.create_task(
                self.request("POST", f"/attempts/{attempt}/complete", body={})
            )
            self.assertTrue(await asyncio.to_thread(entered.wait, 5))
            cancel = asyncio.create_task(
                self.request("POST", f"/attempts/{attempt}/cancel", body={})
            )
            try:
                await asyncio.sleep(0.05)
                self.assertFalse(cancel.done())
            finally:
                release.set()
            completed, cancelled = await asyncio.gather(complete, cancel)
        self.assertEqual(completed.json()["state"], "completed")
        self.assertEqual(cancelled.json()["state"], "completed")
        self.assertEqual(len((await self.request("POST", "/query", body={})).json()["contexts"]), 1)

    async def test_uncertain_commit_requires_inspection_and_never_replays(self):
        attempt = await self.start()
        self.assertEqual((await self.wait_state(attempt, {"ready", "failed"}))["state"], "ready")
        original = context_join.complete_managed_context

        def commit(**values):
            original(**values)
            raise LocalManagedContextOutcomeUnknown

        with patch.object(context_join, "complete_managed_context", side_effect=commit) as mutation:
            result = await self.request("POST", f"/attempts/{attempt}/complete", body={})
            self.assertEqual(result.json()["state"], "outcome_unknown")
            repeated = await self.request("POST", f"/attempts/{attempt}/complete", body={})
            self.assertEqual(repeated.json()["state"], "outcome_unknown")
            self.assertEqual(mutation.call_count, 1)
        self.assertEqual(len((await self.request("POST", "/query", body={})).json()["contexts"]), 1)

    async def test_profile_finishing_after_deadline_cannot_publish_a_context(self):
        attempt_id = await self.start()
        self.assertEqual((await self.wait_state(attempt_id, {"ready", "failed"}))["state"], "ready")
        attempt = self.endpoint._joins._attempts[attempt_id]
        original = attempt.client.profile

        async def late_profile():
            result = await original()
            # Model a delayed timer callback while real profile I/O crossed the
            # ceremony deadline. Publication must enforce its own current bound.
            attempt.deadline = time.monotonic() - 1
            return result

        with patch.object(attempt.client, "profile", side_effect=late_profile):
            result = await self.request("POST", f"/attempts/{attempt_id}/complete", body={})
        self.assertEqual(result.json()["state"], "failed")
        self.assertEqual((await self.request("POST", "/query", body={})).json(), {"contexts": []})

    async def test_session_routes_require_local_authority_and_exact_origin_before_input(self):
        context_id, attempt_id = str(uuid4()), str(uuid4())
        paths = [f"/{context_id}/session/{action}" for action in ("start", "query", "end")]
        paths += [
            f"/session/attempts/{attempt_id}/{action}"
            for action in ("inspect", "complete", "cancel")
        ]
        for path in paths:
            for headers in ({}, {**self.headers, "Origin": "http://127.0.0.1:6666"}):
                response = await self.request(
                    "POST", path, body={"password": "private-sentinel"}, headers=headers
                )
                self.assertEqual(response.status_code, 401)
                self.assertNotIn("private-sentinel", response.text)
        self.assertEqual(self.opened, [])

    async def test_http_signin_retains_only_memory_access_and_leave_cancels_pending_replacement(
        self,
    ):
        attempt = await self.start()
        self.assertEqual((await self.wait_state(attempt, {"ready", "failed"}))["state"], "ready")
        joined = (await self.request("POST", f"/attempts/{attempt}/complete", body={})).json()[
            "context"
        ]
        context_id = joined["context_id"]
        session_path = f"/{context_id}/session"
        self.assertEqual(
            (await self.request("POST", session_path + "/query", body={})).json()["state"],
            "signed_out",
        )
        login = str(uuid4())
        response = await self.request(
            "POST",
            session_path + "/start",
            body={
                "attempt_id": login,
                "expected_revision": joined["revision"],
            },
        )
        self.assertEqual(response.status_code, 202)
        deadline = time.monotonic() + 15
        login_path = f"/session/attempts/{login}"
        while True:
            inspected = (await self.request("POST", login_path + "/inspect", body={})).json()
            if inspected["state"] in ("ready", "failed"):
                break
            self.assertLess(time.monotonic(), deadline)
            await asyncio.sleep(0.02)
        self.assertEqual(inspected["state"], "ready")
        self.assertEqual(set(inspected), {"attempt_id", "context_id", "state"})
        completed = (await self.request("POST", login_path + "/complete", body={})).json()
        self.assertEqual(completed["state"], "completed")
        self.assertEqual(
            (await self.request("POST", session_path + "/query", body={})).json()["state"],
            "signed_in",
        )
        async with self.endpoint._sessions.lease(context_id) as lease:
            self.assertEqual(lease.context.remote_scope.principal_id, joined["remote_principal_id"])
            self.assertEqual(await lease.client.list_conversations(), ())
        self.assertEqual(
            (await self.request("POST", session_path + "/end", body={})).json()["state"],
            "signed_out",
        )
        with self.assertRaises(ManagedHumanSessionError):
            async with self.endpoint._sessions.lease(context_id):
                self.fail("Signed out browser retained remote authority.")
        self.hold_browser = True
        replacement = str(uuid4())
        response = await self.request(
            "POST",
            session_path + "/start",
            body={
                "attempt_id": replacement,
                "expected_revision": joined["revision"],
            },
        )
        self.assertEqual(response.status_code, 202)
        left = await self.request("POST", f"/{context_id}/leave", body={"expected_revision": 1})
        self.assertEqual(left.json()["state"], "left")
        cancelled = await self.request("POST", f"/session/attempts/{replacement}/complete", body={})
        self.assertEqual(cancelled.json()["state"], "cancelled")
        self.assertEqual(read_local_identity(self.fixture.home), self.fixture.personal)


@unittest.skipUnless(os.environ.get("BRANESPACE_ID_SOURCE_ROOT"), "explicit ID source not supplied")
class ManagedHumanSessionTests(unittest.IsolatedAsyncioTestCase):
    """Real issuer and HTTPS service; joining metadata supplies no retained login."""

    def setUp(self):
        self.fixture = context_fixture.LocalManagedContextCommandTests()
        self.fixture.addCleanup = self.addCleanup
        self.fixture.setUp()
        self.account = 0
        self.hold_browser = False
        self.opened = []

        def opener(url):
            self.opened.append(url)
            return True if self.hold_browser else self.fixture.browser(self.account)(url)

        self.sessions = ManagedHumanSessions(home=self.fixture.home, opener=opener)
        self.addAsyncCleanup(self.sessions.close)

    async def asyncSetUp(self):
        self.context = await asyncio.to_thread(
            join_managed_context,
            configuration=self.fixture.configuration,
            opener=self.fixture.browser(),
            **self.fixture.common,
        )

    async def start(self, *, context=None):
        selected = self.context if context is None else context
        attempt = str(uuid4())
        result = await self.sessions.start(
            attempt_id=attempt,
            context_id=selected.context_id,
            expected_revision=selected.revision,
        )
        self.assertEqual(result["attempt_id"], attempt)
        self.assertEqual(result["context_id"], selected.context_id)
        return attempt

    async def wait_state(self, attempt, states):
        deadline = time.monotonic() + 15
        while time.monotonic() < deadline:
            value = self.sessions.inspect(attempt_id=attempt)
            if value["state"] in states:
                return value
            await asyncio.sleep(0.02)
        self.fail("Memory-only sign-in did not reach its bounded expected state.")

    async def login(self, *, context=None):
        attempt = await self.start(context=context)
        self.assertEqual((await self.wait_state(attempt, {"ready", "failed"}))["state"], "ready")
        result = await self.sessions.complete(attempt_id=attempt)
        self.assertEqual(result["state"], "completed")
        return attempt

    async def assert_signed_out(self):
        self.assertEqual(
            await self.sessions.state(context_id=self.context.context_id),
            {"context_id": self.context.context_id, "state": "signed_out"},
        )
        with self.assertRaises(ManagedHumanSessionError):
            async with self.sessions.lease(self.context.context_id):
                self.fail("Signed-out context yielded remote authority.")

    def assert_listener_closed(self, authorization_url):
        redirect = parse_qs(urlsplit(authorization_url).query)["redirect_uri"][0]
        parsed = urlsplit(redirect)
        with socket.socket() as probe:
            probe.settimeout(0.5)
            self.assertNotEqual(probe.connect_ex((parsed.hostname, parsed.port)), 0)

    async def test_join_ready_and_restart_never_supply_implicit_remote_authority(self):
        await self.assert_signed_out()
        self.assertEqual(self.opened, [])
        attempt = await self.start()
        self.assertEqual((await self.wait_state(attempt, {"ready", "failed"}))["state"], "ready")
        await self.assert_signed_out()
        self.assertEqual((await self.sessions.complete(attempt_id=attempt))["state"], "completed")
        async with self.sessions.lease(self.context.context_id) as lease:
            self.assertEqual(lease.context, self.context)
            profile = await lease.client.profile()
            self.assertEqual(profile.principal_id, self.context.remote_scope.principal_id)
        replacement = ManagedHumanSessions(home=self.fixture.home, opener=lambda _: False)
        self.addAsyncCleanup(replacement.close)
        self.assertEqual(
            (await replacement.state(context_id=self.context.context_id))["state"], "signed_out"
        )
        with self.assertRaises(ManagedHumanSessionError):
            async with replacement.lease(self.context.context_id):
                self.fail("Restart reconstructed a bearer from durable context metadata.")

    async def test_state_and_local_home_never_persist_or_project_the_memory_bearer(self):
        attempt = await self.login()
        async with self.sessions.lease(self.context.context_id) as lease:
            token = lease.client._login.access_token
            self.assertNotEqual(token, "")
        views = json.dumps(
            [
                self.sessions.inspect(attempt_id=attempt),
                await self.sessions.state(context_id=self.context.context_id),
            ]
        )
        self.assertTrue(token not in views, "Session projections exposed a bearer.")
        self.assertNotIn("access_token", views)
        for path in self.fixture.home.rglob("*"):
            if path.is_file():
                self.assertTrue(
                    token.encode() not in path.read_bytes(), "Local home persisted a bearer."
                )
        self.assertEqual(read_local_identity(self.fixture.home), self.fixture.personal)
        await self.sessions.sign_out(context_id=self.context.context_id)
        await self.assert_signed_out()
        await self.sessions.complete(attempt_id=attempt)
        await self.assert_signed_out()

    async def test_wrong_account_replacement_drops_the_prior_session_before_authentication(self):
        await self.login()
        self.account = 1
        self.hold_browser = True
        attempt = await self.start()
        self.assertEqual(
            (await self.wait_state(attempt, {"signing_in", "failed"}))["state"], "signing_in"
        )
        await self.assert_signed_out()
        deadline = time.monotonic() + 5
        while len(self.opened) < 2 and time.monotonic() < deadline:
            await asyncio.sleep(0.02)
        self.assertEqual(len(self.opened), 2)
        await asyncio.to_thread(self.fixture.browser(1), self.opened[-1])
        self.assertEqual((await self.wait_state(attempt, {"ready", "failed"}))["state"], "failed")
        await self.assert_signed_out()

    async def test_sign_out_during_lease_suppresses_return_and_forgets_client_bearer(self):
        await self.login()
        retained = None

        async def disclose():
            nonlocal retained
            async with self.sessions.lease(self.context.context_id) as lease:
                retained = lease.client
                await lease.client.list_conversations()
                await self.sessions.sign_out(context_id=self.context.context_id)
                return "must not escape the lease"

        with self.assertRaises(ManagedHumanSessionError):
            await disclose()
        self.assertIsNone(retained._login)
        await self.assert_signed_out()

    async def test_new_session_for_same_context_does_not_revive_an_old_lease(self):
        await self.login()

        async def disclose():
            async with self.sessions.lease(self.context.context_id) as lease:
                await lease.client.list_conversations()
                await self.login()
                return "must not escape the replaced lease"

        with self.assertRaises(ManagedHumanSessionError):
            await disclose()
        self.assertEqual(
            (await self.sessions.state(context_id=self.context.context_id))["state"], "signed_in"
        )
        async with self.sessions.lease(self.context.context_id):
            pass

    async def test_leave_and_rejoin_cannot_resurrect_revision_one_session(self):
        await self.login()

        async def disclose():
            async with self.sessions.lease(self.context.context_id) as lease:
                await lease.client.list_conversations()
                await asyncio.to_thread(
                    leave_managed_context,
                    context_id=self.context.context_id,
                    expected_revision=self.context.revision,
                    **self.fixture.common,
                )
                return "must not escape the left context"

        with self.assertRaises(ManagedHumanSessionError):
            await disclose()
        rejoined = await asyncio.to_thread(
            rejoin_managed_context,
            context_id=self.context.context_id,
            expected_revision=2,
            opener=self.fixture.browser(),
            **self.fixture.common,
        )
        self.assertEqual(rejoined.revision, 3)
        await self.assert_signed_out()
        with self.assertRaises(ManagedHumanSessionError):
            await self.start()
        await self.login(context=rejoined)
        async with self.sessions.lease(self.context.context_id) as lease:
            self.assertEqual(lease.context.revision, 3)

    async def test_revocation_after_read_suppresses_return_without_effect_grant_changes(self):
        await self.login()
        native = self.fixture.fixture
        subject = native.fixture["accounts"][0]["subject"]

        async def disclose():
            async with self.sessions.lease(self.context.context_id) as lease:
                await lease.client.list_conversations()
                await asyncio.to_thread(native._membership, "revoke", subject, 1)
                return "must not escape revoked membership"

        with self.assertRaises(ManagedHumanSessionError):
            await disclose()
        await self.assert_signed_out()

    async def test_expired_bearer_denies_admission_before_yield(self):
        await self.login()
        async with self.sessions.lease(self.context.context_id) as lease:
            retained = lease.client
        retained._clock = lambda: float("inf")
        with self.assertRaises(ManagedHumanSessionError):
            async with self.sessions.lease(self.context.context_id):
                self.fail("Expired bearer passed lease admission.")
        await self.assert_signed_out()

    async def test_personal_core_replacement_during_lease_suppresses_return(self):
        await self.login()

        async def disclose():
            async with self.sessions.lease(self.context.context_id) as lease:
                await lease.client.list_conversations()
                old_home = self.fixture.home.with_name("previous-personal")
                await asyncio.to_thread(self.fixture.home.rename, old_home)
                await asyncio.to_thread(initialize_selected_core, self.fixture.home)
                return "must not escape the replaced Personal Core"

        with self.assertRaises(ManagedHumanSessionError):
            await disclose()
        self.assertNotEqual(read_local_identity(self.fixture.home), self.fixture.personal)
        await self.assert_signed_out()

    async def test_operation_uncertainty_is_not_replaced_by_post_signout_error(self):
        await self.login()
        failure = ManagedClientError("outcome_unknown")
        with self.assertRaises(ManagedClientError) as caught:
            async with self.sessions.lease(self.context.context_id):
                await self.sessions.sign_out(context_id=self.context.context_id)
                raise failure
        self.assertIs(caught.exception, failure)
        await self.assert_signed_out()

    async def test_simultaneous_complete_observers_share_one_retained_session(self):
        attempt = await self.start()
        self.assertEqual((await self.wait_state(attempt, {"ready", "failed"}))["state"], "ready")
        first, second = await asyncio.gather(
            self.sessions.complete(attempt_id=attempt), self.sessions.complete(attempt_id=attempt)
        )
        self.assertEqual(first["state"], "completed")
        self.assertEqual(second, first)
        self.assertEqual(
            (await self.sessions.state(context_id=self.context.context_id))["state"], "signed_in"
        )
        async with self.sessions.lease(self.context.context_id) as lease:
            await lease.client.profile()

    async def test_close_waits_for_already_cancelled_human_listener_cleanup(self):
        self.hold_browser = True
        attempt = await self.start()
        await self.wait_state(attempt, {"signing_in"})
        await self._assert_close_owns_cancel_cleanup(self.sessions, attempt)

    async def test_signout_waits_for_already_cancelled_human_listener_cleanup(self):
        self.hold_browser = True
        attempt = await self.start()
        await self.wait_state(attempt, {"signing_in"})
        await self._assert_close_owns_cancel_cleanup(self.sessions, attempt, sign_out=True)

    async def test_close_waits_for_already_cancelled_join_listener_cleanup(self):
        joins = context_join.ManagedContextJoin(home=self.fixture.home, opener=lambda _: True)
        self.addAsyncCleanup(joins.close)
        attempt = str(uuid4())
        await joins.start(
            attempt_id=attempt,
            action="join",
            configuration=self.fixture.configuration,
            configuration_digest=self.fixture.configuration.digest,
        )
        deadline = time.monotonic() + 10
        while joins.inspect(attempt_id=attempt)["state"] != "signing_in":
            self.assertLess(time.monotonic(), deadline)
            await asyncio.sleep(0.02)
        await self._assert_close_owns_cancel_cleanup(joins, attempt)

    async def test_repeated_observer_cancellation_cannot_abandon_human_listener_cleanup(self):
        self.hold_browser = True
        attempt = await self.start()
        await self.wait_state(attempt, {"signing_in"})
        await self._assert_close_owns_cancel_cleanup(
            self.sessions, attempt, interrupt_observer=True
        )

    async def test_repeated_observer_cancellation_cannot_abandon_signout_cleanup(self):
        self.hold_browser = True
        attempt = await self.start()
        await self.wait_state(attempt, {"signing_in"})
        await self._assert_close_owns_cancel_cleanup(
            self.sessions, attempt, sign_out=True, interrupt_observer=True
        )

    async def test_repeated_observer_cancellation_cannot_abandon_join_listener_cleanup(self):
        joins = context_join.ManagedContextJoin(home=self.fixture.home, opener=lambda _: True)
        self.addAsyncCleanup(joins.close)
        attempt = str(uuid4())
        await joins.start(
            attempt_id=attempt,
            action="join",
            configuration=self.fixture.configuration,
            configuration_digest=self.fixture.configuration.digest,
        )
        deadline = time.monotonic() + 10
        while joins.inspect(attempt_id=attempt)["state"] != "signing_in":
            self.assertLess(time.monotonic(), deadline)
            await asyncio.sleep(0.02)
        await self._assert_close_owns_cancel_cleanup(joins, attempt, interrupt_observer=True)

    async def _assert_close_owns_cancel_cleanup(
        self, owner, attempt, *, sign_out=False, interrupt_observer=False
    ):
        entered, release = threading.Event(), threading.Event()
        original = NativeManagedLogin.close

        def gated_close(login):
            entered.set()
            if not release.wait(5):
                raise AssertionError("Listener cleanup gate was not released.")
            original(login)

        with patch.object(NativeManagedLogin, "close", gated_close):
            cancelled = asyncio.create_task(owner.cancel(attempt_id=attempt))
            closed = None
            try:
                self.assertTrue(await asyncio.to_thread(entered.wait, 5))
                self.assertEqual(owner.inspect(attempt_id=attempt)["state"], "cancelled")
                if interrupt_observer:
                    cancelled.cancel()
                    await asyncio.sleep(0)
                    cancelled.cancel()
                    await asyncio.sleep(0.02)
                    self.assertFalse(cancelled.done(), "Cancelled observer abandoned custody.")
                with self.assertRaises((ManagedHumanSessionError, LocalManagedContextError)):
                    if owner is self.sessions:
                        await self.start()
                    else:
                        await owner.start(
                            attempt_id=str(uuid4()),
                            action="join",
                            configuration=self.fixture.configuration,
                            configuration_digest=self.fixture.configuration.digest,
                        )
                closed = asyncio.create_task(
                    owner.sign_out(context_id=self.context.context_id)
                    if sign_out
                    else owner.close()
                )
                await asyncio.sleep(0.05)
                self.assertFalse(closed.done(), "Close returned before owned listener cleanup.")
                if interrupt_observer:
                    closed.cancel()
                    await asyncio.sleep(0)
                    closed.cancel()
                    await asyncio.sleep(0.02)
                    self.assertFalse(closed.done(), "Repeated cancellation abandoned close.")
            finally:
                release.set()
                results = await asyncio.wait_for(
                    asyncio.gather(
                        cancelled,
                        *([] if closed is None else [closed]),
                        return_exceptions=interrupt_observer,
                    ),
                    5,
                )
            if interrupt_observer:
                self.assertTrue(all(isinstance(value, asyncio.CancelledError) for value in results))
        redirect = urlsplit(self.fixture.configuration.redirect_uri)
        with socket.socket() as probe:
            probe.settimeout(0.5)
            self.assertNotEqual(probe.connect_ex((redirect.hostname, redirect.port)), 0)
        await self.assert_signed_out()
        if sign_out:
            # Cleanup, rather than a terminal label, releases browser capacity.
            replacement = await self.start()
            await self.sessions.cancel(attempt_id=replacement)

    async def test_cancel_and_close_end_pending_listener_without_publishing_a_session(self):
        self.hold_browser = True
        for close in (False, True):
            with self.subTest(close=close):
                attempt = await self.start()
                self.assertEqual(
                    (await self.wait_state(attempt, {"signing_in", "failed"}))["state"],
                    "signing_in",
                )
                deadline = time.monotonic() + 5
                count = 2 if close else 1
                while len(self.opened) < count and time.monotonic() < deadline:
                    await asyncio.sleep(0.02)
                self.assertEqual(len(self.opened), count)
                started = time.monotonic()
                if close:
                    await self.sessions.close()
                else:
                    self.assertEqual(
                        (await self.sessions.cancel(attempt_id=attempt))["state"], "cancelled"
                    )
                self.assertLess(time.monotonic() - started, 2)
                self.assert_listener_closed(self.opened[-1])
                self.assertEqual(
                    (await self.sessions.complete(attempt_id=attempt))["state"], "cancelled"
                )
                await self.assert_signed_out()


class ManagedUpdateOwnerTests(unittest.IsolatedAsyncioTestCase):
    async def test_cancelled_native_start_remains_busy_for_both_identity_owners(self):
        for family, closing in (
            ("session", False),
            ("join", False),
            ("session", True),
            ("join", True),
        ):
            with self.subTest(family=family, closing=closing):
                entered, release, finished = threading.Event(), threading.Event(), threading.Event()

                def native(*args, entered=entered, release=release, finished=finished, **kwargs):
                    entered.set()
                    try:
                        if not release.wait(4):
                            raise AssertionError("native identity call was not released")
                    finally:
                        finished.set()

                if family == "session":
                    owner = ManagedHumanSessions(home=None, storage_provider=object())
                    start = dict(
                        attempt_id=str(uuid4()), context_id=str(uuid4()), expected_revision=1
                    )
                    patcher = patch.object(owner, "_capture", native)
                else:
                    owner = context_join.ManagedContextJoin(home=None, storage_provider=object())
                    start = dict(
                        attempt_id=str(uuid4()),
                        action="rejoin",
                        context_id=str(uuid4()),
                        expected_revision=1,
                        configuration_digest="sha256:" + "a" * 64,
                    )
                    patcher = patch.object(context_join, "prepare_managed_context", native)
                with patcher:
                    pending = asyncio.create_task(owner.start(**start))
                    try:
                        self.assertTrue(await asyncio.to_thread(entered.wait, 2))
                        hold = owner.pause_for_update()
                        pending.cancel()
                        with self.assertRaises(asyncio.CancelledError):
                            await pending
                        self.assertFalse(finished.is_set())
                        self.assertFalse(owner.update_pause_settled(hold))
                        with self.assertRaises(
                            (ManagedHumanSessionError, LocalManagedContextError)
                        ):
                            await owner.start(**{**start, "attempt_id": str(uuid4())})
                        if closing:
                            closed = asyncio.create_task(owner.close())
                            await asyncio.sleep(0.01)
                            self.assertFalse(closed.done())
                            release.set()
                            await asyncio.wait_for(closed, 2)
                            self.assertTrue(finished.is_set())
                            with self.assertRaises(RuntimeError):
                                owner.update_pause_settled(hold)
                            continue
                        release.set()
                        self.assertTrue(await asyncio.to_thread(finished.wait, 2))
                        deadline = asyncio.get_running_loop().time() + 2
                        while not owner.update_pause_settled(hold):
                            self.assertLess(asyncio.get_running_loop().time(), deadline)
                            await asyncio.sleep(0.005)
                        self.assertEqual(owner._attempts, {})
                        owner.resume_after_update(hold)
                    finally:
                        release.set()
                        if not pending.done():
                            pending.cancel()
                        await asyncio.gather(pending, return_exceptions=True)
                        await owner.close()

    async def test_update_handles_and_live_ceremonies_are_checked_by_their_owner(self):
        from types import SimpleNamespace

        for owner in (
            ManagedHumanSessions(home=None, storage_provider=object()),
            context_join.ManagedContextJoin(home=None, storage_provider=object()),
        ):
            hold = owner.pause_for_update()
            self.assertTrue(owner.update_pause_settled(hold))
            owner._attempts["synthetic"] = SimpleNamespace(
                state="ready", task=None, login=None, settlement=None
            )
            self.assertFalse(owner.update_pause_settled(hold))
            owner._attempts.clear()
            async with owner._gate:
                self.assertFalse(owner.update_pause_settled(hold))
            self.assertTrue(owner.update_pause_settled(hold))
            with self.assertRaises(RuntimeError):
                owner.pause_for_update()
            for invalid in (None, object()):
                with self.assertRaises(RuntimeError):
                    owner.update_pause_settled(invalid)
                with self.assertRaises(RuntimeError):
                    owner.resume_after_update(invalid)

            async def foreign_loop(owner=owner, hold=hold):
                with self.assertRaises(RuntimeError):
                    owner.resume_after_update(hold)

            await asyncio.to_thread(lambda: asyncio.run(foreign_loop()))
            owner.resume_after_update(hold)
            with self.assertRaises(RuntimeError):
                owner.resume_after_update(hold)
            await owner.close()
            if isinstance(owner, ManagedHumanSessions):
                state = await owner.state(context_id=str(uuid4()))
                self.assertEqual(state["state"], "signed_out")
            with self.assertRaises(RuntimeError):
                owner.pause_for_update()

    async def test_cancelled_context_read_is_retained_by_the_composed_hold(self):
        from branespace.app.server.features.governance.local_access import contexts
        from branespace.app.server.features.governance.local_access.managed_composition import (
            LocalManagedServices,
        )

        entered, release = threading.Event(), threading.Event()
        endpoint = AppManagedContextEndpoint(
            home=None, shell_origin=None, sessions=object(), storage_provider=object()
        )
        services = LocalManagedServices(endpoint, None, None)

        def inspect(**kwargs):
            entered.set()
            if not release.wait(4):
                raise AssertionError("context read was not released")
            return ()

        with patch.object(contexts, "inspect_managed_contexts", inspect):
            pending = asyncio.create_task(endpoint.list_contexts())
            try:
                self.assertTrue(await asyncio.to_thread(entered.wait, 2))
                hold = services.pause_for_update()
                pending.cancel()
                with self.assertRaises(asyncio.CancelledError):
                    await pending
                self.assertFalse(services.update_pause_settled(hold))
                release.set()
                deadline = asyncio.get_running_loop().time() + 2
                while not services.update_pause_settled(hold):
                    self.assertLess(asyncio.get_running_loop().time(), deadline)
                    await asyncio.sleep(0.005)
                services.resume_after_update(hold)
            finally:
                release.set()
                await services.close()
