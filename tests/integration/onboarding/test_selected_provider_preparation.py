"""Real provider onboarding on a deliberately composed native R&D store."""

import asyncio
import json
import os
import tempfile
import threading
import tomllib
import unittest
from contextlib import ExitStack, contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from fastapi.testclient import TestClient

from branespace.app.server.features.models.composition import AppModelProviderOptionsReader
from branespace.app.server.features.onboarding.composition import (
    AppOnboardingCommand,
    AppOnboardingReader,
)
from branespace.app.services.extensions.runtime import load_and_mount_plugin_runtime
from branespace.app.services.models.provider_options import (
    list_model_provider_options_from_mounted_runtime,
)
from branespace.app.services.onboarding.storage import OnboardingStorage
from branespace.kernel.domain.substrate.status import KernelStatus
from branespace.surfaces.http.application.asgi import create_asgi_app
from branespace.surfaces.http.application.services import HttpServices
from tests.integration.onboarding import test_first_run_runtime_expansion as fixture
from tests.integration.substrate.status import test_selected_notifications as native
from tests.support.http.fakes import FakeAuthorityVerifier, StaticStatusService
from tests.support.secrets.recording_vault import RecordingReadWriteVault


class FirstRunCatalogTests(unittest.TestCase):
    def test_development_group_covers_relevance_plugin_dependencies(self):
        with (fixture.REPOSITORY_ROOT / "pyproject.toml").open("rb") as source:
            group = tomllib.load(source)["dependency-groups"]["plugin-tests"]
        plugin = fixture.EXTERNAL_PLUGIN_SOURCE_ROOT / "relevance.local_vector" / "pyproject.toml"
        with plugin.open("rb") as source:
            required = tomllib.load(source)["project"]["dependencies"]
        self.assertLessEqual(set(required), set(group))

    def test_catalog_stages_only_the_computer_provider_for_the_host(self):
        for host, family in (("darwin", "macos"), ("linux", "linux"), ("win32", "windows")):
            with (
                self.subTest(host=host),
                tempfile.TemporaryDirectory() as directory,
                patch(
                    "branespace.app.runtime.computer.platforms.sys", SimpleNamespace(platform=host)
                ),
            ):
                roots = fixture.stage_first_run_bundle_catalogs(Path(directory))
                (computer_root,) = (root for root in roots if root.name == "computer")
                ids = [
                    json.loads(manifest.read_bytes())["id"]
                    for manifest in computer_root.glob("*/plugin.json")
                ]
                self.assertEqual(ids, [f"ai.branespace.provider.computer.local_{family}"])


