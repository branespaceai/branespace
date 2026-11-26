"""Actual local browser authority and readiness on retained native Core stores."""

import hmac
import json
import os
import secrets
import select
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec
from fastapi.testclient import TestClient
from httpx import Response

from branespace.app.runtime.inspection.status import local_status_service
from branespace.app.runtime.inspection.storage import require_selected_core_ready
from branespace.app.runtime.storage.selection import initialize_selected_core, select_core_storage
from branespace.app.server.features.governance.local_access.composition import (
    AppBrowserBindingEndpoint,
)
from branespace.app.services.extensions.management.lifecycle.activity import (
    selected_agent_activity_reader,
)
from branespace.app.services.extensions.management.lifecycle.admission import (
    PluginLifecycleAdmission,
    PluginLifecycleAdmissionUnavailable,
    PluginLifecycleAgentActivity,
)
from branespace.app.services.governance.local_access.browser_bindings import (
    BrowserBindingAuthorityCoordinator,
    BrowserBindingAuthorityGate,
    contracts,
    decode_canonical_base64url,
    encode_canonical_base64url,
)
from branespace.app.services.governance.local_access.http_command_authority import (
    LocalHttpCommandAuthorityVerifier,
)
from branespace.app.services.governance.local_access.web_shell_presenter import (
    InMemoryWebShellPresenterRegistry,
    WebShellPresenterBootstrap,
    WebShellPresenterUnavailableError,
)
from branespace.app.services.governance.local_access.web_shell_presenter.tool_operation_sessions import (
    WebShellPresenterVerificationUnavailableError,
)
from branespace.app.services.onboarding.storage import OnboardingStorage
from branespace.bootstrap.home.paths import ensure_home
from branespace.kernel.domain.governance.http_command_authority import BINDING_CREDENTIAL_SCHEMA
from branespace.kernel.ports.substrate.transactions import TransactionCommitOutcomeUnknownError
from branespace.surfaces.http.application.asgi import create_asgi_app
from branespace.surfaces.http.application.services import HttpServices
from tests.integration.agents.runs.lifecycle import test_managed_turn_admission as managed_fixture
from tests.integration.governance.authority import (
    test_local_shell_browser_binding_coordinator as crypto_fixture,
)
from tests.integration.substrate.persistence import test_personal_turn_storage as turn_fixture
from tests.integration.substrate.restore.native import fixture as postgres_fixture

ORIGIN = "http://127.0.0.1:49152"
API = "/api/v2/shell/browser-bindings"
INSTALLATION = "10000000-0000-4000-8000-000000000001"


class ShellOwner:
    def __init__(self, home, store, conversations):
        self.token = secrets.token_urlsafe(32)
        self.generation = str(uuid4())
        self.scope = f"app_home:{home}"
        self.gate = BrowserBindingAuthorityGate(
            store=store, installation_id=INSTALLATION, shell_origin=ORIGIN
        )
        handoff = secrets.token_urlsafe(32)
        self.registry = InMemoryWebShellPresenterRegistry(
            host_generation_id=self.generation,
            shell_origin=ORIGIN,
            actor_id="local.node.operator",
            authority_scope=self.scope,
            handoff_code=handoff,
            binding_authority_validator=self.gate.allows,
        )
        self.presenter = self.registry.redeem(
            bootstrap=WebShellPresenterBootstrap(handoff_code=handoff),
            shell_origin=ORIGIN,
            actor_id="local.node.operator",
            authority_scope=self.scope,
            host_generation_id=self.generation,
        )
        self.coordinator = BrowserBindingAuthorityCoordinator(
            installation_id=INSTALLATION,
            shell_origin=ORIGIN,
            authority_scope=self.scope,
            authority_token=self.token,
            host_generation_id=self.generation,
            supervisor_lifetime_id=str(uuid4()),
            store=store,
            presenter_registry=self.registry,
            authority_gate=self.gate,
        )
        self.app = create_asgi_app(
            services=HttpServices(
                status_service=local_status_service(home, storage_provider=conversations),
                local_http_command_authority_verifier=LocalHttpCommandAuthorityVerifier(
                    expected_token=self.token,
                    authority_scope=self.scope,
                ),
                browser_binding_endpoint=AppBrowserBindingEndpoint(self.coordinator),
            )
        )
        self.client = TestClient(self.app)

    def __enter__(self):
        self.client.__enter__()
        return self

    def __exit__(self, *args):
        self.client.__exit__(*args)
        self.coordinator.close()
        self.registry.close()

    def post(self, path, schema, *, authenticated=True, **payload):
        headers = {"Origin": ORIGIN, "Branespace-Shell-Host": ORIGIN.removeprefix("http://")}
        if authenticated:
            headers["Authorization"] = "Bearer " + self.token
        return self.client.post(
            API + path, headers=headers, json={"schema": schema, "version": 2, **payload}
        )


