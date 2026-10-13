"""Reviewed client setup through HTTP with either selected native Core store."""

import json
import os
import unittest
from contextlib import contextmanager
from dataclasses import replace
from unittest.mock import patch
from uuid import uuid4

from branespace.app.runtime.oauth.client_setup_http import OAuthClientRegistrationTransport
from branespace.app.runtime.oauth.discovery_http import _ProbeTransport
from branespace.app.runtime.oauth.metadata_http import OAuthMetadataHttpTransport
from branespace.app.server.features.governance.connections.oauth import AppOAuthCallbackEndpoint
from branespace.app.services.governance.local_access.web_shell_presenter import (
    InMemoryWebShellPresenterRegistry,
    WebShellPresenterBootstrap,
)
from branespace.kernel.ports.substrate.transactions import (
    TransactionCommitOutcomeUnknownError,
    TransactionScopeError,
)
from branespace.plugin_api.contracts.connection_authorization_oauth_v1._authorization.client_setup import (
    SETUP_EVENT,
    SETUP_SOURCE,
)
from branespace.plugin_api.contracts.connection_authorization_oauth_v1._journals.registration_events import (
    REGISTRATION_PUBLISHED_EVENT,
)
from tests.integration.extensions.authorization.lifecycle.test_http_callback import callback_client
from tests.integration.extensions.authorization.registration_storage.fixture import storage
from tests.integration.extensions.authorization.registration_storage.selection_fixture import (
    SelectionFixture,
)
from tests.integration.extensions.authorization.registration_storage.test_callback_recovery import (
    CallbackRecoveryFixture,
)
from tests.integration.extensions.authorization.registration_storage.test_discovery_writer import (
    DiscoveryWriterContract,
)
from tests.support.http.fakes import FakeAuthorityVerifier

from . import test_client_setup as existing


