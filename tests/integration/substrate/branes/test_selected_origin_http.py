"""Real Better Auth, local CLI/HTTP and TLS node proof on either origin store.

Only host selection and the browser opener are injected for the bounded native
PostgreSQL profile. No partial provider becomes eligible for personal startup.
The vault is a disposable recording implementation of the actual vault port.
"""

import asyncio
import io
import json
import os
import tempfile
import time
import unittest
from contextlib import closing, contextmanager, redirect_stderr, redirect_stdout
from dataclasses import replace
from functools import partial
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

import httpx2
from fastapi import FastAPI

from branespace.app.cli.main import main
from branespace.app.runtime.storage.selection import initialize_selected_core, select_core_storage
from branespace.app.server.features.governance.local_access.contexts import (
    AppManagedContextEndpoint,
)
from branespace.app.services.agents.runs.managed.application import ManagedExecutionApplication
from branespace.app.services.governance.identity import contexts, local_nodes
from branespace.app.services.governance.identity.enrolled_nodes import (
    enroll_manifest_in_transaction,
)
from branespace.app.services.governance.identity.local import initialize_local_identity_in_session
from branespace.app.services.governance.local_access.http_command_authority.service import (
    LocalHttpCommandAuthorityVerifier,
)
from branespace.app.services.governance.managed_access.node_credentials import (
    admit_local_node_operator,
)
from branespace.bootstrap.adapters.secrets.registry import NamespaceSecretVaultRegistry
from branespace.bootstrap.home.paths import ensure_home
from branespace.data_layer.sqlite.database.manager import database_path
from branespace.kernel.domain.governance.managed_identity import (
    ManagedContextConfiguration,
    NodeEnrollmentManifest,
)
from branespace.surfaces.http.application.services import HttpServices
from branespace.surfaces.http.features.governance.managed_access.execution_routes import (
    router as execution_router,
)
from branespace.surfaces.http.features.governance.managed_contexts.routes import router
from tests.integration.governance.managed_access import test_managed_native_flow as native
from tests.integration.substrate.restore.native import fixture
from tests.support.secrets.recording_vault import RecordingReadWriteVault

HEADERS = {"Authorization": "Bearer synthetic-local-authority", "Origin": "http://127.0.0.1:5173"}
BASE = "/api/v1/identity/contexts"


class ObservedProvider:
    def __init__(self, provider):
        self.provider = provider
        self.active = 0

    @contextmanager
    def session(self, *, readonly=False):
        with self.provider.session(readonly=readonly) as session:
            self.active += 1
            try:
                yield session
            finally:
                self.active -= 1