def _serve_owner_process():
    """Closed test driver; synthetic authority moves only over inherited private pipes."""
    configuration = json.loads(sys.stdin.readline())
    home = Path(configuration["home"])
    if configuration["engine"] == "sqlite":
        selected = select_core_storage(home)
        store = selected.browser_binding_storage()
        conversations = selected.conversation_storage()
    else:
        from branespace.data_layer.postgresql.agents.composition.provider import (
            PostgreSQLConversationProofProvider,
        )
        from branespace.data_layer.postgresql.database.connection import PostgreSQLDestination
        from branespace.data_layer.postgresql.governance.identity.browser_bindings import (
            PostgreSQLLocalShellBrowserBindingStore,
        )

        destination = PostgreSQLDestination(
            **configuration["destination"],
            password=lambda: configuration["password"],
            local_tcp=True,
        )
        identity = configuration["store_id"]
        conversations = PostgreSQLConversationProofProvider(destination, identity)
        store = PostgreSQLLocalShellBrowserBindingStore(destination, identity)
    with ShellOwner(home, store, conversations) as owner:
        print(json.dumps({"token": owner.token, "generation": owner.generation}), flush=True)
        for line in sys.stdin:
            request = json.loads(line)
            if request is None:
                return
            response = owner.post(**request)
            print(json.dumps({"status": response.status_code, "body": response.json()}), flush=True)


class RestartedShellOwner:
    def __init__(self, configuration):
        self.configuration = configuration

    def _read(self):
        if not select.select([self.process.stdout], [], [], 15)[0]:
            raise AssertionError("separate Shell authority process did not respond")
        line = self.process.stdout.readline()
        if not line:
            raise AssertionError("separate Shell authority process exited")
        return json.loads(line)

    def __enter__(self):
        self.process = subprocess.Popen(
            [
                sys.executable,
                "-c",
                (
                    "from tests.integration.governance.authority.test_selected_local_shell "
                    "import _serve_owner_process; _serve_owner_process()"
                ),
            ],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            text=True,
            env=os.environ.copy(),
        )
        try:
            self.process.stdin.write(json.dumps(self.configuration) + "\n")
            self.process.stdin.flush()
            result = self._read()
            self.token = result["token"]
            self.generation = result["generation"]
            return self
        except BaseException:
            self.__exit__()
            raise

    def post(self, path, schema, **payload):
        self.process.stdin.write(json.dumps({"path": path, "schema": schema, **payload}) + "\n")
        self.process.stdin.flush()
        result = self._read()
        return Response(result["status"], json=result["body"])

    def __exit__(self, *args):
        if self.process.poll() is None:
            try:
                self.process.communicate("null\n", timeout=5)
            except subprocess.TimeoutExpired:
                self.process.kill()
                self.process.communicate()
        else:
            self.process.communicate()


