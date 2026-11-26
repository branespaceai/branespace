from __future__ import annotations

import tempfile
import unittest
from contextlib import ExitStack, closing
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock, patch

from fastapi.testclient import TestClient
from pydantic import ValidationError

from branespace.app.runtime.storage.selection import initialize_selected_core
from branespace.app.server.application.main import create_server_app
from branespace.app.server.features.extensions.plugin_management.composition import (
    AppPluginSettingsService,
)
from branespace.app.services.extensions.management.settings import (
    PluginSettingsInspectResult,
    PluginSettingsListResult,
    PluginSettingsSnapshotResult,
)
from branespace.app.services.extensions.runtime import PluginRuntimeLoadingResult
from branespace.bootstrap.home.paths import ensure_home
from branespace.data_layer.sqlite.database.manager import (
    connect_database,
    database_path,
)
from branespace.kernel.domain.governance.http_command_authority import (
    LocalHttpCommandAuthorityDecision,
)
from branespace.kernel.domain.substrate.status import (
    KernelStatus,
    StatusCheck,
    StatusState,
)
from branespace.surfaces.http.application.asgi import create_asgi_app
from branespace.surfaces.http.application.services import HttpServices
from branespace.surfaces.http.features.extensions.plugin_management.contracts import (
    PluginSettingsListProjection,
    PluginSettingsNotFound,
    PluginSettingsOutcomeUnknown,
    PluginSettingsProjection,
    PluginSettingsReleaseReviewRequired,
    PluginSettingsRevisionConflict,
    PluginSettingsUnavailable,
    PluginSettingsValidationRejected,
)
from branespace.surfaces.http.features.extensions.plugin_management.settings_schemas import (
    PluginSettingsListResponse,
    PluginSettingsReplaceRequest,
    PluginSettingsResponse,
)
from tests.support.http.fakes import StaticStatusService
from tests.support.memory.providers.plugin import (
    MEMORY_SETTINGS_PLUGIN_ID,
    install_enable_activate,
    write_memory_settings_fixture,
)

PLUGIN_ID = "ai.branespace.fixture.memory_settings"
PATH = f"/api/v1/plugin-settings/{PLUGIN_ID}"
AUTHORIZATION = {"Authorization": "Bearer local-secret"}
SETTINGS = {
    "retention_target": {
        "provider_id": "ai.branespace.provider.openai.default",
        "model_id": "gpt-5.5",
    },
    "embedding_target": {
        "provider_id": "ai.branespace.provider.ollama.embedding",
        "model_id": "qwen3-embedding:0.6b",
    },
}


class HttpPluginSettingsSchemaTests(unittest.TestCase):
    def test_request_is_exact_strict_and_requires_explicit_expected_revision(self) -> None:
        accepted = PluginSettingsReplaceRequest.model_validate(
            {"expected_revision": None, "settings": SETTINGS}
        )

        self.assertIsNone(accepted.expected_revision)
        self.assertEqual(accepted.settings, SETTINGS)
        for rejected in (
            {"settings": SETTINGS},
            {"expected_revision": 1, "settings": SETTINGS},
            {"expected_revision": None, "settings": SETTINGS, "plugin_id": PLUGIN_ID},
            {"expected_revision": None, "settings": SETTINGS, "secret": "private"},
            {"expected_revision": None, "settings": SETTINGS, "expected_manifest_digest": ""},
            {"expected_revision": None, "settings": []},
        ):
            with self.subTest(rejected=rejected), self.assertRaises(ValidationError):
                PluginSettingsReplaceRequest.model_validate(rejected)

    def test_response_models_preserve_the_bounded_semantic_snapshot(self) -> None:
        snapshot = plugin_settings_projection()

        exact = PluginSettingsResponse.from_projection(snapshot).model_dump()
        listed = PluginSettingsListResponse.from_projection(
            PluginSettingsListProjection(
                limit=50,
                returned_count=1,
                snapshots=(snapshot,),
            )
        ).model_dump()

        self.assertEqual(
            set(exact),
            {
                "plugin_id",
                "plugin_version",
                "manifest_digest",
                "revision",
                "settings",
                "created_at",
                "updated_at",
            },
        )
        self.assertEqual(exact["settings"], SETTINGS)
        self.assertEqual(set(listed), {"limit", "returned_count", "snapshots"})
        self.assertEqual(listed["snapshots"], (exact,))


