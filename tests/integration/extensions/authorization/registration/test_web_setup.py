"""Real Web two-review coordinator, with a synthetic presenter, HTTPS and vault."""

import base64
import hmac
import threading
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import patch
from urllib.parse import parse_qs, urlencode, urlsplit
from uuid import uuid4

from branespace.app.runtime.oauth.writer_owner import OAuthWriterOwner
from branespace.app.server.features.governance.connections.oauth import AppOAuthCallbackEndpoint
from branespace.app.services.governance.authorizations.ceremony import callback as callback_attempt
from branespace.app.services.governance.authorizations.ceremony import (
    discovery as discovery_attempt,
)
from branespace.app.services.governance.authorizations.ceremony import exchange as token_attempt
from branespace.app.services.governance.authorizations.custody.credentials import (
    OAuthCredentialVault,
)
from branespace.app.services.governance.authorizations.custody.pending import OAuthPrivateVault
from branespace.app.services.governance.local_access.web_shell_presenter import (
    InMemoryWebShellPresenterRegistry,
    WebShellPresenterBootstrap,
    WebShellPresenterProofRejectedError,
)
from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes
from branespace.plugin_api.contracts.connection_authorization_oauth_v1 import (
    OAUTH_WEB_PROOF_SCHEMA_ID,
    OAuthWebPresenterProof,
)
from branespace.surfaces.http.features.governance.connections.oauth_schemas import (
    OAuthSetupResponse,
)
from tests.integration.extensions.authorization.discovery.test_discovery_attempt import (
    OAuthDiscoveryScenario,
    PendingVault,
)
from tests.integration.extensions.authorization.lifecycle.test_http_callback import callback_client
from tests.support.connections.fixtures import last_event_sequence
from tests.support.http.fakes import FakeAuthorityVerifier
from tests.support.substrate.home import sqlite_storage_provider