class SelectedProviderPreparationContract:
    def arrange(self):
        self.roots = fixture.stage_first_run_bundle_catalogs(self.home / "catalogs")
        self.mounted = load_and_mount_plugin_runtime(
            home=self.home, plugin_source_roots=self.roots, storage_provider=self.provider
        )
        self.addCleanup(lambda: asyncio.run(self.mounted.stop()))

    def client(self, *, allow_preparation=True, provider=None):
        # Explicit test composition exercises the consumer before general startup
        # eligibility. Neither production selection nor its admission gate changes.
        context = OnboardingStorage(
            self.provider if provider is None else provider,
            _full_apply_allowed=allow_preparation,
        )
        shared = dict(
            app_home=self.home, plugin_source_roots=self.roots, mounted_runtime=self.mounted
        )
        return TestClient(
            create_asgi_app(
                services=HttpServices(
                    status_service=StaticStatusService(KernelStatus(checks=())),
                    local_http_command_authority_verifier=FakeAuthorityVerifier(),
                    onboarding_reader=AppOnboardingReader(**shared, storage_context=context),
                    onboarding_command=AppOnboardingCommand(**shared, storage_context=context),
                    model_provider_options_reader=AppModelProviderOptionsReader(**shared),
                )
            )
        )

    def snapshot(self, provider=None):
        provider = self.provider if provider is None else provider
        with provider.session(readonly=True) as session, session.read_snapshot():
            return session.events.list_events(), session.connections.list_records()

    def prepare(self, client, url, *, authorized=True, settings=None):
        return client.post(
            "/api/v1/onboarding/prepare-provider",
            headers=fixture.AUTHORIZATION if authorized else {},
            json={
                "provider_key": "ollama",
                "settings": {"base_url": url} if settings is None else settings,
                "secret_values": {},
            },
        )

    def assert_models(self, client):
        for provider_id in (
            fixture.OLLAMA_INFERENCE_PROVIDER_ID,
            fixture.OLLAMA_EMBEDDING_PROVIDER_ID,
        ):
            response = client.get(
                "/api/v1/model-provider-options/" + provider_id, headers=fixture.AUTHORIZATION
            )
            self.assertEqual(response.status_code, 200, response.text)
            self.assertEqual(response.json()["options"][0]["model_id"], fixture.MODEL_ID)

    def test_prepare_expands_selected_runtime_and_discovers_models_without_restart(self):
        self.arrange()
        with fixture.ollama_fixture() as url, self.client() as client:
            response = self.prepare(client, url)
            self.assertEqual(response.status_code, 200, response.text)
            self.assertFalse(response.json()["restart_required"])
            self.assertIn(
                f"runtime:{fixture.OLLAMA_PLUGIN_ID}:loaded", response.json()["completed_steps"]
            )
            self.assert_models(client)

    def test_repeated_preparation_reuses_connection_and_restart_retains_discovery(self):
        self.arrange()
        with fixture.ollama_fixture() as url:
            with self.client() as client:
                response = self.prepare(client, url)
                self.assertEqual(response.status_code, 200, response.text)
                records = self.snapshot()[1]
                self.assertEqual(len(records), 1)
                response = self.prepare(client, url, settings={})
                self.assertEqual(response.status_code, 200, response.text)
                self.assertEqual(self.snapshot()[1], records)
                self.assert_models(client)
            asyncio.run(self.mounted.stop())
            self.provider = self.reopen()
            self.mounted = load_and_mount_plugin_runtime(
                home=self.home, plugin_source_roots=self.roots, storage_provider=self.provider
            )
            with self.client() as client:
                self.assert_models(client)
            self.assertEqual(self.snapshot()[1], records)

    def test_preparation_requires_authentication_and_admitted_storage_before_writes(self):
        self.arrange()
        before = self.snapshot()
        with self.client() as client:
            response = self.prepare(client, "http://127.0.0.1:9", authorized=False)
            self.assertEqual(response.status_code, 401, response.text)
        with self.client(allow_preparation=False) as client:
            response = self.prepare(client, "http://127.0.0.1:9")
            self.assertEqual(response.status_code, 422, response.text)
            self.assertEqual(response.json()["failure_code"], "onboarding_storage_unavailable")
            self.assertEqual(response.json()["completed_steps"], [])
        self.assertEqual(self.snapshot(), before)

    def test_changed_release_requires_review_and_preserves_working_connection(self):
        self.arrange()
        with fixture.ollama_fixture() as url, self.client() as client:
            response = self.prepare(client, url)
            self.assertEqual(response.status_code, 200, response.text)
            before = self.snapshot()
            generation = self.mounted.loading_result
            path = self.roots[1] / "provider.ollama/plugin.json"
            manifest = json.loads(path.read_text())
            manifest["version"] = "999.0.0"
            path.write_text(json.dumps(manifest))
            response = self.prepare(client, "http://127.0.0.1:9")
            self.assertEqual(response.status_code, 422, response.text)
            self.assertEqual(response.json()["failure_code"], "plugin_release_review_required")
            self.assertEqual(response.json()["completed_steps"], [])
            self.assertEqual(self.snapshot(), before)
            self.assertIs(self.mounted.loading_result, generation)
            self.assert_models(client)

    def test_foreign_store_cannot_mutate_configuration_for_this_mounted_runtime(self):
        self.arrange()
        other = type(self)(methodName=self._testMethodName)
        self.addCleanup(other.doCleanups)
        other.setUp()
        before = self.snapshot()
        foreign_before = self.snapshot(other.provider)
        with self.client(provider=other.provider) as client:
            response = self.prepare(client, "http://127.0.0.1:9")
            self.assertEqual(response.status_code, 422, response.text)
            self.assertEqual(response.json()["completed_steps"], [])
        self.assertEqual(self.snapshot(), before)
        self.assertEqual(self.snapshot(other.provider), foreign_before)

    def test_model_discovery_accepts_reopened_store_and_rejects_foreign_history(self):
        self.arrange()
        other = type(self)(methodName=self._testMethodName)
        self.addCleanup(other.doCleanups)
        other.setUp()
        other.roots = self.roots
        other.mounted = load_and_mount_plugin_runtime(
            home=other.home, plugin_source_roots=other.roots, storage_provider=other.provider
        )
        other.addCleanup(lambda: asyncio.run(other.mounted.stop()))
        with fixture.ollama_fixture() as url, self.client() as client:
            response = self.prepare(client, url)
            self.assertEqual(response.status_code, 200, response.text)
            with other.client() as foreign_client:
                response = other.prepare(foreign_client, url)
                self.assertEqual(response.status_code, 200, response.text)
                other.assert_models(foreign_client)
            before = self.snapshot()
            foreign_before = self.snapshot(other.provider)
            for provider, expected in ((self.reopen(), "ready"), (other.provider, "unavailable")):
                with self.subTest(expected=expected):
                    result = list_model_provider_options_from_mounted_runtime(
                        home=self.home,
                        plugin_source_roots=self.roots,
                        mounted_runtime=self.mounted,
                        provider_id=fixture.OLLAMA_INFERENCE_PROVIDER_ID,
                        storage_provider=provider,
                    )
                    self.assertEqual(result.state, expected, result.reason)
                    if expected == "ready":
                        self.assertEqual(result.options[0].model_id, fixture.MODEL_ID)
                    else:
                        self.assertEqual(result.options, ())
            self.assertEqual(self.snapshot(), before)
            self.assertEqual(self.snapshot(other.provider), foreign_before)