class SelectedShellWorkflow:
    args = turn_fixture.PersonalTurnContract.args

    def initialize_shell(self, *, selected=True):
        self.home = ensure_home(Path(self.enterContext(tempfile.TemporaryDirectory())) / "home")
        if selected:
            initialize_selected_core(self.home)
            selected = select_core_storage(self.home)
            self.storage = selected.conversation_storage()
            self.store_factory = selected.browser_binding_storage
        self.key = ec.generate_private_key(ec.SECP256R1())
        self.public = encode_canonical_base64url(
            self.key.public_key().public_bytes(
                serialization.Encoding.DER,
                serialization.PublicFormat.SubjectPublicKeyInfo,
            )
        )
        self.binding_id = str(uuid4())
        self.page = str(uuid4())

    def owner(self):
        return ShellOwner(self.home, self.store_factory(), self.storage)

    def restart_configuration(self):
        value = {"home": str(self.home), "engine": "sqlite"}
        if hasattr(self, "runtime"):
            value.update(
                engine="postgresql",
                store_id=self.identity.store_id,
                password=self.runtime.password(),
                destination={
                    name: getattr(self.runtime, name)
                    for name in ("host", "port", "database", "user", "namespace")
                },
            )
        return value

    def register(self, owner):
        challenge = owner.post(
            "/registration-challenges",
            contracts.REGISTRATION_CHALLENGE_REQUEST_SCHEMA,
            binding_id=self.binding_id,
            registration_request_id=str(uuid4()),
            launch_presenter_session_id=owner.presenter.presenter_session_id,
            credential_schema=BINDING_CREDENTIAL_SCHEMA,
            public_spki_base64url=self.public,
        )
        self.assertEqual(challenge.status_code, 201, challenge.text)
        value = challenge.json()
        signing_input = decode_canonical_base64url(value["signing_input_base64url"])
        key = decode_canonical_base64url(owner.presenter.presenter_session_key)
        proof = owner.post(
            "/registrations",
            contracts.REGISTRATION_PROOF_SCHEMA,
            challenge_id=value["challenge_id"],
            binding_id=self.binding_id,
            launch_presenter_session_id=owner.presenter.presenter_session_id,
            ecdsa_signature_base64url=crypto_fixture._sign(self.key, signing_input),
            launch_presenter_mac="hmac-sha256:" + hmac.digest(key, signing_input, "sha256").hex(),
        )
        self.assertEqual(proof.status_code, 201, proof.text)
        self.assertEqual(proof.headers["cache-control"], "no-store")

    def renew(self, owner):
        challenge = owner.post(
            f"/{self.binding_id}/renewal-challenges",
            contracts.RENEWAL_CHALLENGE_REQUEST_SCHEMA,
            authenticated=False,
            binding_id=self.binding_id,
            page_instance_id=self.page,
            renewal_request_id=str(uuid4()),
        )
        self.assertEqual(challenge.status_code, 201, challenge.text)
        value = challenge.json()
        proof = owner.post(
            f"/{self.binding_id}/renewals",
            contracts.RENEWAL_PROOF_SCHEMA,
            authenticated=False,
            challenge_id=value["challenge_id"],
            binding_id=self.binding_id,
            ecdsa_signature_base64url=crypto_fixture._sign(
                self.key, decode_canonical_base64url(value["signing_input_base64url"])
            ),
        )
        self.assertEqual(proof.status_code, 201, proof.text)
        self.assertEqual(proof.json()["authority_generation"]["authority_token"], owner.token)
        return proof.json()["authority_generation"]

    def revoke(self, owner):
        challenge = owner.post(
            f"/{self.binding_id}/management-challenges",
            contracts.MANAGEMENT_CHALLENGE_REQUEST_SCHEMA,
            binding_id=self.binding_id,
            page_instance_id=self.page,
            management_request_id=str(uuid4()),
            operation="revocation",
            target_binding_id=self.binding_id,
            reason_code="user_requested",
        )
        self.assertEqual(challenge.status_code, 201, challenge.text)
        value = challenge.json()
        return owner.post(
            f"/{self.binding_id}/revocations",
            contracts.REVOCATION_PROOF_SCHEMA,
            challenge_id=value["challenge_id"],
            binding_id=self.binding_id,
            ecdsa_signature_base64url=crypto_fixture._sign(
                self.key, decode_canonical_base64url(value["signing_input_base64url"])
            ),
        )

    def test_real_http_registration_restart_renewal_and_revocation(self):
        require_selected_core_ready(self.storage)
        with self.owner() as first:
            self.register(first)
            initial = self.renew(first)
            old_token = first.token
        with RestartedShellOwner(self.restart_configuration()) as restarted:
            current = self.renew(restarted)
            self.assertNotEqual(current["generation_id"], initial["generation_id"])
            self.assertNotEqual(restarted.token, old_token)
            result = self.revoke(restarted)
            self.assertEqual(result.status_code, 201, result.text)
            self.assertFalse(self.store_factory().get(self.binding_id).active)
        with self.owner() as third:
            response = third.post(
                f"/{self.binding_id}/renewal-challenges",
                contracts.RENEWAL_CHALLENGE_REQUEST_SCHEMA,
                authenticated=False,
                binding_id=self.binding_id,
                page_instance_id=self.page,
                renewal_request_id=str(uuid4()),
            )
            self.assertGreaterEqual(response.status_code, 400)
        self.assertEqual(self.store_factory().get(self.binding_id).lifecycle_state, "revoked")

    def test_transport_authority_rejects_before_store_and_allocation(self):
        with self.owner() as owner:
            with patch.object(
                type(owner.coordinator),
                "create_registration_challenge",
                side_effect=AssertionError("must not reach owner"),
            ):
                unauthenticated = owner.client.post(
                    API + "/registration-challenges",
                    content="invalid",
                    headers={"Origin": ORIGIN, "Branespace-Shell-Host": "127.0.0.1:49152"},
                )
                foreign = owner.client.post(
                    API + "/registration-challenges",
                    content="invalid",
                    headers={
                        "Origin": "http://127.0.0.1:49153",
                        "Branespace-Shell-Host": "127.0.0.1:49152",
                        "Authorization": "Bearer " + owner.token,
                    },
                )
            self.assertEqual(unauthenticated.status_code, 401)
            self.assertEqual(foreign.status_code, 403)
        self.assertEqual(self.store_factory().list_for_installation(INSTALLATION), ())

    def test_temporary_binding_read_failure_denies_without_retiring_live_presenter(self):
        with self.owner() as owner:
            self.register(owner)
            generation = self.renew(owner)
            surface = dict(
                presenter_session_id=generation["presenter_session"]["presenter_session_id"],
                shell_origin=ORIGIN,
                actor_id="local.node.operator",
                authority_scope=owner.scope,
                host_generation_id=owner.generation,
            )
            resolve = owner.registry.resolve_active_successor
            original = resolve(**surface)
            self.assertIsNotNone(original)
            with patch.object(
                owner.gate._store, "is_active", side_effect=RuntimeError("read unavailable")
            ):
                self.assertIsNone(resolve(**surface))
                self.assertIsNone(owner.registry.resolve_session(**surface))
            self.assertTrue(owner.gate.healthy)
            self.assertEqual(resolve(**surface), original)
            self.assertEqual(owner.registry.resolve_session(**surface), original)

            revoked = self.revoke(owner)
            self.assertEqual(revoked.status_code, 201, revoked.text)
            self.assertIsNone(resolve(**surface))
            self.assertIsNone(owner.registry.resolve_session(**surface))

    def test_unknown_revocation_disables_coordinator_without_replay(self):
        with self.owner() as owner:
            self.register(owner)
            self.renew(owner)
            store = owner.coordinator._store
            original = store.revoke

            def lost_ack(value):
                original(value)
                raise TransactionCommitOutcomeUnknownError("commit acknowledgement unavailable")

            with patch.object(store, "revoke", side_effect=lost_ack) as revoke:
                result = self.revoke(owner)
            self.assertEqual(revoke.call_count, 1)
            self.assertEqual(result.status_code, 503)
            self.assertFalse(owner.gate.healthy)
        self.assertEqual(self.store_factory().get(self.binding_id).lifecycle_state, "revoked")

    def test_temporary_binding_read_failure_preserves_job_credential_but_denies_use(self):
        with self.owner() as owner:
            self.register(owner)
            generation = self.renew(owner)
            parent = owner.registry.resolve_session(
                presenter_session_id=generation["presenter_session"]["presenter_session_id"],
                shell_origin=ORIGIN,
                actor_id="local.node.operator",
                authority_scope=owner.scope,
                host_generation_id=owner.generation,
            )
            self.assertIsNotNone(parent)
            job_id = str(uuid4())
            child = owner.registry.issue_tool_operation_session(
                parent=parent, job_id=job_id, expires_at=parent.expires_at
            )
            selector = dict(job_id=job_id, presenter_session_id=child.presenter_session_id)
            binding = owner.registry.resolve_tool_operation_session(**selector)
            self.assertIsNotNone(binding)
            self.assertEqual(
                owner.registry.resolve_tool_operation_session(**selector, preliminary=True), binding
            )
            operations = []
            with patch.object(
                owner.gate._store, "is_active", side_effect=RuntimeError("read unavailable")
            ):
                self.assertIsNone(owner.registry.resolve_tool_operation_session(**selector))
                self.assertIsNone(owner.registry.describe_tool_operation_session(**selector))
                with self.assertRaises(WebShellPresenterVerificationUnavailableError):
                    owner.registry.resolve_tool_operation_session(
                        **selector, for_review=True, preliminary=True
                    )
                with self.assertRaises(WebShellPresenterUnavailableError):
                    owner.registry.run_while_tool_operation_session_active(
                        job_id=job_id,
                        binding=binding,
                        operation=lambda: operations.append("called"),
                    )
            self.assertEqual(operations, [])
            self.assertEqual(owner.registry.resolve_tool_operation_session(**selector), binding)
            owner.registry.run_while_tool_operation_session_active(
                job_id=job_id, binding=binding, operation=lambda: operations.append("called")
            )
            self.assertEqual(operations, ["called"])
            revoked = self.revoke(owner)
            self.assertEqual(revoked.status_code, 201, revoked.text)
            self.assertIsNone(owner.registry.resolve_tool_operation_session(**selector))
            self.assertIsNone(
                owner.registry.resolve_tool_operation_session(**selector, preliminary=True)
            )
            with patch.object(owner.gate._store, "is_active", return_value=True):
                self.assertIsNone(owner.registry.resolve_tool_operation_session(**selector))

    def test_readiness_and_activity_use_selected_store_without_home_database_fallback(self):
        with self.storage.session(readonly=True) as session, session.read_snapshot():
            self.assertFalse(session.plugin_activity.has_pending_agent_activity())
        reader = selected_agent_activity_reader(self.home, storage_provider=self.storage)
        self.assertFalse(reader())
        admission = PluginLifecycleAdmission(has_pending_activity=reader)
        calls = []
        admission.change_plugin(lambda: calls.append("allowed"))
        turn_fixture.PersonalTurnContract.initialize(self)
        turn = turn_fixture.PersonalTurnContract.create(self)
        # Canonical accepted intent alone fences lifecycle even with lost projection.
        with self.storage.session() as session, session.transaction():
            placeholder = "%s" if hasattr(self, "runtime") else "?"
            session._connection.execute(
                "DELETE FROM conversation_agent_turns WHERE turn_id = " + placeholder,
                (turn.turn_id,),
            )
        with self.assertRaises(PluginLifecycleAgentActivity):
            admission.change_plugin(lambda: calls.append("forbidden"))
        self.assertEqual(calls, ["allowed"])
        with patch.object(
            type(self.storage), "session", side_effect=RuntimeError("private driver detail")
        ):
            with self.assertRaises(PluginLifecycleAdmissionUnavailable):
                admission.change_plugin(lambda: calls.append("forbidden"))
            status = local_status_service(self.home, storage_provider=self.storage).status()
            self.assertFalse(status.healthy)
            self.assertNotIn("private driver detail", repr(status))
        self.assertEqual(calls, ["allowed"])

    def test_activity_fences_other_execution_profiles(self):
        turn_fixture.PersonalTurnContract.initialize(self)
        turn_fixture.PersonalTurnContract.create(self, profile=turn_fixture.DIRECT)
        self.assertTrue(selected_agent_activity_reader(self.home, storage_provider=self.storage)())

    def test_activity_fences_canonical_managed_custody(self):
        owner = self

        class ManagedFixture(unittest.TestCase):
            setUp = managed_fixture.ManagedTurnAdmissionContract.setUp
            accept = managed_fixture.ManagedTurnAdmissionContract.accept

            def prepare_storage(self):
                self.provider = owner.storage
                if hasattr(owner, "runtime"):
                    self.namespace = owner.namespace
                else:
                    from branespace.data_layer.sqlite.runtime.namespace import (
                        SQLiteManagedNamespace,
                    )

                    selected = select_core_storage(owner.home)
                    self.namespace = SQLiteManagedNamespace(
                        selected.conversation_storage().path,
                        expected_store_id=selected.binding.identity.store_id,
                    )
                    self.namespace.provision()

        fixture = ManagedFixture()
        self.addCleanup(fixture.doCleanups)
        fixture.setUp()
        managed = fixture.accept().turn
        # Remove all projections: managed canonical custody alone is still active.
        with self.storage.session() as session, session.transaction():
            session._connection.execute("DELETE FROM conversation_agent_turns")
        self.assertEqual(managed.command_origin, "managed.http")
        self.assertTrue(selected_agent_activity_reader(self.home, storage_provider=self.storage)())

    def test_partial_provider_cannot_enter_unported_onboarding_native_tool_paths(self):
        from branespace.app.server.features.onboarding.composition import (
            AppOnboardingCommand,
            AppOnboardingReader,
        )
        from branespace.surfaces.http.features.onboarding.contracts import (
            OnboardingCommandRejected,
            OnboardingReaderUnavailable,
        )

        reader = AppOnboardingReader(
            app_home=self.home,
            plugin_source_roots=(),
            mounted_runtime=object(),
            storage_provider=self.storage,
        )
        with (
            patch(
                "branespace.app.services.agents.tools.native.discovery.discover_native_tool_options",
                side_effect=AssertionError("unported native discovery entered"),
            ),
            patch(
                "branespace.app.services.agents.tools.native.compatibility_checks.check_native_tool_compatibility",
                side_effect=AssertionError("unported native effect entered"),
            ),
        ):
            for call in (
                reader.query_native_tool_options,
                reader.check_native_tool_compatibility,
                reader.list_native_tool_options,
            ):
                with self.assertRaises(OnboardingReaderUnavailable):
                    call()
        command = AppOnboardingCommand(
            app_home=self.home,
            plugin_source_roots=(),
            storage_context=OnboardingStorage(self.storage),
        )
        with self.assertRaises(OnboardingCommandRejected) as error:
            command.prepare_provider(provider_key="ollama", settings={}, secret_values={})
        self.assertEqual(error.exception.failure_code, "onboarding_storage_unavailable")

    def test_native_diagnostic_limits_and_overflow_never_publish_partial_health(self):
        with self.storage.session() as session, session.transaction():
            event_class = type(session.events)
            lifecycle_class = type(session.lifecycle)
            for number in range(3):
                session.events.append(
                    event_type="test.selected_shell.diagnostic",
                    actor_id=None,
                    source="test",
                    payload={"number": number},
                )
                session.lifecycle.install(
                    plugin_id=f"test.plugin{number}",
                    name="Synthetic",
                    version="1.0.0",
                    source_root="/test",
                    manifest_path=f"/test/{number}/plugin.json",
                )
            self.assertEqual(
                len(
                    session.events.list_events_by_type(
                        event_types=("test.selected_shell.diagnostic",),
                        limit=2,
                    )
                ),
                2,
            )
            self.assertEqual(len(session.lifecycle.list_records(limit=2)), 2)
            self.assertEqual(len(session.lifecycle.list_records()), 3)
        for owner, method, count, expected_limit in (
            (lifecycle_class, "list_records", 1001, 1001),
            (event_class, "list_events_by_type", 10001, 10001),
        ):
            with (
                self.subTest(method=method),
                patch.object(
                    owner,
                    method,
                    return_value=(object(),) * count,
                ) as read,
            ):
                status = local_status_service(self.home, storage_provider=self.storage).status()
                self.assertFalse(status.healthy)
                read.assert_called_once()
                self.assertEqual(read.call_args.kwargs["limit"], expected_limit)
                self.assertEqual(
                    next(c for c in status.checks if c.name == "database").state.value,
                    "fail",
                )

    def test_status_uses_one_selected_snapshot_and_redacts_unavailable(self):
        status = local_status_service(self.home, storage_provider=self.storage).status()
        self.assertTrue(status.healthy, status)
        self.assertEqual(
            next(c for c in status.checks if c.name == "database").detail,
            "selected store reachable",
        )
        # A wrong default selector must not be consulted when this owner is pinned.
        with patch(
            "branespace.app.runtime.storage.selection.select_core_storage",
            side_effect=AssertionError("reselected"),
        ):
            self.assertTrue(
                local_status_service(self.home, storage_provider=self.storage).status().healthy
            )