class OAuthWebSetupTests(OAuthDiscoveryScenario, unittest.TestCase):
    def reloaded_presenter(self):
        session = self.registry.redeem(
            bootstrap=WebShellPresenterBootstrap(handoff_code=self.registry.issue_handoff()),
            shell_origin=self.origin,
            actor_id="local.node.operator",
            authority_scope=f"app_home:{self.home}",
            host_generation_id=self.host_generation,
        )
        return {
            "presenter_session_id": session.presenter_session_id,
            "host_generation_id": self.host_generation,
        }

    def test_reload_replaces_only_the_old_pages_options_after_explicit_prepare(self):
        self.web(prepare_only=True)
        presenter = self.reloaded_presenter()
        before = last_event_sequence(self.home)
        old_handle = self.setup._handles[self.connection.connection_id]
        client = callback_client(self.endpoint, FakeAuthorityVerifier())
        prefix = f"/api/v1/connections/{self.connection.connection_id}/oauth"
        headers = {"Authorization": "Bearer fixture", "Origin": self.origin}
        with patch("socket.getaddrinfo", side_effect=AssertionError("reload performed DNS")):
            observed = client.post(
                prefix + "/inspect", headers=headers, json={"presenter": presenter}
            )
            self.assertEqual(observed.status_code, 200, observed.text)
            self.assertEqual(observed.json()["step"], "idle")
            self.assertEqual(last_event_sequence(self.home), before)
            self.assertFalse(old_handle.closed)
            self.assertEqual(self.setup.inspect(**self.target), self.options)
            body = {
                "presenter": presenter,
                "source_id": self.source.source_brane_id,
                "expected_source_revision": self.source.revision,
                "replace_existing": False,
            }
            prepared = client.post(prefix + "/prepare", headers=headers, json=body)
            self.assertEqual(prepared.status_code, 200, prepared.text)
            fresh = prepared.json()
            self.assertEqual(fresh["step"], "options")
            self.assertNotEqual(fresh["request_id"], self.options["request_id"])
            self.assertTrue(old_handle.closed)
            self.assertEqual(last_event_sequence(self.home), before)
            again = client.post(prefix + "/prepare", headers=headers, json=body)
            self.assertEqual(again.json(), fresh)
            selected = client.post(
                prefix + "/select",
                headers=headers,
                json={
                    "presenter": presenter,
                    "request_id": fresh["request_id"],
                    "option_id": fresh["options"]["items"][0]["option_id"],
                    "allow_refresh": True,
                },
            )
            self.assertEqual(selected.status_code, 200, selected.text)
            self.assertEqual(
                selected.json()["review"]["presenter_session_id"], presenter["presenter_session_id"]
            )
            self.assertTrue(self.setup._handles[self.connection.connection_id].allow_refresh)
            rejected = client.post(
                prefix + "/select",
                headers=headers,
                json={
                    "presenter": self.presenter_identity,
                    "request_id": self.options["request_id"],
                    "option_id": self.options["options"]["items"][0]["option_id"],
                    "allow_refresh": False,
                },
            )
            self.assertEqual(rejected.status_code, 503)

    def test_retired_presenter_requests_renewal_without_changing_saved_setup(self):
        self.web(prepare_only=True)
        before = last_event_sequence(self.home)
        client = callback_client(self.endpoint, FakeAuthorityVerifier())
        path = f"/api/v1/connections/{self.connection.connection_id}/oauth/inspect"
        headers = {"Authorization": "Bearer fixture", "Origin": self.origin}
        rejected = client.post(
            path,
            headers=headers,
            json={"presenter": self.presenter_identity | {"presenter_session_id": str(uuid4())}},
        )
        self.assertEqual(rejected.status_code, 401)
        self.assertEqual(last_event_sequence(self.home), before)
        accepted = client.post(path, headers=headers, json={"presenter": self.presenter_identity})
        self.assertEqual(accepted.status_code, 200)
        self.assertEqual(accepted.json(), self.options)
        self.assertEqual(last_event_sequence(self.home), before)

    def test_reload_prepares_new_approval_without_reusing_the_old_pages_consent(self):
        review = self.web()
        presenter = self.reloaded_presenter()
        before = self.inspect()
        target = self.target | {"presenter": presenter}
        old_proof = self.proof(review["review"])
        with patch("socket.getaddrinfo", side_effect=AssertionError("reload performed DNS")):
            self.assertEqual(self.setup.inspect(**target)["step"], "idle")
            self.assertEqual(self.inspect(), before)
            fresh = self.setup.prepare(
                **target,
                source_id=self.source.source_brane_id,
                expected_source_revision=self.source.revision,
                replace_existing=True,
            )
            stopped = self.inspect()
            self.assertEqual(stopped.lifecycle.state, "absent")
            self.assertEqual(stopped.operations[-1].state.outcome, "no_effect")
            self.assertEqual(
                self.setup.prepare(
                    **target,
                    source_id=self.source.source_brane_id,
                    expected_source_revision=self.source.revision,
                    replace_existing=True,
                ),
                fresh,
            )
            with self.assertRaises(discovery_attempt.OAuthDiscoveryUnavailable):
                self.decide(old_proof)
            new_review = self.setup.select(
                **target,
                request_id=fresh["request_id"],
                option_id=fresh["options"]["items"][0]["option_id"],
                allow_refresh=False,
            )
            self.assertNotEqual(
                new_review["review"]["approval_id"], review["review"]["approval_id"]
            )
            self.assertNotEqual(
                new_review["review"]["operation_id"], review["review"]["operation_id"]
            )
            self.assertEqual(
                new_review["review"]["presenter_session_id"], presenter["presenter_session_id"]
            )
            self.assertFalse(self.setup._handles[self.connection.connection_id].allow_refresh)
            self.assertEqual(self.inspect().approvals[-1].payload["state"], "prepared")

    def test_new_page_waits_for_active_metadata_read_and_never_launches_the_browser(self):
        review = self.web()
        target = self.target | {"presenter": self.reloaded_presenter()}
        old_handle = self.setup._handles[self.connection.connection_id]
        reading, finish, replacing = threading.Event(), threading.Event(), threading.Event()
        original_read = discovery_attempt._DiscoveryAttempt.read
        original_lock = old_handle.lock

        class ObservedLock:
            def __enter__(self):
                if not original_lock.acquire(blocking=False):
                    replacing.set()
                    original_lock.acquire()
                return self

            def __exit__(self, *_):
                original_lock.release()

        old_handle.lock = ObservedLock()

        def read(attempt, role):
            if role == "protected_resource":
                reading.set()
                self.assertTrue(finish.wait(5), "metadata read was not released")
            return original_read(attempt, role)

        def prepare():
            return self.setup.prepare(
                **target,
                source_id=self.source.source_brane_id,
                expected_source_revision=self.source.revision,
                replace_existing=True,
            )

        with (
            self.network(),
            patch.object(discovery_attempt._DiscoveryAttempt, "read", read),
            patch.object(discovery_attempt.webbrowser, "open", side_effect=AssertionError),
            ThreadPoolExecutor(max_workers=2) as executor,
        ):
            decision = executor.submit(self.decide, self.proof(review["review"]))
            self.assertTrue(reading.wait(5), "metadata read never started")
            replacement = executor.submit(prepare)
            try:
                self.assertTrue(replacing.wait(5), "replacement never started")
                self.assertFalse(old_handle.closed)
                self.assertFalse(replacement.done())
            finally:
                finish.set()
            self.assertEqual(decision.result(timeout=5)["review"]["phase"], "browser_ceremony")
            self.assertEqual(replacement.result(timeout=5)["step"], "options")
            self.assertTrue(old_handle.closed)
            self.assertEqual(len(self.sockets), 2)
            self.assertEqual(self.inspect().operations[-1].state.outcome, "no_effect")

    def test_reload_does_not_clear_an_uncertain_approval_write(self):
        from branespace.data_layer.sqlite.governance.authorizations.ceremonies import (
            SQLiteAuthorizationCeremonyStore,
        )
        from branespace.kernel.ports.substrate.transactions import TransactionOutcomeUnknownError

        review = self.web()
        original = SQLiteAuthorizationCeremonyStore.decide

        def lost_acknowledgement(store, **values):
            original(store, **values)
            raise TransactionOutcomeUnknownError("fixture lost decision acknowledgement")

        with (
            patch.object(SQLiteAuthorizationCeremonyStore, "decide", lost_acknowledgement),
            patch("socket.getaddrinfo", side_effect=AssertionError("uncertain decision replayed")),
        ):
            with self.assertRaises(discovery_attempt.OAuthDiscoveryOutcomeUnknown):
                self.decide(self.proof(review["review"]))
            before = self.inspect()
            target = self.target | {"presenter": self.reloaded_presenter()}
            self.assertEqual(self.setup.inspect(**target)["step"], "idle")
            response = callback_client(self.endpoint, FakeAuthorityVerifier()).post(
                f"/api/v1/connections/{self.connection.connection_id}/oauth/prepare",
                headers={"Authorization": "Bearer fixture", "Origin": self.origin},
                json={
                    "presenter": target["presenter"],
                    "source_id": self.source.source_brane_id,
                    "expected_source_revision": self.source.revision,
                    "replace_existing": True,
                },
            )
            self.assertEqual(response.status_code, 503)
            self.assertEqual(self.inspect(), before)

    def test_reload_preserves_a_pending_callback_and_does_not_start_another_sign_in(self):
        review = self.web()
        vault = PendingVault()
        with (
            self.network(),
            patch.object(
                discovery_attempt, "OAuthPrivateVault", side_effect=lambda: OAuthPrivateVault(vault)
            ),
            patch.object(discovery_attempt.webbrowser, "open", return_value=True) as browser,
        ):
            ceremony = self.decide(self.proof(review["review"]))
            self.decide(self.proof(ceremony["review"]))
            before = self.inspect()
            self.assertEqual(before.operations[-1].state.stage, "pending_callback")
            material = dict(vault.values)
            target = self.target | {"presenter": self.reloaded_presenter()}
            self.assertEqual(self.setup.inspect(**target)["step"], "idle")
            response = callback_client(self.endpoint, FakeAuthorityVerifier()).post(
                f"/api/v1/connections/{self.connection.connection_id}/oauth/prepare",
                headers={"Authorization": "Bearer fixture", "Origin": self.origin},
                json={
                    "presenter": target["presenter"],
                    "source_id": self.source.source_brane_id,
                    "expected_source_revision": self.source.revision,
                    "replace_existing": True,
                },
            )
            self.assertEqual(response.status_code, 503)
            self.assertEqual(self.inspect(), before)
            self.assertEqual(vault.values, material)
            self.assertEqual(len(self.sockets), 2)
            browser.assert_called_once()

    def web(self, *, prepare_only=False):
        self.source, *_ = self.selected()
        self.origin = "http://127.0.0.1:8766"
        self.host_generation = str(uuid4())
        self.registry = InMemoryWebShellPresenterRegistry(
            host_generation_id=self.host_generation,
            shell_origin=self.origin,
            actor_id="local.node.operator",
            authority_scope=f"app_home:{self.home}",
        )
        self.addCleanup(self.registry.close)
        self.session = self.registry.redeem(
            bootstrap=WebShellPresenterBootstrap(handoff_code=self.registry.handoff_code),
            shell_origin=self.origin,
            actor_id="local.node.operator",
            authority_scope=f"app_home:{self.home}",
            host_generation_id=self.host_generation,
        )
        self.presenter_identity = {
            "presenter_session_id": self.session.presenter_session_id,
            "host_generation_id": self.host_generation,
        }
        self.endpoint = AppOAuthCallbackEndpoint(
            storage_provider=sqlite_storage_provider(self.home),
            app_home=self.home,
            plugin_source_roots=self.roots,
            mounted_runtime=self.commands._mounted,
            core_port=8765,
            presenter_registry=self.registry,
        )
        self.setup = self.endpoint._setup
        self.addCleanup(self.setup.close)
        self.target = {
            "connection_id": self.connection.connection_id,
            "presenter": self.presenter_identity,
            "shell_origin": self.origin,
        }
        self.options = self.setup.prepare(
            **self.target,
            source_id=self.source.source_brane_id,
            expected_source_revision=self.source.revision,
            replace_existing=False,
        )
        self.assertIsNone(self.inspect())
        OAuthSetupResponse.model_validate(self.options)
        if prepare_only:
            return self.options
        return self.setup.select(
            **self.target,
            request_id=self.options["request_id"],
            option_id=self.options["options"]["items"][0]["option_id"],
            allow_refresh=True,
        )

    def test_missing_registration_prepares_one_durable_review_without_network(self):
        source = self.commands.create(**self.body).source
        before = last_event_sequence(self.home)
        with (
            patch.object(self, "selected", return_value=(source,)),
            patch("socket.getaddrinfo", side_effect=AssertionError("setup performed DNS")),
        ):
            result = self.web(prepare_only=True)
            self.assertEqual(result["step"], "client_setup")
            self.assertEqual(result["client_setup"]["state"], "metadata_review")
            self.assertIsNotNone(result["request_id"])
            prepared_sequence = last_event_sequence(self.home)
            self.assertGreater(prepared_sequence, before)
            self.assertEqual(self.setup._handles, {})
            client = callback_client(self.endpoint, FakeAuthorityVerifier())
            prefix = f"/api/v1/connections/{self.connection.connection_id}/oauth"
            headers = {"Authorization": "Bearer fixture", "Origin": self.origin}
            body = {
                "presenter": self.presenter_identity,
                "source_id": source.source_brane_id,
                "expected_source_revision": source.revision,
                "replace_existing": False,
            }
            response = client.post(prefix + "/prepare", headers=headers, json=body)
            self.assertEqual(response.status_code, 200, response.text)
            self.assertEqual(response.json(), result)
            stale = client.post(
                prefix + "/prepare",
                headers=headers,
                json=body | {"expected_source_revision": source.revision + 1},
            )
            self.assertEqual(stale.status_code, 503)
            self.assertEqual(last_event_sequence(self.home), prepared_sequence)
            self.assertIsNone(self.inspect())

    def test_unselected_registration_requires_a_session_bound_http_choice_before_reviews(self):
        from branespace.app.services.governance.authorizations.registration.selections import (
            inspect_oauth_registration_selection,
        )

        _, source, registration, *_ = self.selection_setup()
        with (
            patch.object(self, "selected", return_value=(source,)),
            patch(
                "socket.getaddrinfo",
                side_effect=AssertionError("client selection performed DNS"),
            ),
        ):
            options = self.web(prepare_only=True)
            self.assertEqual(options["step"], "registration")
            self.assertIsNone(self.inspect())
            (item,) = options["registrations"]["items"]
            self.assertEqual(item["registration_id"], registration.payload["registration_id"])
            prepared = self.setup._handles[self.connection.connection_id].selection
            client = callback_client(self.endpoint, FakeAuthorityVerifier())
            prefix = f"/api/v1/connections/{self.connection.connection_id}/oauth"
            headers = {"Authorization": "Bearer fixture", "Origin": self.origin}
            body = {
                "presenter": self.presenter_identity,
                "request_id": options["request_id"],
                "option_id": item["option_id"],
                "allow_refresh": False,
            }
            rejected = client.post(
                prefix + "/select",
                headers=headers
                | {
                    "Origin": "http://127.0.0.1:9999",
                },
                json=body,
            )
            self.assertEqual(rejected.status_code, 401)
            self.assertFalse(prepared.closed)
            response = client.post(prefix + "/select", headers=headers, json=body)
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.json()["step"], "options")
            self.assertTrue(prepared.closed)
            # A dropped response may retrieve this same local result, never choose twice.
            again = client.post(prefix + "/select", headers=headers, json=body)
            self.assertEqual(again.json(), response.json())
            self.assertIsNone(self.inspect())
            fresh = prepared.owner.prepare(
                runtime_scope=self.setup._handles[
                    self.connection.connection_id
                ].attempt._runtime_scope,
                source_id=source.source_brane_id,
                expected_source_revision=source.revision,
                connection_id=self.connection.connection_id,
                presenter_session_id=self.session.presenter_session_id,
            )
            self.assertTrue(fresh.has_current_choice)
            choice = fresh.current
            self.assertEqual(choice.payload["revision"], 1)
            self.assertEqual(choice.payload["presenter_origin"], "local.http")
            self.assertEqual(
                choice.payload["presenter_session_id"], self.session.presenter_session_id
            )
            self.assertEqual(
                choice.payload["options_snapshot_id"], prepared.snapshot["snapshot_id"]
            )
            self.assertEqual(
                inspect_oauth_registration_selection(
                    storage_provider=sqlite_storage_provider(self.home),
                    home=self.home,
                    selection_id=choice.payload["selection_id"],
                ),
                choice,
            )

    def proof(self, review, **changes):
        unsigned = {
            **{k: v for k, v in review.items() if k not in ("display_text", "rendering_schema_id")},
            "schema_id": OAUTH_WEB_PROOF_SCHEMA_ID,
            "schema_version": 1,
            "host_generation_id": self.host_generation,
            "decision": "approve",
            "actor_id": self.session.actor_id,
            "authority_scope": self.session.authority_scope,
            "shell_origin": self.origin,
            "issued_at_epoch_ms": time.time_ns() // 1_000_000,
        } | changes
        key = base64.urlsafe_b64decode(self.session.presenter_session_key + "=")
        preimage = (OAUTH_WEB_PROOF_SCHEMA_ID + "\0").encode() + canonical_json_bytes(unsigned)
        return unsigned | {"mac": "hmac-sha256:" + hmac.digest(key, preimage, "sha256").hex()}

    def decide(self, proof):
        return self.setup.decide(
            connection_id=self.connection.connection_id,
            request_id=self.options["request_id"],
            proof=proof,
            shell_origin=self.origin,
        )

    def test_exact_two_signed_reviews_launch_once_and_callback_publishes_without_terminal_consent(
        self,
    ):
        review = self.web()
        self.assertEqual(self.setup.inspect(**self.target), review)
        self.assertEqual(self.inspect().approvals[-1].payload["state"], "prepared")
        first = self.proof(review["review"])
        client = callback_client(self.endpoint, FakeAuthorityVerifier())
        headers = {"Authorization": "Bearer fixture", "Origin": self.origin}
        prefix = f"/api/v1/connections/{self.connection.connection_id}/oauth"

        def submit(proof):
            response = client.post(
                prefix + "/decide",
                headers=headers,
                json={"request_id": self.options["request_id"], "proof": proof},
            )
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.headers["cache-control"], "no-store")
            return response.json()

        displayed = client.post(
            prefix + "/inspect", headers=headers, json={"presenter": self.presenter_identity}
        )
        self.assertEqual(displayed.status_code, 200)
        self.assertEqual(displayed.json(), review)
        vault, urls = PendingVault(), []
        waiting = threading.Event()
        original_owner = OAuthWriterOwner.__init__
        callbacks = []

        def acquire(owner, **values):
            if values.get("wait_seconds") == 5:
                waiting.set()
            original_owner(owner, **values)

        def launch(url, **_):
            urls.append(url)
            params = parse_qs(urlsplit(url).query)
            query = urlencode(
                {
                    "iss": "https://issuer.example",
                    "state": params["state"][0],
                    "code": "synthetic-web-code",
                }
            )
            callbacks.append(executor.submit(client.get, "/api/v1/oauth/callback?" + query))
            self.assertTrue(waiting.wait(3), "callback did not reach the cooperative owner")
            return True

        with (
            ThreadPoolExecutor(max_workers=1) as executor,
            patch.object(OAuthWriterOwner, "__init__", acquire),
            self.network(
                (
                    *self.documents(),
                    {
                        "access_token": "synthetic-web-token",
                        "refresh_token": "synthetic-web-refresh",
                        "token_type": "Bearer",
                        "expires_in": 3600,
                    },
                )
            ),
            patch.object(
                discovery_attempt, "OAuthPrivateVault", side_effect=lambda: OAuthPrivateVault(vault)
            ),
            patch.object(
                callback_attempt, "OAuthPrivateVault", side_effect=lambda: OAuthPrivateVault(vault)
            ),
            patch.object(
                token_attempt,
                "OAuthCredentialVault",
                side_effect=lambda: OAuthCredentialVault(vault),
            ),
            patch.object(
                discovery_attempt.webbrowser,
                "open",
                side_effect=launch,
            ),
            patch.object(
                discovery_attempt, "review_oauth_metadata_discovery", side_effect=AssertionError
            ),
            patch.object(discovery_attempt, "review_oauth_ceremony", side_effect=AssertionError),
        ):
            second = submit(first)
            self.assertEqual(second["review"]["phase"], "browser_ceremony")
            self.assertEqual(self.setup.inspect(**self.target), second)
            self.assertEqual(len(self.sockets), 2)
            self.assertEqual(vault.values, {})
            self.assertEqual(urls, [])
            with self.assertRaises(WebShellPresenterProofRejectedError):
                self.decide(first)
            self.assertEqual(len(self.sockets), 2)
            done = submit(self.proof(second["review"]))
            self.assertEqual(done["step"], "idle")
            self.assertEqual(len(urls), 1)
            snapshot = self.inspect()
            self.assertTrue(all(a.payload["presenter_proof_digest"] for a in snapshot.approvals))
            callback = callbacks[0].result(timeout=15)
            self.assertEqual(callback.status_code, 200)
            self.assertEqual(self.inspect().lifecycle.state, "ready")
            self.assertEqual(len(self.sockets), 3)

    def test_valid_macs_cannot_change_phase_review_origin_actor_options_or_nonce_and_denial_has_no_dns(
        self,
    ):
        view = self.web()
        review = view["review"]
        with patch("socket.getaddrinfo", side_effect=AssertionError) as dns:
            for field, value in (
                ("phase", "browser_ceremony"),
                ("approval_id", str(uuid4())),
                ("challenge_id", str(uuid4())),
                ("approval_record_digest", "sha256:" + "1" * 64),
                ("options_snapshot_digest", "sha256:" + "1" * 64),
                ("presenter_session_id", str(uuid4())),
                ("host_generation_id", str(uuid4())),
                ("nonce", "1" * 64),
                ("actor_id", "different.actor"),
                ("authority_scope", "app_home:/tmp/other"),
                ("shell_origin", "http://localhost:8766"),
                ("issued_at_epoch_ms", review["expires_at_epoch_ms"] - 1),
            ):
                with (
                    self.subTest(field=field),
                    self.assertRaises(WebShellPresenterProofRejectedError),
                ):
                    self.decide(self.proof(review, **{field: value}))
            with self.assertRaises(ValueError):
                OAuthWebPresenterProof({"decision": True})
            exact = self.proof(review)
            with self.assertRaises(WebShellPresenterProofRejectedError):
                self.decide(exact | {"mac": "hmac-sha256:" + "0" * 64})
            self.assertEqual(self.setup.inspect(**self.target), view)
            self.assertEqual(self.inspect().approvals[-1].payload["state"], "prepared")
            self.decide(self.proof(review, decision="deny"))
            self.assertEqual(self.inspect().approvals[-1].payload["state"], "denied")
            self.assertEqual(self.inspect().lifecycle.state, "absent")
            dns.assert_not_called()

    def test_failed_approval_cas_never_restores_the_verified_nonce_or_dispatches(self):
        from branespace.data_layer.sqlite.governance.authorizations.ceremonies import (
            SQLiteAuthorizationCeremonyStore,
        )

        view = self.web()
        before = self.inspect()
        proof = self.proof(view["review"])
        with (
            patch.object(
                SQLiteAuthorizationCeremonyStore,
                "decide",
                side_effect=RuntimeError("fixture CAS failed"),
            ),
            patch("socket.getaddrinfo", side_effect=AssertionError) as dns,
        ):
            with self.assertRaises(RuntimeError):
                self.decide(proof)
            self.assertEqual(self.inspect(), before)
            with self.assertRaises(WebShellPresenterProofRejectedError):
                self.decide(proof)
            dns.assert_not_called()
        self.setup.close()
        self.assertEqual(self.inspect(), before)


class OAuthSetupLifespanTests(unittest.IsolatedAsyncioTestCase):
    async def test_handles_close_once_before_presenter_and_runtime_teardown(self):
        from branespace.app.server.application.lifespan import AppServerLifespan
        from tests.system.computer.executions import lifespan_fixtures as fixture

        events = []
        lifespan = AppServerLifespan(
            mounted_runtime=fixture._LifecycleRuntime(events),
            memory_wake_worker=None,
            computer_executions=fixture._LifecycleComputerExecution(events),
            web_shell_presenter_registry=fixture._LifecyclePresenterRegistry(events),
            oauth_setup_close=lambda: events.append("oauth.close"),
        )
        await lifespan.start()
        await lifespan.stop()
        await lifespan.stop()
        self.assertEqual(events.count("oauth.close"), 1)
        self.assertLess(events.index("oauth.close"), events.index("presenter.close"))
        self.assertLess(events.index("oauth.close"), events.index("runtime.stop"))