class HttpPluginSettingsRouteTests(unittest.TestCase):
    def test_bearer_authority_precedes_malformed_body_path_and_service_work(self) -> None:
        service = FakePluginSettingsService()
        client = TestClient(
            create_plugin_settings_route_app(
                service=service,
                verifier=FakeAuthorityVerifier(allowed=False),
            )
        )

        put = client.put(
            "/api/v1/plugin-settings/%20private-sentinel%20",
            headers=AUTHORIZATION,
            content="raw-secret-sentinel-not-json",
        )
        exact = client.get(
            "/api/v1/plugin-settings/%20private-sentinel%20",
            headers=AUTHORIZATION,
        )
        listed = client.get("/api/v1/plugin-settings?limit=7", headers=AUTHORIZATION)

        for response in (put, exact, listed):
            self.assertEqual(response.status_code, 401)
            self.assertEqual(response.headers["cache-control"], "no-store")
            self.assertNotIn("private-sentinel", response.text)
            self.assertNotIn("raw-secret-sentinel", response.text)
        self.assertEqual(service.calls, [])

    def test_successful_replace_read_and_list_share_the_semantic_snapshot(self) -> None:
        snapshot = plugin_settings_projection()
        service = FakePluginSettingsService(snapshot=snapshot)
        client = TestClient(create_plugin_settings_route_app(service=service))

        replaced = client.put(
            PATH,
            headers=AUTHORIZATION,
            json={"expected_revision": None, "settings": SETTINGS},
        )
        read = client.get(PATH, headers=AUTHORIZATION)
        listed = client.get("/api/v1/plugin-settings?limit=7", headers=AUTHORIZATION)

        self.assertEqual(replaced.status_code, 200, replaced.text)
        self.assertEqual(read.status_code, 200, read.text)
        self.assertEqual(listed.status_code, 200, listed.text)
        self.assertEqual(replaced.json(), read.json())
        self.assertEqual(listed.json()["snapshots"], [read.json()])
        self.assertEqual(listed.json()["limit"], 7)
        self.assertEqual(listed.json()["returned_count"], 1)
        for response in (replaced, read, listed):
            self.assertEqual(response.headers["cache-control"], "no-store")
        self.assertEqual(
            service.calls[0],
            (
                "replace",
                {
                    "plugin_id": PLUGIN_ID,
                    "expected_revision": None,
                    "settings": SETTINGS,
                },
            ),
        )
        self.assertEqual(service.calls[2], ("list", {"limit": 7}))

    def test_replace_needs_no_idempotency_header_and_does_not_forward_one(self) -> None:
        service = FakePluginSettingsService()
        response = TestClient(create_plugin_settings_route_app(service=service)).put(
            PATH,
            headers={**AUTHORIZATION, "Idempotency-Key": "must-not-be-consumed"},
            json={"expected_revision": "revision-1", "settings": SETTINGS},
        )

        self.assertEqual(response.status_code, 200, response.text)
        self.assertNotIn("idempotency", repr(service.calls).lower())
        self.assertEqual(
            service.calls[0][1]["expected_revision"],
            "revision-1",
        )

    def test_replace_dispatches_sync_service_work_through_the_threadpool(self) -> None:
        service = FakePluginSettingsService()

        async def invoke(callable_, **kwargs: Any) -> object:
            return callable_(**kwargs)

        with patch(
            "branespace.surfaces.http.features.extensions.plugin_management.routes.run_in_threadpool",
            new_callable=AsyncMock,
            side_effect=invoke,
        ) as run_in_threadpool:
            response = TestClient(create_plugin_settings_route_app(service=service)).put(
                PATH,
                headers=AUTHORIZATION,
                json={"expected_revision": None, "settings": SETTINGS},
            )

        self.assertEqual(response.status_code, 200, response.text)
        run_in_threadpool.assert_awaited_once()
        self.assertIs(
            run_in_threadpool.await_args.args[0].__self__,
            service,
        )

    def test_strict_body_rejections_are_sanitized_and_no_store(self) -> None:
        service = FakePluginSettingsService()
        client = TestClient(create_plugin_settings_route_app(service=service))

        for body in (
            {"settings": SETTINGS},
            {"expected_revision": None, "settings": SETTINGS, "private-sentinel": "raw"},
            {"expected_revision": None, "settings": []},
        ):
            with self.subTest(body=body):
                response = client.put(PATH, headers=AUTHORIZATION, json=body)
                self.assertEqual(response.status_code, 422)
                self.assertEqual(response.headers["cache-control"], "no-store")
                self.assertNotIn("private-sentinel", response.text)
                self.assertNotIn('"raw"', response.text)
        self.assertEqual(service.calls, [])

    def test_shared_request_validation_errors_remain_no_store(self) -> None:
        service = FakePluginSettingsService()
        client = TestClient(create_plugin_settings_route_app(service=service))

        malformed = client.put(
            PATH,
            headers=AUTHORIZATION,
            content="private-sentinel-not-json",
        )
        padded_revision = client.put(
            PATH,
            headers=AUTHORIZATION,
            json={"expected_revision": " padded-revision", "settings": SETTINGS},
        )

        self.assertEqual(malformed.status_code, 400)
        self.assertEqual(padded_revision.status_code, 422)
        for response in (malformed, padded_revision):
            self.assertEqual(response.headers["cache-control"], "no-store")
            self.assertNotIn("private-sentinel", response.text)
            self.assertNotIn("padded-revision", response.text)
        self.assertEqual(service.calls, [])

    def test_list_limit_is_bounded_only_after_bearer_authority(self) -> None:
        service = FakePluginSettingsService()
        unauthorized = TestClient(
            create_plugin_settings_route_app(
                service=service,
                verifier=FakeAuthorityVerifier(allowed=False),
            )
        ).get(
            "/api/v1/plugin-settings?limit=private-sentinel&limit=2",
            headers=AUTHORIZATION,
        )

        self.assertEqual(unauthorized.status_code, 401)
        self.assertNotIn("private-sentinel", unauthorized.text)
        self.assertEqual(service.calls, [])

        client = TestClient(create_plugin_settings_route_app(service=service))
        for query in ("limit=0", "limit=101", "limit=1.5", "limit=1&limit=2"):
            with self.subTest(query=query):
                response = client.get(
                    f"/api/v1/plugin-settings?{query}",
                    headers=AUTHORIZATION,
                )
                self.assertEqual(response.status_code, 422)
                self.assertEqual(response.headers["cache-control"], "no-store")
        self.assertEqual(service.calls, [])

        accepted = client.get(
            "/api/v1/plugin-settings?limit=100",
            headers=AUTHORIZATION,
        )
        self.assertEqual(accepted.status_code, 200)
        self.assertEqual(service.calls, [("list", {"limit": 100})])

    def test_authenticated_malformed_plugin_id_is_a_validation_rejection(self) -> None:
        service = FakePluginSettingsService()
        client = TestClient(create_plugin_settings_route_app(service=service))

        for method in ("get", "put"):
            with self.subTest(method=method):
                if method == "get":
                    response = client.get(
                        "/api/v1/plugin-settings/invalid%24plugin",
                        headers=AUTHORIZATION,
                    )
                else:
                    response = client.put(
                        "/api/v1/plugin-settings/invalid%24plugin",
                        headers=AUTHORIZATION,
                        content="private-sentinel-not-json",
                    )
                self.assertEqual(response.status_code, 422)
                self.assertEqual(response.headers["cache-control"], "no-store")
                self.assertNotIn("private-sentinel", response.text)
        self.assertEqual(service.calls, [])

    def test_typed_rejections_map_to_bounded_statuses_without_exception_echo(self) -> None:
        cases = (
            ("get", PluginSettingsNotFound("private-sentinel"), 404),
            ("replace", PluginSettingsRevisionConflict("private-sentinel"), 409),
            ("replace", PluginSettingsReleaseReviewRequired("private-sentinel"), 412),
            ("replace", PluginSettingsOutcomeUnknown("private-sentinel"), 503),
            ("replace", PluginSettingsValidationRejected("private-sentinel"), 422),
            ("replace", PluginSettingsUnavailable("private-sentinel"), 503),
            ("list", PluginSettingsUnavailable("private-sentinel"), 503),
        )
        for operation, error, expected_status in cases:
            with self.subTest(operation=operation, error=type(error).__name__):
                service = FakePluginSettingsService(errors={operation: error})
                client = TestClient(create_plugin_settings_route_app(service=service))
                if operation == "get":
                    response = client.get(PATH, headers=AUTHORIZATION)
                elif operation == "list":
                    response = client.get("/api/v1/plugin-settings", headers=AUTHORIZATION)
                else:
                    response = client.put(
                        PATH,
                        headers=AUTHORIZATION,
                        json={"expected_revision": None, "settings": SETTINGS},
                    )
                self.assertEqual(response.status_code, expected_status)
                self.assertEqual(response.headers["cache-control"], "no-store")
                self.assertNotIn("private-sentinel", response.text)

    def test_missing_verifier_and_service_are_no_store_unavailable_rejections(self) -> None:
        missing_verifier = TestClient(
            create_plugin_settings_route_app(service=None, verifier=None)
        ).get("/api/v1/plugin-settings")
        missing_service = TestClient(create_plugin_settings_route_app(service=None)).get(
            "/api/v1/plugin-settings",
            headers=AUTHORIZATION,
        )

        for response in (missing_verifier, missing_service):
            self.assertEqual(response.status_code, 503)
            self.assertEqual(response.headers["cache-control"], "no-store")


