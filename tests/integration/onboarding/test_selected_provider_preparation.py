"""Real provider onboarding on a deliberately composed native R&D store."""

import asyncio
import json
import os
import unittest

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
