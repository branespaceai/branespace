"""Real activated registration flow, with only the external HTTPS wire substituted."""

import base64
import hmac
import json
import time
import unittest
from dataclasses import replace
from unittest.mock import patch
from urllib.parse import parse_qs, urlencode, urlsplit
from uuid import uuid4

from branespace.app.runtime.oauth.client_setup_http import (
    OAuthClientRegistrationTransport,
)
from branespace.app.runtime.oauth.discovery_http import _ProbeTransport
from branespace.app.runtime.oauth.metadata_http import OAuthMetadataHttpTransport
from branespace.app.server.features.governance.connections.oauth import AppOAuthCallbackEndpoint
from branespace.app.services.extensions.runtime.facets.authorization_metadata import (
    AuthorizationMetadataRuntimeFacet,
)
from branespace.app.services.governance.authorizations.ceremony import callback as callback_attempt
from branespace.app.services.governance.authorizations.ceremony import (
    discovery as discovery_attempt,
)
from branespace.app.services.governance.authorizations.ceremony import exchange as token_attempt
from branespace.app.services.governance.authorizations.custody.credentials import (
    OAuthCredentialVault,
)
from branespace.app.services.governance.authorizations.custody.pending import OAuthPrivateVault
from branespace.app.services.governance.authorizations.registration.adapters import (
    adapter_release,
    client_adapter_option,
)
from branespace.app.services.governance.authorizations.registration.clients import (
    inspect_oauth_client_registration,
)
from branespace.app.services.governance.connections import update_connection
from branespace.app.services.governance.local_access.web_shell_presenter import (
    WebShellPresenterProofRejectedError,
)
from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes
from branespace.plugin_api.contracts.connection_authorization_oauth_v1._authorization.client_setup import (
    SETUP_PROOF,
)
from tests.integration.extensions.authorization.discovery.test_discovery_attempt import (
    OAuthDiscoveryScenario,
    PendingVault,
)
from tests.integration.extensions.authorization.lifecycle.test_http_callback import callback_client
from tests.support.connections.fixtures import last_event_sequence
from tests.support.connections.sqlite_contention import held_read_snapshot
from tests.support.http.fakes import FakeAuthorityVerifier
from tests.support.substrate.home import sqlite_storage_provider

from . import test_web_setup as web_fixture