class SelectedClientSetupContract(SelectionFixture):
    proof = existing.OAuthClientSetupTests.proof
    metadata = staticmethod(existing.OAuthClientSetupTests.metadata)
    complete_sign_in = existing.OAuthClientSetupTests.complete_sign_in
    network = CallbackRecoveryFixture.network
    documents = CallbackRecoveryFixture.documents
    remount = CallbackRecoveryFixture.remount
    inspect = DiscoveryWriterContract.inspect

    def arrange(self):
        self.home = self.home.resolve()
        SelectionFixture.arrange(self)
        _, self.custom_query, _ = self.custom()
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
        self.presenter = {
            "presenter_session_id": self.session.presenter_session_id,
            "host_generation_id": self.host_generation,
        }
        self.target = {
            "connection_id": self.connection.connection_id,
            "presenter": self.presenter,
            "shell_origin": self.origin,
        }
        self.headers = {"Authorization": "Bearer fixture", "Origin": self.origin}
        self.prefix = f"/api/v1/connections/{self.connection.connection_id}/oauth/"
        self.registration_calls = []
        self.open_endpoint()

        def probe(transport):
            transport._require_dispatch()
            return 401, b"", None

        self.enterContext(patch.object(_ProbeTransport, "probe_once", probe))
        self.enterContext(
            patch.object(
                OAuthClientRegistrationTransport,
                "post_once",
                lambda transport, body: self.registration_response(transport, body),
            )
        )

    def open_endpoint(self):
        self.endpoint = AppOAuthCallbackEndpoint(
            storage_provider=self.reopen(),
            app_home=self.home,
            plugin_source_roots=self.roots,
            mounted_runtime=self.mounted,
            core_port=8765,
            presenter_registry=self.registry,
        )
        self.addCleanup(self.endpoint.close)
        self.setup = self.endpoint._setup
        self.client = callback_client(self.endpoint, FakeAuthorityVerifier())
        self.addCleanup(self.client.close)

    def registration_response(self, transport, body):
        transport._require_dispatch()
        sent = json.loads(body)
        self.registration_calls.append(sent)
        return 201, json.dumps({**sent, "client_id": "selected-public-client"}).encode()

    def post(self, action, values):
        response = self.client.post(self.prefix + action, headers=self.headers, json=values)
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.headers["cache-control"], "no-store")
        return response.json()

    def prepare(self):
        return self.post(
            "prepare", self.custom_query | {"presenter": self.presenter, "replace_existing": False}
        )

    def decide(self, view, decision="approve"):
        return self.post(
            "decide", {"request_id": view["request_id"], "proof": self.proof(view, decision)}
        )

    def review(self, *, method="dynamic"):
        initial = self.prepare()
        self.assertEqual(initial["client_setup"]["state"], "metadata_review")
        with patch.object(OAuthMetadataHttpTransport, "get_once", self.metadata):
            configured = self.decide(initial)
        self.assertEqual(configured["client_setup"]["state"], "client_configuration", configured)
        return self.post(
            "select",
            {
                "presenter": self.presenter,
                "request_id": configured["request_id"],
                "option_id": configured["request_id"],
                "allow_refresh": False,
                "client_setup_input": {
                    "method": method,
                    "client_id": "selected-manual-client" if method == "manual" else None,
                    "metadata_uri": "https://branespace.ai/oauth/client-metadata.json",
                    "scopes": [],
                },
            },
        )

    def record(self, operation_id):
        with self.reopen().session(readonly=True) as session, session.read_snapshot():
            return session.client_setups.get(operation_id)

    def registration_events(self):
        with self.reopen().session(readonly=True) as session, session.read_snapshot():
            return session.events.list_events_by_type(event_types=(REGISTRATION_PUBLISHED_EVENT,))

    @contextmanager
    def publication_fault(self, predicate, *, after_commit):
        provider_type = type(self.provider)
        original_session = provider_type.session

        @contextmanager
        def open_faulted(provider, **arguments):
            with original_session(provider, **arguments) as session:
                if arguments.get("readonly"):
                    yield session
                    return
                publish = session.client_setups.publish
                transaction = session.transaction
                matched = False

                def interrupted(scope, expected, value):
                    nonlocal matched
                    result = publish(scope, expected, value)
                    if predicate(value):
                        matched = True
                        if not after_commit:
                            raise RuntimeError("synthetic interrupted publication")
                    return result

                @contextmanager
                def commit():
                    with transaction() as scope:
                        yield scope
                    if matched:
                        raise TransactionCommitOutcomeUnknownError("synthetic lost acknowledgement")

                with (
                    patch.object(session.client_setups, "publish", interrupted),
                    patch.object(session, "transaction", commit),
                ):
                    yield session

        with patch.object(provider_type, "session", open_faulted):
            yield

    def test_reviewed_http_registration_is_atomic_reusable_and_survives_reopen(self):
        review = self.review()
        ready = self.decide(review)
        self.assertEqual(ready["client_setup"]["state"], "ready", ready)
        self.assertEqual(self.decide(review), ready)
        self.assertEqual(len(self.registration_calls), 1)

        record = self.record(ready["request_id"])
        with self.reopen().session(readonly=True) as session, session.read_snapshot():
            registration = session.registration_store(
                require_origin_current=lambda *_: self.fail("inspection attempted admission")
            ).get_registration(record.payload["registration_id"])
        self.assertEqual(registration.payload["client_id"], "selected-public-client")
        self.endpoint.close()
        self.client.close()
        self.remount()
        self.open_endpoint()
        self.assertEqual(self.record(ready["request_id"]), record)
        next_step = self.prepare()
        self.assertEqual(next_step["step"], "registration")
        self.complete_sign_in(next_step, client_id="selected-public-client")
        self.assertEqual(len(self.registration_calls), 1)

    def test_manual_client_uses_the_same_reviews_without_registration_post(self):
        ready = self.decide(self.review(method="manual"))
        self.assertEqual(ready["client_setup"]["state"], "ready")
        self.assertEqual(self.registration_calls, [])
        self.assertEqual(self.prepare()["step"], "registration")

    def test_registration_and_ready_roll_back_together_without_replaying_the_effect(self):
        review = self.review()
        before = self.registration_events()
        with self.publication_fault(lambda v: v.payload["state"] == "ready", after_commit=False):
            result = self.decide(review)
        self.assertEqual(result["client_setup"]["state"], "outcome_unknown")
        self.assertEqual(self.registration_events(), before)
        self.assertIsNone(self.record(review["request_id"]).payload["registration_id"])
        self.assertEqual(self.decide(review), result)
        self.assertEqual(len(self.registration_calls), 1)

    def test_lost_ready_acknowledgement_reads_the_atomic_committed_result(self):
        review = self.review()
        before = self.registration_events()
        with self.publication_fault(lambda v: v.payload["state"] == "ready", after_commit=True):
            ready = self.decide(review)
        self.assertEqual(ready["client_setup"]["state"], "ready")
        self.assertEqual(len(self.registration_events()), len(before) + 1)
        self.assertEqual(self.decide(review), ready)
        self.assertEqual(len(self.registration_calls), 1)

    def test_lost_dispatch_acknowledgement_prevents_registration_post_and_replay(self):
        review = self.review()
        before = self.registration_events()

        def registration_dispatch(value):
            return value.payload["state"] == "registering" and any(
                e["role"] == "registration" and e["state"] == "dispatched"
                for e in value.payload["effects"]
            )

        with self.publication_fault(registration_dispatch, after_commit=True):
            result = self.decide(review)
        self.assertEqual(result["client_setup"]["state"], "outcome_unknown")
        self.assertEqual(self.registration_events(), before)
        self.assertEqual(self.decide(review), result)
        self.assertEqual(self.registration_calls, [])

    def test_lost_remote_response_stays_unknown_after_a_new_endpoint(self):
        review = self.review()

        def lost(transport, body):
            self.registration_response(transport, body)
            raise TimeoutError("synthetic registration response lost")

        with patch.object(OAuthClientRegistrationTransport, "post_once", lost):
            result = self.decide(review)
        self.assertEqual(result["client_setup"]["state"], "outcome_unknown")
        self.endpoint.close()
        self.client.close()
        self.open_endpoint()
        self.assertEqual(self.post("inspect", {"presenter": self.presenter}), result)
        self.assertEqual(self.prepare(), result)
        self.assertEqual(len(self.registration_calls), 1)

    def test_foreign_published_history_cannot_read_a_saved_review(self):
        self.prepare()
        runtime = self.mounted.loading_result
        metadata = runtime._publication_metadata
        foreign = replace(
            metadata.history,
            identity=replace(metadata.history.identity, store_id=str(uuid4())),
        )
        replacement = replace(runtime, _publication_metadata=replace(metadata, history=foreign))
        before = self.registration_events()
        with patch.object(self.mounted, "loading_result_for_host", return_value=replacement):
            response = self.client.post(
                self.prefix + "inspect", headers=self.headers, json={"presenter": self.presenter}
            )
        self.assertEqual(response.status_code, 503)
        self.assertEqual(self.registration_events(), before)
        self.assertEqual(self.registration_calls, [])

    def test_native_journal_rejects_duplicate_canonical_revision(self):
        view = self.prepare()
        record = self.record(view["request_id"])
        with self.reopen().session() as session, session.transaction():
            session.events.append(
                event_type=SETUP_EVENT,
                actor_id="local.node.operator",
                source=SETUP_SOURCE,
                payload={"record": record.payload, "record_digest": record.digest},
            )
        response = self.client.post(
            self.prefix + "inspect", headers=self.headers, json={"presenter": self.presenter}
        )
        self.assertEqual(response.status_code, 503)
        self.assertEqual(self.registration_calls, [])

    def test_native_setup_participant_cannot_join_a_different_session(self):
        with self.reopen().session() as first, self.reopen().session() as second:
            first.client_setups = second.client_setups
            with self.assertRaises(TransactionScopeError), first.transaction():
                self.fail("foreign writer admitted")
            with self.assertRaises(TransactionScopeError), first.read_snapshot():
                self.fail("foreign reader admitted")


class SQLiteSelectedClientSetupTests(SelectedClientSetupContract, unittest.TestCase):
    setUp = SelectionFixture.sqlite_setup
    reopen = storage.SQLiteConversationStorageTests.reopen


@unittest.skipUnless(
    os.environ.get("BRANESPACE_TEST_POSTGRES_ENV"), "disposable PostgreSQL required"
)
class PostgreSQLSelectedClientSetupTests(SelectedClientSetupContract, unittest.TestCase):
    setUp = SelectionFixture.postgres_setup
    reopen = storage.PostgreSQLConversationStorageTests.reopen