class AppPluginSettingsServiceTests(unittest.TestCase):
    def test_adapter_injects_local_http_and_the_exact_sealed_runtime_snapshot(self) -> None:
        runtime_snapshot = PluginRuntimeLoadingResult.empty()
        app_home = Path("/tmp/plugin-settings-http-home")
        source_root = Path("/tmp/plugin-settings-http-sources")
        snapshot = plugin_settings_snapshot_result()
        command = PluginSettingsSnapshotResult(
            plugin_id=snapshot.plugin_id,
            plugin_version=snapshot.plugin_version,
            manifest_digest=snapshot.manifest_digest,
            revision=snapshot.revision,
            settings=snapshot.settings,
            created_at=snapshot.created_at,
            updated_at=snapshot.updated_at,
        )
        storage_provider = object()
        service = AppPluginSettingsService(
            storage_provider=storage_provider,
            app_home=app_home,
            plugin_source_roots=(source_root,),
            runtime_snapshot=runtime_snapshot,
        )

        with (
            patch(
                "branespace.app.server.features.extensions.plugin_management.composition.replace_plugin_settings",
                return_value=command,
            ) as replace,
            patch(
                "branespace.app.server.features.extensions.plugin_management.composition.get_plugin_settings",
                return_value=PluginSettingsInspectResult(
                    app_home=app_home,
                    snapshot=snapshot,
                ),
            ) as get,
            patch(
                "branespace.app.server.features.extensions.plugin_management.composition.list_plugin_settings",
                return_value=PluginSettingsListResult(
                    app_home=app_home,
                    limit=7,
                    returned_count=1,
                    snapshots=(snapshot,),
                ),
            ) as list_settings,
        ):
            replaced = service.replace_plugin_settings(
                plugin_id=PLUGIN_ID,
                expected_revision=None,
                settings=SETTINGS,
            )
            read = service.get_plugin_settings(plugin_id=PLUGIN_ID)
            listed = service.list_plugin_settings(limit=7)

        self.assertEqual(replaced, read)
        self.assertEqual(listed.snapshots, (read,))
        replace.assert_called_once_with(
            home=app_home,
            storage_provider=storage_provider,
            plugin_source_roots=(source_root,),
            plugin_id=PLUGIN_ID,
            settings=SETTINGS,
            expected_revision=None,
            expected_manifest_digest=None,
            command_origin="local.http",
            actor_id=None,
            runtime_snapshot=runtime_snapshot,
        )
        get.assert_called_once_with(
            home=app_home, plugin_id=PLUGIN_ID, storage_provider=storage_provider
        )
        list_settings.assert_called_once_with(
            home=app_home, limit=7, storage_provider=storage_provider
        )

    def test_real_server_composition_uses_revision_cas_without_idempotency_rows(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir, ExitStack() as clients:
            root = Path(tmpdir)
            source_root = root / "plugins"
            write_memory_settings_fixture(source_root)
            app_home = ensure_home(root / ".branespace")
            initialize_selected_core(app_home)
            install_enable_activate(
                app_home,
                plugin_id=MEMORY_SETTINGS_PLUGIN_ID,
                source_roots=(source_root,),
            )
            with patch(
                "branespace.app.server.application.main._generate_http_command_authority_secret",
                return_value="local-secret",
            ):
                app = create_server_app(
                    app_home=app_home,
                    plugin_source_roots=(source_root,),
                )
            client = clients.enter_context(TestClient(app))

            first = client.put(
                PATH,
                headers=AUTHORIZATION,
                json={"expected_revision": None, "settings": SETTINGS},
            )
            self.assertEqual(first.status_code, 200, first.text)
            saved = first.json()
            wrong_release = client.put(
                PATH,
                headers=AUTHORIZATION,
                json={
                    "expected_revision": saved["revision"],
                    "expected_manifest_digest": "sha256:" + "0" * 64,
                    "settings": SETTINGS,
                },
            )
            self.assertEqual(wrong_release.status_code, 409, wrong_release.text)
            self.assertEqual(client.get(PATH, headers=AUTHORIZATION).json(), saved)
            stale = client.put(
                PATH,
                headers=AUTHORIZATION,
                json={"expected_revision": None, "settings": SETTINGS},
            )
            read = client.get(PATH, headers=AUTHORIZATION)
            listed = client.get(
                "/api/v1/plugin-settings?limit=3",
                headers=AUTHORIZATION,
            )
            confirmed = client.put(
                PATH,
                headers=AUTHORIZATION,
                json={
                    "expected_revision": saved["revision"],
                    "expected_manifest_digest": saved["manifest_digest"],
                    "settings": SETTINGS,
                },
            )
            self.assertEqual(confirmed.status_code, 200, confirmed.text)
            self.assertEqual(confirmed.json()["manifest_digest"], saved["manifest_digest"])
            with closing(connect_database(database_path(app_home))) as connection:
                idempotency_count = connection.execute(
                    "SELECT count(*) FROM command_idempotency"
                ).fetchone()[0]

        self.assertEqual(first.status_code, 200, first.text)
        self.assertEqual(stale.status_code, 409, stale.text)
        self.assertEqual(read.status_code, 200, read.text)
        self.assertEqual(listed.status_code, 200, listed.text)
        self.assertEqual(first.json(), read.json())
        self.assertEqual(listed.json()["limit"], 3)
        self.assertEqual(listed.json()["snapshots"], [first.json()])
        self.assertEqual(idempotency_count, 0)
        for response in (first, stale, read, listed):
            self.assertEqual(response.headers["cache-control"], "no-store")


def plugin_settings_projection() -> PluginSettingsProjection:
    return PluginSettingsProjection(
        plugin_id=PLUGIN_ID,
        plugin_version="0.1.0",
        manifest_digest="sha256:" + "a" * 64,
        revision="revision-1",
        settings=SETTINGS,
        created_at="2026-07-18T00:00:00.000Z",
        updated_at="2026-07-18T00:00:00.000Z",
    )


def plugin_settings_snapshot_result() -> PluginSettingsSnapshotResult:
    return PluginSettingsSnapshotResult(
        plugin_id=PLUGIN_ID,
        plugin_version="0.1.0",
        manifest_digest="sha256:" + "a" * 64,
        revision="revision-1",
        settings=SETTINGS,
        created_at="2026-07-18T00:00:00.000Z",
        updated_at="2026-07-18T00:00:00.000Z",
    )


def create_plugin_settings_route_app(
    *,
    service: object | None,
    verifier: object | None = ...,
) -> object:
    status = KernelStatus(
        checks=(StatusCheck(name="database", state=StatusState.PASS, detail="ok"),)
    )
    return create_asgi_app(
        services=HttpServices(
            status_service=StaticStatusService(status),
            local_http_command_authority_verifier=(
                FakeAuthorityVerifier() if verifier is ... else verifier
            ),
            plugin_settings_service=service,
        )
    )


class FakeAuthorityVerifier:
    def __init__(
        self,
        *,
        allowed: bool = True,
        authority_scope: str | None = "local-node:test",
    ) -> None:
        self._allowed = allowed
        self._authority_scope = authority_scope

    @property
    def authority_scope(self) -> str:
        return "local-node:test"

    def verify(
        self,
        *,
        authorization_header: str | None,
    ) -> LocalHttpCommandAuthorityDecision:
        return LocalHttpCommandAuthorityDecision(
            allowed=self._allowed,
            reason="allowed" if self._allowed else "invalid authority",
            authority_scope=self._authority_scope,
        )


class FakePluginSettingsService:
    def __init__(
        self,
        *,
        snapshot: PluginSettingsProjection | None = None,
        errors: dict[str, Exception] | None = None,
    ) -> None:
        self.snapshot = snapshot or plugin_settings_projection()
        self.errors = errors or {}
        self.calls: list[tuple[str, dict[str, Any]]] = []

    def list_plugin_settings(self, *, limit: int) -> PluginSettingsListProjection:
        self.calls.append(("list", {"limit": limit}))
        self._raise_if_configured("list")
        return PluginSettingsListProjection(
            limit=limit,
            returned_count=1,
            snapshots=(self.snapshot,),
        )

    def get_plugin_settings(self, *, plugin_id: str) -> PluginSettingsProjection:
        self.calls.append(("get", {"plugin_id": plugin_id}))
        self._raise_if_configured("get")
        return self.snapshot

    def replace_plugin_settings(self, **kwargs: Any) -> PluginSettingsProjection:
        self.calls.append(("replace", dict(kwargs)))
        self._raise_if_configured("replace")
        return self.snapshot

    def _raise_if_configured(self, operation: str) -> None:
        error = self.errors.get(operation)
        if error is not None:
            raise error


if __name__ == "__main__":
    unittest.main()