class SQLiteProviderPreparationTests(SelectedProviderPreparationContract, unittest.TestCase):
    setUp = native.SQLiteInboxTests.setUp
    initialize = native.SelectedInboxContract.initialize
    reopen = native.SQLiteInboxTests.reopen


@unittest.skipUnless(
    os.environ.get("BRANESPACE_TEST_POSTGRES_ENV"), "disposable PostgreSQL required"
)
class PostgreSQLProviderPreparationTests(SelectedProviderPreparationContract, unittest.TestCase):
    setUp = native.PostgreSQLInboxTests.setUp
    initialize = native.SelectedInboxContract.initialize
    reopen = native.PostgreSQLInboxTests.reopen


class VllmFirstRunTests(unittest.TestCase):
    def test_authenticated_local_catalog_and_fresh_profiles_survive_restart(self):
        with (
            tempfile.TemporaryDirectory() as directory,
            vllm_fixture() as (url, requests),
            fixture.ollama_fixture() as embedding_url,
            ExitStack() as stack,
        ):
            root = Path(directory)
            home = fixture.ensure_home(root / "home")
            fixture.initialize_database(home)
            sources = fixture.stage_first_run_bundle_catalogs(root / "bundle")
            vllm_source = Path(
                os.environ.get(
                    "BRANESPACE_TEST_VLLM_ROOT",
                    fixture.EXTERNAL_PLUGIN_SOURCE_ROOT / "provider.vllm",
                )
            )
            vllm_catalog = root / "vllm"
            fixture.stage_manifest_plugin(vllm_source, vllm_catalog / "provider.vllm")
            sources = (*sources, vllm_catalog)
            vault = RecordingReadWriteVault()
            for owner in (
                "branespace.app.server.application.main",
                "branespace.app.services.governance.connections.lifecycle.onboarding",
                "branespace.app.services.models.provider_account_catalog.queries",
            ):
                stack.enter_context(
                    patch(f"{owner}.default_secret_vault_registry", return_value=vault)
                )
            stack.enter_context(
                patch(
                    "branespace.app.server.application.main._generate_http_command_authority_secret",
                    return_value="local-secret",
                )
            )
            with TestClient(
                fixture.create_server_app(app_home=home, plugin_source_roots=sources)
            ) as client:
                status = client.get("/api/v1/onboarding", headers=fixture.AUTHORIZATION)
                self.assertEqual(status.status_code, 200, status.text)
                provider = fixture.provider(status.json(), "vllm")
                self.assertEqual(provider["kind"], "local")
                schema = provider["connection_settings_schema"]
                self.assertEqual(schema["properties"]["authentication_required"]["type"], "boolean")
                self.assertFalse(schema["properties"]["authentication_required"]["default"])
                self.assertFalse(provider["connection_secret_requirements"]["api_key"]["required"])
                prepared = client.post(
                    "/api/v1/onboarding/prepare-provider",
                    headers=fixture.AUTHORIZATION,
                    json={
                        "provider_key": "vllm",
                        "settings": {
                            "base_url": url,
                            "authentication_required": True,
                        },
                        "secret_values": {"api_key": VLLM_TEST_KEY},
                    },
                )
                self.assertEqual(prepared.status_code, 200, prepared.text)
                self.assertFalse(prepared.json()["restart_required"])
                self.assertIn(
                    "runtime:ai.branespace.provider.vllm:loaded", prepared.json()["completed_steps"]
                )
                self.assertEqual(requests, [])
                self.assertNotIn(VLLM_TEST_KEY, prepared.text)
                self.assertEqual(vault.read_refs, [])
                options = client.get(
                    "/api/v1/model-provider-options/ai.branespace.provider.vllm.local",
                    headers=fixture.AUTHORIZATION,
                )
                self.assertEqual(options.status_code, 200, options.text)
                self.assertEqual(options.json()["options"], [])
                self.assertEqual(requests, [])
                self.assertEqual(vault.read_refs, [])
                self.assert_catalog(client)
                self.assertEqual(requests, [("GET", "/v1/models", True)])
                self.assertTrue(vault.read_refs)
                applied = client.post(
                    "/api/v1/onboarding/apply",
                    headers=fixture.AUTHORIZATION,
                    json={
                        "inference": {
                            "provider_key": "vllm",
                            "model_id": VLLM_TEST_MODEL,
                            "settings": {},
                            "secret_values": {},
                        },
                        "embedding": {
                            "provider_key": "ollama",
                            "model_id": fixture.MODEL_ID,
                            "settings": {"base_url": embedding_url},
                            "secret_values": {},
                        },
                    },
                )
                self.assertEqual(applied.status_code, 200, applied.text)
                self.assertFalse(applied.json()["restart_required"])
                fixture.assert_compaction_foundation(self, client)
            with TestClient(
                fixture.create_server_app(app_home=home, plugin_source_roots=sources)
            ) as client:
                status = client.get("/api/v1/onboarding", headers=fixture.AUTHORIZATION)
                self.assertEqual(status.status_code, 200, status.text)
                self.assertEqual(status.json()["readiness_state"], "ready")
                self.assertEqual(status.json()["default_inference"]["provider_key"], "vllm")
                fixture.assert_compaction_foundation(self, client)
                self.assert_catalog(client)
            self.assertTrue(
                all(
                    method == "GET" and path == "/v1/models" and authenticated
                    for method, path, authenticated in requests
                )
            )

    def assert_catalog(self, client):
        response = client.post(
            "/api/v1/model-provider-account-catalog/ai.branespace.provider.vllm.local/query",
            headers=fixture.AUTHORIZATION,
            json={"max_models": 100},
        )
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()["provider_class"], "local_runtime")
        self.assertEqual(response.json()["data_egress_class"], "local_process")
        self.assertEqual(response.json()["models"][0]["model_id"], VLLM_TEST_MODEL)
        self.assertEqual(response.json()["models"][0]["classification"], "account_available")
        self.assertEqual(
            response.json()["models"][0]["context_facts"]["context_window_tokens"], 65536
        )
        self.assertNotIn(VLLM_TEST_KEY, response.text)


VLLM_TEST_KEY = "disposable-vllm-fixture-key"
VLLM_TEST_MODEL = "served/model"


@contextmanager
def vllm_fixture():
    requests = []

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            authenticated = self.headers.get("Authorization") == f"Bearer {VLLM_TEST_KEY}"
            requests.append(("GET", self.path, authenticated))
            if self.path != "/v1/models" or not authenticated:
                self.send_error(401)
                return
            payload = json.dumps(
                {
                    "object": "list",
                    "data": [
                        {
                            "id": VLLM_TEST_MODEL,
                            "object": "model",
                            "owned_by": "vllm",
                            "max_model_len": 65536,
                        }
                    ],
                }
            ).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

        def do_POST(self):
            requests.append(("POST", self.path, False))
            self.send_error(405)

        def log_message(self, *_args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_port}", requests
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)