class OriginHttpContract:
    def initialize_interfaces(self):
        with self.storage.session() as session, session.transaction() as scope:
            self.local = initialize_local_identity_in_session(session, scope=scope)
        self.native = native.ManagedNativeFlowTests()
        self.native.addCleanup = self.addCleanup
        self.native.setUp()
        service = self.native
        # Mount the actual node-proof owner; no model runtime/effect is required
        # or admitted by this metadata-only proof operation.
        service.app.state.managed_execution_endpoint = ManagedExecutionApplication(
            home=service.home,
            storage=service.provider,
            namespace=service.handle,
            service_origin=service.origin,
            contracts=None,
        )
        service.app.include_router(execution_router)
        policy = service.configurations[0]
        self.configuration = ManagedContextConfiguration(
            service_origin=service.origin,
            store_id=service.handle.stamp.store_id,
            history_id=service.handle.stamp.history_id,
            context_id=policy.context_id,
            issuer=policy.issuer,
            discovery_url=policy.discovery_url,
            client_id=policy.client_id,
            redirect_uri=policy.redirect_uri,
            signing_algorithm=policy.signing_algorithm,
            resource=policy.resource,
            issuer_ca_file=policy.tls_ca_file,
            service_ca_file=str(service.certificate),
        )
        self.observed = ObservedProvider(self.storage)
        self.backend = RecordingReadWriteVault()
        self.vault = NamespaceSecretVaultRegistry({"os": self.backend})

    def browser(self, url):
        self.assertEqual(self.observed.active, 0, "SQL session crossed the browser effect")
        return self.native._browser(self.native.fixture["accounts"][0])(url)

    @contextmanager
    def cli_selection(self):
        if isinstance(self, fixture.PostgreSQLRestoreFixture):
            selected = SimpleNamespace(conversation_storage=lambda: self.storage)
            with (
                patch(
                    "branespace.app.runtime.storage.selection.select_core_storage",
                    return_value=selected,
                ),
                patch(
                    "branespace.app.services.governance.identity.storage.select_core_storage",
                    return_value=selected,
                ),
            ):
                yield
        else:
            yield

    def command(self, *arguments):
        output, errors = io.StringIO(), io.StringIO()
        with (
            self.cli_selection(),
            redirect_stdout(output),
            redirect_stderr(errors),
            patch.object(
                contexts,
                "join_managed_context",
                partial(contexts.join_managed_context, opener=self.browser),
            ),
            patch.object(
                contexts,
                "rejoin_managed_context",
                partial(contexts.rejoin_managed_context, opener=self.browser),
            ),
            patch.object(local_nodes, "default_secret_vault_registry", return_value=self.vault),
        ):
            code = main(["managed", *arguments, "--home", str(self.home)])
        self.assertEqual(code, 0, errors.getvalue())
        self.assertEqual(errors.getvalue(), "")
        return json.loads(output.getvalue())

    def test_cli_and_http_lifecycle_native_login_and_live_node_proof_reopen(self):
        config = self.home / "managed-trust.json"
        config.write_text(json.dumps(self.configuration.payload()))
        joined = self.command("join", "--configuration", str(config))
        self.assertEqual(joined["revision"], 1)
        inspected = self.command("inspect", "--context", joined["context_id"])
        self.assertEqual(inspected, joined)
        self.command("leave", "--context", joined["context_id"], "--expected-revision", "1")
        rejoined = self.command(
            "rejoin", "--context", joined["context_id"], "--expected-revision", "2"
        )
        self.assertEqual((rejoined["context_id"], rejoined["revision"]), (joined["context_id"], 3))

        manifest = NodeEnrollmentManifest.from_payload(
            self.command(
                "node",
                "prepare",
                "--context",
                joined["context_id"],
                "--expected-context-revision",
                "3",
            )
        )
        service = self.native
        with (
            closing(service.namespace.operator_admission()) as operator,
            service.provider.session() as session,
            operator.admission(session),
            session.transaction() as scope,
        ):
            node = enroll_manifest_in_transaction(
                session=session,
                transaction_scope=scope,
                namespace=operator,
                operator=admit_local_node_operator(
                    actor_id=service.operator.principal_id,
                    action="enroll",
                    command_origin="local.cli",
                ),
                manifest=manifest,
                service_origin=service.origin,
            )
        prepared = self.command("node", "inspect", "--context", joined["context_id"])
        active = self.command(
            "node",
            "prove",
            "--context",
            joined["context_id"],
            "--expected-revision",
            str(prepared["revision"]),
            "--node-id",
            node.node_id,
            "--node-revision",
            str(node.revision),
        )
        self.assertEqual((active["state"], active["node_id"]), ("active", node.node_id))
        self.assertEqual(self.command("node", "inspect", "--context", joined["context_id"]), active)
        asyncio.run(self.http_lifecycle(joined["context_id"]))
        context = contexts.read_owned_context(
            home=self.home, context_id=joined["context_id"], storage_provider=self.storage
        )
        with self.assertRaises(local_nodes.LocalNodeBindingError):
            local_nodes.read_active_local_node_binding(
                home=self.home, context=context, storage_provider=self.storage
            )
        reproved = self.command(
            "node",
            "prove",
            "--context",
            joined["context_id"],
            "--expected-revision",
            str(active["revision"]),
            "--node-id",
            node.node_id,
            "--node-revision",
            str(node.revision),
        )
        self.assertEqual(reproved["context_revision"], 5)
        self.assertEqual(reproved["revision"], active["revision"] + 1)
        current = local_nodes.read_active_local_node_binding(
            home=self.home, context=context, storage_provider=replace(self.storage)
        )
        self.assertEqual(current.node_id, node.node_id)
        with replace(self.storage).session(readonly=True) as session, session.read_snapshot():
            self.assertEqual(session.local_identity.read(), self.local)
            values = session.managed_contexts.list(self.local.principal_id)
            self.assertEqual(len(values), 1)
            self.assertEqual(values[0].revision, 5)
            self.assertEqual(
                session.local_node_bindings.for_context(
                    values[0].context_id, local_principal_id=self.local.principal_id
                ).node_id,
                node.node_id,
            )
            self.assertIsNone(session.branes.get_brane(values[0].remote_scope.principal_id))
        if isinstance(self, fixture.PostgreSQLRestoreFixture):
            self.assertFalse(
                database_path(self.home).exists(), "Explicit provider created local SQLite"
            )

    async def http_lifecycle(self, context_id):
        endpoint = AppManagedContextEndpoint(
            home=self.home,
            shell_origin=HEADERS["Origin"],
            opener=self.browser,
            storage_provider=self.observed,
        )
        app = FastAPI()
        app.state.services = HttpServices(
            status_service=None,
            managed_context_endpoint=endpoint,
            local_http_command_authority_verifier=LocalHttpCommandAuthorityVerifier(
                expected_token="synthetic-local-authority", authority_scope="selected-origin-proof"
            ),
        )
        app.include_router(router)
        try:
            async with httpx2.AsyncClient(
                transport=httpx2.ASGITransport(app=app), base_url="http://127.0.0.1:8000"
            ) as client:

                async def request(suffix, body, expected=200):
                    response = await client.post(BASE + suffix, json=body, headers=HEADERS)
                    self.assertEqual(response.status_code, expected, response.text)
                    return response.json()

                response = await client.post(BASE + "/query", json={}, headers={})
                self.assertEqual(response.status_code, 401)
                listed = await request("/query", {})
                self.assertEqual(listed["contexts"][0]["revision"], 3)
                human = str(uuid4())
                await request(
                    "/" + context_id + "/session/start",
                    {"attempt_id": human, "expected_revision": 3},
                    202,
                )
                deadline = time.monotonic() + 15
                while time.monotonic() < deadline:
                    signed = await request("/session/attempts/" + human + "/inspect", {})
                    if signed["state"] in {"ready", "failed"}:
                        break
                    await asyncio.sleep(0.02)
                self.assertEqual(signed["state"], "ready")
                signed = await request("/session/attempts/" + human + "/complete", {})
                self.assertEqual(signed["state"], "completed")
                async with endpoint._sessions.lease(context_id) as lease:
                    profile = await lease.client.profile()
                    self.assertEqual(profile.principal_id, lease.context.remote_scope.principal_id)
                self.assertEqual(
                    (await request("/" + context_id + "/session/query", {}))["state"], "signed_in"
                )
                left = await request("/" + context_id + "/leave", {"expected_revision": 3})
                self.assertEqual(left["revision"], 4)
                self.assertEqual(
                    (await request("/" + context_id + "/session/query", {}))["state"], "signed_out"
                )
                review = await request("/review", {"configuration": self.configuration.payload()})
                attempt = str(uuid4())
                await request(
                    "/attempts",
                    {
                        "attempt_id": attempt,
                        "action": "rejoin",
                        "context_id": context_id,
                        "expected_revision": 4,
                        "configuration_digest": review["configuration_digest"],
                    },
                    202,
                )
                deadline = time.monotonic() + 15
                while time.monotonic() < deadline:
                    result = await request("/attempts/" + attempt + "/inspect", {})
                    if result["state"] in {"ready", "failed", "outcome_unknown"}:
                        break
                    await asyncio.sleep(0.02)
                self.assertEqual(result["state"], "ready")
                result = await request("/attempts/" + attempt + "/complete", {})
                self.assertEqual(result["state"], "completed")
                self.assertEqual(result["context"]["revision"], 5)
                # A fresh selected endpoint reopens canonical custody and never
                # reconstructs a login bearer from those saved context facts.
                fresh = AppManagedContextEndpoint(
                    home=self.home,
                    shell_origin=HEADERS["Origin"],
                    storage_provider=replace(self.storage),
                )
                try:
                    self.assertEqual((await fresh.list_contexts())["contexts"], [result["context"]])
                    self.assertEqual(
                        (await fresh.session_state(context_id=context_id))["state"], "signed_out"
                    )
                finally:
                    await fresh.close()
        finally:
            await endpoint.close()


@unittest.skipUnless(os.environ.get("BRANESPACE_ID_SOURCE_ROOT"), "explicit ID source required")
class SQLiteOriginHttpTests(OriginHttpContract, unittest.TestCase):
    def setUp(self):
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory()))
        initialize_selected_core(self.home)
        self.storage = select_core_storage(self.home).conversation_storage()
        self.initialize_interfaces()


@unittest.skipUnless(os.environ.get("BRANESPACE_ID_SOURCE_ROOT"), "explicit ID source required")
class PostgreSQLOriginHttpTests(OriginHttpContract, fixture.PostgreSQLRestoreFixture):
    def setUp(self):
        super().setUp()
        self.home = ensure_home(Path(self.enterContext(tempfile.TemporaryDirectory())))
        self.storage = self.provider()
        self.initialize_interfaces()