class OAuthClientSetupTests(OAuthDiscoveryScenario, unittest.TestCase):
    web = web_fixture.OAuthWebSetupTests.web

    def setUp(self):
        super().setUp()

        def probe(transport):
            transport._require_dispatch()
            return 401, b"", None

        self.enterContext(patch.object(_ProbeTransport, "probe_once", probe))

    def test_saved_setup_inspection_does_not_acquire_a_writer_lock(self):
        view = self.prepare()
        with (
            held_read_snapshot(self.home),
            patch("branespace.data_layer.sqlite.database.manager.DATABASE_BUSY_TIMEOUT_MS", 50),
        ):
            saved = self.setup._client_setup.inspect(self.connection.connection_id)
            self.assertEqual(saved.payload["id"], view["request_id"])
            self.assertEqual(saved.payload["state"], "metadata_review")

    def configure_dynamic(
        self, view, *, method="dynamic", client_id=None, scopes=(), adapter_digest=None
    ):
        self.assertEqual(view["client_setup"]["state"], "client_configuration", view)
        return self.setup.select(
            **self.target,
            request_id=view["request_id"],
            option_id=view["request_id"],
            allow_refresh=False,
            client_setup_input={
                "method": method,
                "client_id": client_id,
                "metadata_uri": "https://branespace.ai/oauth/client-metadata.json",
                "scopes": list(scopes),
                **({"adapter_release": adapter_digest} if adapter_digest is not None else {}),
            },
        )

    def prepare(self):
        source = self.commands.create(**self.body).source
        with patch.object(self, "selected", return_value=(source,)):
            result = self.web(prepare_only=True)
        self.assertEqual(result["step"], "client_setup")
        self.assertEqual(result["client_setup"]["state"], "metadata_review")
        return result

    def proof(self, view, decision="approve"):
        v = view["client_setup"]
        unsigned = {
            k: v[k]
            for k in (
                "operation_id",
                "record_digest",
                "rendering_digest",
                "presenter_session_id",
                "host_generation_id",
                "nonce",
                "expires_at_epoch_ms",
            )
        }
        unsigned |= {
            "schema_id": SETUP_PROOF,
            "decision": decision,
            "shell_origin": self.origin,
            "issued_at_epoch_ms": time.time_ns() // 1_000_000,
        }
        key = base64.urlsafe_b64decode(self.session.presenter_session_key + "=")
        return unsigned | {
            "mac": "hmac-sha256:"
            + hmac.digest(
                key, (SETUP_PROOF + "\0").encode() + canonical_json_bytes(unsigned), "sha256"
            ).hex()
        }

    def decide(self, view, decision="approve"):
        return self.setup.decide(
            connection_id=self.connection.connection_id,
            request_id=view["request_id"],
            proof=self.proof(view, decision),
            shell_origin=self.origin,
        )

    @staticmethod
    def metadata(transport):
        if "oauth-protected-resource" in transport._uri:
            value = {
                "resource": "https://mcp.example/mcp",
                "authorization_servers": ["https://issuer.example"],
            }
        else:
            value = {
                "issuer": "https://issuer.example",
                "authorization_endpoint": "https://issuer.example/authorize",
                "token_endpoint": "https://issuer.example/token",
                "registration_endpoint": "https://issuer.example/register",
                "response_types_supported": ["code"],
                "grant_types_supported": ["authorization_code", "refresh_token"],
                "code_challenge_methods_supported": ["S256"],
                "token_endpoint_auth_methods_supported": ["none"],
                "authorization_response_iss_parameter_supported": True,
            }
        transport._require_dispatch()
        return 200, json.dumps(value).encode()

    def test_two_reviews_register_once_and_publish_existing_registration_contract(self):
        self._register_client_and_sign_in()

    def test_registration_validates_both_documents_before_one_post(self):
        facet = self.runtime.authorization_metadata_adapters[0]
        option = client_adapter_option(facet)
        initial = self.prepare()
        with patch.object(OAuthMetadataHttpTransport, "get_once", self.metadata):
            configuration = self.decide(initial)
        self.assertEqual(configuration["client_setup"]["configuration"]["adapters"], [option])
        with self.assertRaises(ValueError):
            self.configure_dynamic(configuration, adapter_digest="sha256:" + "0" * 64)
        review = self.configure_dynamic(configuration, adapter_digest=option["release_digest"])
        self.assertIn(option["adapter_id"], review["client_setup"]["display_text"])
        payload = self.setup._client_setup.inspect(self.connection.connection_id).payload
        self.assertEqual(payload["selection"]["adapter"], adapter_release(facet))
        calls = []
        normalize = facet._normalizer

        def validate(request):
            document = request.payload["document"]
            calls.append(document["metadata_role"])
            if document["metadata_role"] == "authorization_server":
                self.assertEqual(
                    document["public_document"]["registration_endpoint"],
                    "https://issuer.example/register",
                )
            return normalize(request)

        def post(transport, body):
            transport._require_dispatch()
            calls.append("registration")
            return 201, json.dumps({**json.loads(body), "client_id": "local-fixture"}).encode()

        with (
            patch.object(AuthorizationMetadataRuntimeFacet, "_normalizer", staticmethod(validate)),
            patch.object(OAuthClientRegistrationTransport, "post_once", post),
        ):
            result = self.decide(review)
            self.assertEqual(result["client_setup"]["state"], "ready", result)
            self.assertEqual(self.decide(review), result)
        self.assertEqual(calls, ["protected_resource", "authorization_server", "registration"])

    def test_registration_declined_by_selected_adapter_never_posts(self):
        initial = self.prepare()
        with patch.object(OAuthMetadataHttpTransport, "get_once", self.metadata):
            review = self.configure_dynamic(self.decide(initial))
        normalize = self.runtime.authorization_metadata_adapters[0]._normalizer
        seen = []

        def require_endpoint(request):
            document = request.payload["document"]
            seen.append(document["metadata_role"])
            if document["metadata_role"] == "authorization_server" and (
                document["public_document"].get("registration_endpoint")
                != "https://issuer.example/registered-clients"
            ):
                raise ValueError("fixture_registration_endpoint_mismatch")
            return normalize(request)

        with (
            patch.object(
                AuthorizationMetadataRuntimeFacet, "_normalizer", staticmethod(require_endpoint)
            ),
            patch.object(OAuthClientRegistrationTransport, "post_once") as post,
        ):
            failed = self.decide(review)
            self.assertEqual(failed["client_setup"]["state"], "failed_no_effect", failed)
            self.assertEqual(self.decide(review), failed)
            post.assert_not_called()
        self.assertEqual(seen, ["protected_resource", "authorization_server"])
        current = self.setup._client_setup.inspect(self.connection.connection_id)
        self.assertEqual([e["role"] for e in current.payload["effects"]], seen)
        self.assertIsNone(current.payload["registration_id"])

    def test_changed_adapter_artifact_invalidates_review_before_registration(self):
        initial = self.prepare()
        with patch.object(OAuthMetadataHttpTransport, "get_once", self.metadata):
            review = self.configure_dynamic(self.decide(initial))
        facet = self.runtime.authorization_metadata_adapters[0]
        changed = replace(facet, runtime_artifact_revision="sha256:" + "a" * 64)
        runtime = replace(self.runtime, authorization_metadata_adapters=(changed,))
        with (
            patch.object(self.setup._client_setup, "_runtime", return_value=runtime),
            patch.object(OAuthClientRegistrationTransport, "post_once") as post,
        ):
            with self.assertRaises(ValueError):
                self.decide(review)
            recovered = self.setup.inspect(**self.target)
            self.assertEqual(recovered["client_setup"]["state"], "failed_no_effect", recovered)
            post.assert_not_called()

    def test_historical_unbound_registration_review_is_readable_and_cannot_post(self):
        initial = self.prepare()
        with patch.object(OAuthMetadataHttpTransport, "get_once", self.metadata):
            self.decide(initial)
        commands = self.setup._client_setup
        current = commands.inspect(self.connection.connection_id)
        old = current.transition(
            "registration_review",
            selection={**current.payload["selection"], "method": "dynamic", "scopes": []},
            nonce="d" * 64,
        )
        commands._writer(lambda storage, scope, store: store.publish(scope, current, old))
        self.assertEqual(commands.inspect(self.connection.connection_id), old)
        with patch.object(OAuthClientRegistrationTransport, "post_once") as post:
            old_review = self.setup._client_view(old)
            with self.assertRaisesRegex(ValueError, "client_setup_adapter_required"):
                self.decide(old_review)
            recovered = self.setup.inspect(**self.target)
            self.assertEqual(recovered["client_setup"]["state"], "failed_no_effect", recovered)
            post.assert_not_called()

    def test_no_current_adapter_leaves_supplied_client_setup_available(self):
        initial = self.prepare()
        runtime = replace(self.runtime, authorization_metadata_adapters=())
        with (
            patch.object(self.setup._client_setup, "_runtime", return_value=runtime),
            patch.object(OAuthMetadataHttpTransport, "get_once", self.metadata),
            patch.object(OAuthClientRegistrationTransport, "post_once") as post,
        ):
            configuration = self.decide(initial)
            choices = configuration["client_setup"]["configuration"]
            self.assertEqual(choices["adapters"], [])
            self.assertEqual(choices["methods"], ["manual"])
            with self.assertRaisesRegex(ValueError, "client_setup_adapter_required"):
                self.configure_dynamic(configuration)
            review = self.configure_dynamic(configuration, method="manual", client_id="supplied-id")
            result = self.decide(review)
            self.assertEqual(result["client_setup"]["state"], "ready", result)
            post.assert_not_called()

    def _register_client_and_sign_in(self):
        initial = self.prepare()
        with patch.object(OAuthMetadataHttpTransport, "get_once", self.metadata):
            review = self.configure_dynamic(self.decide(initial))
        self.assertEqual(review["client_setup"]["state"], "registration_review", review)
        calls = []

        def post(transport, body):
            transport._require_dispatch()
            sent = json.loads(body)
            calls.append(sent)
            self.assertEqual(sent["redirect_uris"], ["http://127.0.0.1:8765/api/v1/oauth/callback"])
            self.assertEqual(sent["token_endpoint_auth_method"], "none")
            self.assertNotIn("scope", sent)
            return 201, json.dumps({**sent, "client_id": "disposable-public-client"}).encode()

        with patch.object(OAuthClientRegistrationTransport, "post_once", post):
            ready = self.decide(review)
            again = self.decide(review)
        self.assertEqual(ready["client_setup"]["state"], "ready", ready)
        self.assertEqual(again, ready)
        self.assertEqual(len(calls), 1)
        current = self.setup._client_setup.inspect(self.connection.connection_id)
        registered = inspect_oauth_client_registration(
            storage_provider=sqlite_storage_provider(self.home),
            home=self.home,
            registration_id=current.payload["registration_id"],
        )
        self.assertEqual(registered.payload["client_id"], "disposable-public-client")
        self.assertEqual(tuple(registered.payload["default_scopes"]), ())
        self.assertEqual(
            registered.payload["origin"]["command_operation_id"], current.payload["id"]
        )
        next_step = self.setup.prepare(
            **self.target,
            source_id=self.source.source_brane_id,
            expected_source_revision=self.source.revision,
            replace_existing=False,
        )
        self.assertEqual(next_step["step"], "registration")
        self.assertIsNone(self.inspect())
        self.complete_sign_in(next_step, client_setup_id=ready["client_setup"]["operation_id"])

    def test_changed_source_after_sign_in_and_restart_offers_fresh_client_review(self):
        self._register_client_and_sign_in()
        authorization = self.inspect()
        old_setup = self.setup._client_setup.inspect(self.connection.connection_id)
        old_registration = inspect_oauth_client_registration(
            storage_provider=sqlite_storage_provider(self.home),
            home=self.home,
            registration_id=old_setup.payload["registration_id"],
        )
        update_connection(
            storage_provider=sqlite_storage_provider(self.home),
            home=self.home,
            plugin_source_roots=self.roots,
            connection_id=self.connection.connection_id,
            display_name="Renamed connection",
            settings=self.connection.settings,
            secret_refs=self.connection.secret_refs,
            command_origin="local.cli",
        )
        source = self.commands.update(
            **(
                self.body
                | {
                    "source_brane_id": self.source.source_brane_id,
                    "expected_revision": self.source.revision,
                    "public_name": "Renamed source",
                    "idempotency_key": str(uuid4()),
                }
            )
        ).source
        self.endpoint.close()
        endpoint = AppOAuthCallbackEndpoint(
            storage_provider=sqlite_storage_provider(self.home),
            app_home=self.home,
            plugin_source_roots=self.roots,
            mounted_runtime=self.commands._mounted,
            core_port=8765,
            presenter_registry=self.registry,
        )
        self.addCleanup(endpoint.close)
        client = callback_client(endpoint, FakeAuthorityVerifier())
        self.addCleanup(client.close)
        with patch("socket.getaddrinfo", side_effect=AssertionError("prepare used network")):
            response = client.post(
                f"/api/v1/connections/{self.connection.connection_id}/oauth/prepare",
                headers={"Authorization": "Bearer fixture", "Origin": self.origin},
                json={
                    "presenter": self.presenter_identity,
                    "source_id": source.source_brane_id,
                    "expected_source_revision": source.revision,
                    "replace_existing": True,
                },
            )
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()["step"], "client_setup")
        self.assertEqual(response.json()["client_setup"]["state"], "metadata_review")
        current = endpoint._setup._client_setup.inspect(self.connection.connection_id)
        self.assertNotEqual(current.payload["id"], old_setup.payload["id"])
        self.assertEqual(current.payload["parents"]["source_revision"], source.revision)
        self.assertEqual(current.payload["effects"], ())
        self.assertIsNone(current.payload["registration_id"])
        self.assertEqual(self.inspect(), authorization)
        self.assertEqual(
            inspect_oauth_client_registration(
                storage_provider=sqlite_storage_provider(self.home),
                home=self.home,
                registration_id=old_setup.payload["registration_id"],
            ),
            old_registration,
        )

    def test_metadata_document_oidc_discovery_and_optional_issuer_reach_ready(self):
        initial = self.prepare()
        client_id = "https://branespace.ai/oauth/client-metadata.json"
        resource, server = self.documents()
        resource["authorization_servers"] = [server["issuer"]]
        resource["scopes_supported"] = ["account:read", "user:read"]
        server["scopes_supported"] = ["account:read", "offline_access", "user:read"]
        server.pop("authorization_response_iss_parameter_supported")
        server["client_id_metadata_document_supported"] = True
        reads = []

        def metadata(transport):
            transport._require_dispatch()
            reads.append(transport._uri)
            if transport._uri == client_id:
                document = {
                    "client_id": client_id,
                    "client_name": "Branespace",
                    "application_type": "native",
                    "token_endpoint_auth_method": "none",
                    "redirect_uris": ["http://127.0.0.1:8774/api/v1/oauth/callback"],
                }
            elif "oauth-protected-resource" in transport._uri:
                document = resource
            elif "oauth-authorization-server" in transport._uri:
                return 404, b""
            else:
                document = server
            return 200, json.dumps(document).encode()

        with (
            patch.object(OAuthMetadataHttpTransport, "get_once", metadata),
            patch.object(
                OAuthClientRegistrationTransport, "post_once", side_effect=AssertionError("no DCR")
            ),
        ):
            configured = self.decide(initial)
            self.assertEqual(
                configured["client_setup"]["configuration"]["scopes"], ["account:read", "user:read"]
            )
            self.assertEqual(
                configured["client_setup"]["configuration"]["methods"],
                ["metadata_document", "manual"],
            )
            ready = self.decide(self.configure_dynamic(configured, method="metadata_document"))
        self.assertEqual(ready["client_setup"]["state"], "ready", ready)
        self.assertIn("https://issuer.example/.well-known/openid-configuration", reads)
        self.assertIn(client_id, reads)
        next_step = self.setup.prepare(
            **self.target,
            source_id=self.source.source_brane_id,
            expected_source_revision=self.source.revision,
            replace_existing=False,
        )
        changed = self.setup.select(
            **self.target,
            request_id=next_step["request_id"],
            option_id=next_step["registrations"]["items"][0]["option_id"],
            allow_refresh=False,
            expected_client_setup_id=str(uuid4()),
        )
        self.assertEqual(changed["step"], "registration")
        self.assertEqual(changed["request_id"], next_step["request_id"])
        self.complete_sign_in(
            next_step,
            client_setup_id=ready["client_setup"]["operation_id"],
            client_id=client_id,
            documents=(resource, server),
            include_issuer=False,
            oidc_only=True,
            token_scope="account:read extra:read offline_access user:read",
        )

    def test_replacing_rejected_named_scopes_requires_fresh_sign_in_and_accepts_provider_choice(
        self,
    ):
        from branespace.app.services.governance.authorizations.lifecycle.commands import (
            authorization_status,
        )

        initial = self.prepare()
        resource, server = self.documents()
        resource["authorization_servers"] = [server["issuer"]]
        resource["scopes_supported"] = ["account:read", "user:read"]
        server["scopes_supported"] = ["account:read", "offline_access", "user:read"]
        server["registration_endpoint"] = "https://issuer.example/register"
        registration_requests = []

        def metadata(transport):
            transport._require_dispatch()
            document = resource if "oauth-protected-resource" in transport._uri else server
            return 200, json.dumps(document).encode()

        def register(transport, body):
            transport._require_dispatch()
            sent = json.loads(body)
            registration_requests.append(sent)
            return 201, json.dumps({**sent, "client_id": "disposable-public-client"}).encode()

        with patch.object(OAuthMetadataHttpTransport, "get_once", metadata):
            configured = self.decide(initial)
        review = self.configure_dynamic(configured, scopes=("account:read", "user:read"))
        with patch.object(OAuthClientRegistrationTransport, "post_once", register):
            self.decide(review)
        first_client = self.setup._client_setup.inspect(self.connection.connection_id)
        next_step = self.setup.prepare(
            **self.target,
            source_id=self.source.source_brane_id,
            expected_source_revision=self.source.revision,
            replace_existing=False,
        )
        returned = "account:read extra:read offline_access user:read"
        self.complete_sign_in(
            next_step,
            documents=(resource, server),
            token_scope=returned,
            expected_scope="account:read offline_access user:read",
            expected_state="action_required",
        )
        rejected = self.inspect()
        self.assertIsNone(rejected.pointer)
        self.assertIsNone(rejected.binding)
        self.assertEqual(
            authorization_status(rejected, self.connection.connection_id)["diagnostic_code"],
            "scope_changed",
        )
        self.assertEqual(self.setup.inspect(**self.target)["step"], "idle")

        replacement = self.setup.prepare(
            **self.target,
            source_id=self.source.source_brane_id,
            expected_source_revision=self.source.revision,
            replace_existing=True,
            configure_client=True,
        )
        with patch.object(OAuthMetadataHttpTransport, "get_once", metadata):
            configured = self.decide(replacement)
        review = self.configure_dynamic(configured, scopes=())
        with patch.object(OAuthClientRegistrationTransport, "post_once", register):
            ready = self.decide(review)
        self.assertEqual(ready["client_setup"]["state"], "ready")
        updated_client = self.setup._client_setup.inspect(self.connection.connection_id)
        self.assertNotEqual(
            updated_client.payload["registration_id"], first_client.payload["registration_id"]
        )
        registration = inspect_oauth_client_registration(
            storage_provider=sqlite_storage_provider(self.home),
            home=self.home,
            registration_id=updated_client.payload["registration_id"],
        )
        self.assertEqual(tuple(registration.payload["default_scopes"]), ())
        self.assertEqual(len(registration_requests), 2)
        self.assertEqual(registration_requests[0]["scope"], "account:read user:read")
        self.assertNotIn("scope", registration_requests[1])
        # Saving a new client choice cannot accept the quarantined token or
        # rewrite the failed sign-in. A fresh ceremony must publish its own token.
        self.assertEqual(self.inspect(), rejected)
        before_inspection = last_event_sequence(self.home)
        reopened = self.setup.inspect(**self.target)
        self.assertEqual(reopened["step"], "client_setup")
        self.assertEqual(reopened["client_setup"]["state"], "ready")
        self.assertEqual(reopened["client_setup"]["operation_id"], updated_client.payload["id"])
        endpoint = AppOAuthCallbackEndpoint(
            storage_provider=sqlite_storage_provider(self.home),
            app_home=self.home,
            plugin_source_roots=self.roots,
            mounted_runtime=self.commands._mounted,
            core_port=8765,
            presenter_registry=self.registry,
        )
        self.addCleanup(endpoint.close)
        self.assertEqual(endpoint._setup.inspect(**self.target), reopened)
        with patch(
            "time.time_ns", return_value=(updated_client.payload["deadline_epoch_ms"] + 1) * 10**6
        ):
            self.assertEqual(endpoint._setup.inspect(**self.target), reopened)
        self.assertEqual(last_event_sequence(self.home), before_inspection)
        next_step = self.setup.prepare(
            **self.target,
            source_id=self.source.source_brane_id,
            expected_source_revision=self.source.revision,
            replace_existing=True,
        )
        self.complete_sign_in(next_step, documents=(resource, server), token_scope=returned)
        current = self.inspect()
        self.assertEqual(current.quarantines, rejected.quarantines)
        self.assertEqual(tuple(current.approvals[-1].payload["parents"]["requested_scopes"]), ())
        self.assertEqual(
            tuple(current.approvals[-1].payload["parents"]["previously_granted_scopes"]), ()
        )
        self.assertEqual(tuple(current.binding["granted_scopes"]), tuple(returned.split()))
        self.assertIsNone(
            authorization_status(current, self.connection.connection_id)["diagnostic_code"]
        )
        self.assertEqual(self.setup.inspect(**self.target)["step"], "idle")

    def test_saved_client_ready_is_not_presented_as_current_after_connection_change(self):
        initial = self.prepare()
        with patch.object(OAuthMetadataHttpTransport, "get_once", self.metadata):
            configured = self.decide(initial)
        ready = self.decide(
            self.configure_dynamic(configured, method="manual", client_id="manual-client")
        )
        self.assertEqual(ready["client_setup"]["state"], "ready")
        self.assertEqual(self.setup.inspect(**self.target), ready)
        update_connection(
            storage_provider=sqlite_storage_provider(self.home),
            home=self.home,
            plugin_source_roots=self.roots,
            connection_id=self.connection.connection_id,
            display_name="Changed after client setup",
            settings=self.connection.settings,
            secret_refs=self.connection.secret_refs,
            command_origin="local.cli",
        )
        before = last_event_sequence(self.home)
        self.assertEqual(self.setup.inspect(**self.target)["step"], "idle")
        self.assertEqual(last_event_sequence(self.home), before)

    def test_multiple_issuers_require_selection_and_manual_client_never_posts(self):
        initial = self.prepare()
        resource, server = self.documents()

        def metadata(transport):
            transport._require_dispatch()
            return 200, json.dumps(
                resource if "oauth-protected-resource" in transport._uri else server
            ).encode()

        with patch.object(OAuthMetadataHttpTransport, "get_once", metadata):
            choose = self.decide(initial)
            self.assertEqual(choose["client_setup"]["state"], "issuer_selection")
            configured = self.setup.select(
                **self.target,
                request_id=choose["request_id"],
                option_id=choose["request_id"],
                allow_refresh=False,
                client_setup_input={"issuer": server["issuer"]},
            )
        review = self.configure_dynamic(configured, method="manual", client_id="manual-client")
        with patch("socket.getaddrinfo", side_effect=AssertionError("manual setup used network")):
            ready = self.decide(review)
        self.assertEqual(ready["client_setup"]["state"], "ready", ready)
        original = self.setup._client_setup.inspect(self.connection.connection_id)
        replacement = self.setup.prepare(
            **self.target,
            source_id=self.source.source_brane_id,
            expected_source_revision=self.source.revision,
            replace_existing=False,
            configure_client=True,
        )
        server["issuer"] = "https://other.example"
        resource["authorization_servers"] = [server["issuer"]]
        for key in ("authorization_endpoint", "token_endpoint"):
            server[key] = server[key].replace("issuer.example", "other.example")
        with patch.object(OAuthMetadataHttpTransport, "get_once", metadata):
            configured = self.decide(replacement)
        review = self.configure_dynamic(
            configured, method="manual", client_id="other-issuer-client"
        )
        with patch("socket.getaddrinfo", side_effect=AssertionError("manual setup used network")):
            self.decide(review)
        current = self.setup._client_setup.inspect(self.connection.connection_id)
        self.assertGreater(
            current.payload["parents"]["registration_slot_revision"],
            original.payload["parents"]["registration_slot_revision"],
        )
        registered = inspect_oauth_client_registration(
            storage_provider=sqlite_storage_provider(self.home),
            home=self.home,
            registration_id=current.payload["registration_id"],
        )
        self.assertEqual(registered.payload["issuer"], "https://other.example")
        self.assertEqual(registered.payload["client_id"], "other-issuer-client")

    def complete_sign_in(
        self,
        next_step,
        *,
        client_id="disposable-public-client",
        client_setup_id=None,
        documents=None,
        include_issuer=True,
        oidc_only=False,
        token_scope=None,
        expected_scope="",
        expected_state="ready",
    ):
        options = self.setup.select(
            **self.target,
            request_id=next_step["request_id"],
            option_id=next_step["registrations"]["items"][0]["option_id"],
            allow_refresh=False,
            expected_client_setup_id=client_setup_id,
        )
        review = self.setup.select(
            **self.target,
            request_id=next_step["request_id"],
            option_id=options["options"]["items"][0]["option_id"],
            allow_refresh=True,
        )

        def submit(view):
            proof = web_fixture.OAuthWebSetupTests.proof(self, view["review"])
            return self.setup.decide(
                connection_id=self.connection.connection_id,
                request_id=next_step["request_id"],
                proof=proof,
                shell_origin=self.origin,
            )

        vault, urls = PendingVault(), []
        with (
            self.network(
                (
                    *(self.documents() if documents is None else documents),
                    {
                        "access_token": "synthetic-registered-access",
                        "refresh_token": "synthetic-registered-refresh",
                        "token_type": "Bearer",
                        "expires_in": 3600,
                        **({"scope": token_scope} if token_scope is not None else {}),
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
                side_effect=lambda url, **_: urls.append(url) or True,
            ),
        ):
            original_read = OAuthMetadataHttpTransport.get_once

            def oidc(transport):
                if oidc_only and "oauth-authorization-server" in transport._uri:
                    transport._require_dispatch()
                    return 404, b""
                return original_read(transport)

            with patch.object(OAuthMetadataHttpTransport, "get_once", oidc):
                ceremony = submit(review)
            self.assertEqual(ceremony["review"]["phase"], "browser_ceremony")
            submit(ceremony)
            self.assertEqual(len(urls), 1)
            parameters = parse_qs(urlsplit(urls[0]).query, keep_blank_values=True)
            self.assertEqual(parameters["client_id"], [client_id])
            self.assertEqual(parameters["scope"], [expected_scope])
            self.assertEqual(parameters["code_challenge_method"], ["S256"])
            query = urlencode(
                {
                    **({"iss": "https://issuer.example"} if include_issuer else {}),
                    "state": parameters["state"][0],
                    "code": "synthetic-registered-code",
                    "session_state": "ignored-provider-extension",
                }
            )
            response = callback_client(self.endpoint, FakeAuthorityVerifier()).get(
                "/api/v1/oauth/callback?" + query
            )
            self.assertEqual(response.status_code, 200)
        self.assertEqual(self.inspect().lifecycle.state, expected_state)
        self.assertEqual(len(self.sockets), 3)

    def test_deny_and_forged_proof_cannot_dispatch(self):
        initial = self.prepare()
        before = last_event_sequence(self.home)
        forged = self.proof(initial) | {"mac": "hmac-sha256:" + "0" * 64}
        with patch("socket.getaddrinfo", side_effect=AssertionError("no network allowed")):
            with self.assertRaises(WebShellPresenterProofRejectedError):
                self.setup.decide(
                    connection_id=self.connection.connection_id,
                    request_id=initial["request_id"],
                    proof=forged,
                    shell_origin=self.origin,
                )
            self.assertEqual(last_event_sequence(self.home), before)
            denied = self.decide(initial, "deny")
        self.assertEqual(denied["client_setup"]["state"], "declined")

    def test_lost_registration_response_remains_uncertain_and_never_replays(self):
        initial = self.prepare()
        with patch.object(OAuthMetadataHttpTransport, "get_once", self.metadata):
            review = self.configure_dynamic(self.decide(initial))

        def lost(transport, body):
            transport._require_dispatch()
            raise OSError("synthetic lost response")

        with patch.object(OAuthClientRegistrationTransport, "post_once", lost):
            result = self.decide(review)
            self.assertEqual(result["client_setup"]["state"], "outcome_unknown")
            again = self.decide(review)
            self.assertEqual(result, again)
        current = self.setup._client_setup.inspect(self.connection.connection_id)
        self.assertIsNone(current.payload["registration_id"])
        self.assertEqual(
            len([e for e in current.payload["effects"] if e["role"] == "registration"]), 1
        )

    def test_interrupted_registration_recovers_from_events_without_replaying_post(self):
        from branespace.app.services.governance.authorizations.registration.setup import (
            OAuthClientSetupCommands,
        )

        initial = self.prepare()
        with patch.object(OAuthMetadataHttpTransport, "get_once", self.metadata):
            review = self.configure_dynamic(self.decide(initial))
        with (
            patch.object(
                OAuthClientRegistrationTransport, "post_once", side_effect=KeyboardInterrupt
            ),
            self.assertRaises(KeyboardInterrupt),
        ):
            self.decide(review)
        # Discard the command owner as a stopped process would. A fresh owner
        # reconstructs the dispatched operation exclusively from durable events.
        recovered = OAuthClientSetupCommands(
            storage_provider=sqlite_storage_provider(self.home),
            home=self.home,
            plugin_source_roots=self.roots,
            mounted_runtime=self.commands._mounted,
            core_port=8765,
            presenter_registry=self.registry,
        )
        with patch("socket.getaddrinfo", side_effect=AssertionError("recovery used network")):
            recovered.recover(self.connection.connection_id)
            current = recovered.inspect(self.connection.connection_id)
            self.assertEqual(current.payload["state"], "outcome_unknown")
            self.assertIsNone(current.payload["registration_id"])
            self.assertEqual(current.payload["effects"][-1]["state"], "dispatched")
            source = self.commands.update(
                **(
                    self.body
                    | {
                        "source_brane_id": self.source.source_brane_id,
                        "expected_revision": self.source.revision,
                        "public_name": "Changed after uncertain registration",
                        "idempotency_key": str(uuid4()),
                    }
                )
            ).source
            before = last_event_sequence(self.home)
            view = self.setup.prepare(
                **self.target,
                source_id=source.source_brane_id,
                expected_source_revision=source.revision,
                replace_existing=False,
            )
            self.assertEqual(view["request_id"], current.payload["id"])
            self.assertEqual(view["client_setup"]["state"], "outcome_unknown")
            self.assertEqual(last_event_sequence(self.home), before)

    def test_revoked_presenter_stops_before_the_second_metadata_request(self):
        initial, calls = self.prepare(), []

        def revoke(transport):
            calls.append(transport._uri)
            response = self.metadata(transport)
            self.registry.close()
            return response

        with patch.object(OAuthMetadataHttpTransport, "get_once", revoke):
            result = self.decide(initial)
        self.assertEqual(result["client_setup"]["state"], "failed_no_effect")
        self.assertEqual(len(calls), 1)

    def test_source_change_invalidates_registration_review_without_posting(self):
        initial = self.prepare()
        with patch.object(OAuthMetadataHttpTransport, "get_once", self.metadata):
            review = self.configure_dynamic(self.decide(initial))
        self.commands.update(
            **(
                self.body
                | {
                    "source_brane_id": self.source.source_brane_id,
                    "expected_revision": self.source.revision,
                    "public_name": "Changed while reviewing",
                    "idempotency_key": str(uuid4()),
                }
            )
        )
        before = last_event_sequence(self.home)
        with (
            patch("socket.getaddrinfo", side_effect=AssertionError("stale approval used network")),
            self.assertRaises(ValueError),
        ):
            self.decide(review)
        self.assertEqual(last_event_sequence(self.home), before)

        recovered = self.setup.inspect(**self.target)
        self.assertEqual(recovered["client_setup"]["state"], "failed_no_effect")
        self.assertEqual(recovered["client_setup"]["reason"], "source_changed")

    def test_replayed_journal_cannot_erase_dispatch_or_replace_public_metadata(self):
        from branespace.kernel.domain.substrate.json_values import to_json_compatible
        from branespace.plugin_api.contracts.connection_authorization_oauth_v1 import (
            OAuthClientSetup,
        )

        initial = self.prepare()
        with patch.object(OAuthMetadataHttpTransport, "get_once", self.metadata):
            self.decide(initial)
        current = self.setup._client_setup.inspect(self.connection.connection_id)
        payload = to_json_compatible(current.payload)
        for changes in (
            {"effects": []},
            {"metadata": dict(payload["metadata"], token_endpoint="https://other.example/token")},
            {
                "effects": [
                    dict(payload["effects"][0], public_result={"secret": "cannot persist"}),
                    payload["effects"][1],
                ]
            },
        ):
            with self.subTest(fields=tuple(changes)), self.assertRaises(ValueError):
                OAuthClientSetup(payload | changes)