class SQLiteSelectedShellTests(SelectedShellWorkflow, unittest.TestCase):
    def setUp(self):
        self.initialize_shell()

    def test_full_selected_sqlite_keeps_native_tool_discovery_available(self):
        from branespace.app.server.features.onboarding.composition import AppOnboardingReader
        from branespace.app.services.agents.tools.native.discovery import NativeToolCandidatePage
        from branespace.app.services.onboarding.storage import onboarding_storage_from_selection

        reader = AppOnboardingReader(
            app_home=self.home,
            plugin_source_roots=(),
            mounted_runtime=object(),
            storage_context=onboarding_storage_from_selection(select_core_storage(self.home)),
        )
        with patch(
            "branespace.app.services.agents.tools.native.discovery.discover_native_tool_options",
            return_value=NativeToolCandidatePage((), "sha256:" + "a" * 64, None),
        ) as discover:
            self.assertEqual(reader.query_native_tool_options().options, ())
            discover.assert_called_once()


class PostgreSQLSelectedShellTests(
    SelectedShellWorkflow, postgres_fixture.PostgreSQLRestoreFixture
):
    def setUp(self):
        super().setUp()
        self.initialize_shell(selected=False)
        from branespace.data_layer.postgresql.agents.composition.provider import (
            PostgreSQLConversationProofProvider,
        )
        from branespace.data_layer.postgresql.governance.identity.browser_bindings import (
            PostgreSQLLocalShellBrowserBindingStore,
        )

        self.assertFalse(tuple((self.home / "data").iterdir()))
        self.addCleanup(lambda: self.assertFalse(tuple((self.home / "data").iterdir())))
        self.storage = PostgreSQLConversationProofProvider(self.runtime, self.identity.store_id)
        self.store_factory = lambda: PostgreSQLLocalShellBrowserBindingStore(
            self.runtime, self.identity.store_id
        )
