from __future__ import annotations

import tempfile
import unittest
from collections.abc import Callable
from contextlib import closing, contextmanager
from json import dumps
from pathlib import Path
from typing import Any
from unittest.mock import patch

from fastapi.testclient import TestClient
from pydantic import ValidationError

from branespace.app.server.features.extensions.plugin_management.composition import (
    AppPluginLifecycleCommand,
    AppPluginListReader,
)
from branespace.app.services.extensions.management.lifecycle.admission import (
    PluginLifecycleAdmission,
)
from branespace.data_layer.sqlite.agents.conversation_turns.provider import (
    SQLiteConversationStorageProvider,
)
from branespace.data_layer.sqlite.database.manager import (
    database_path,
)
from branespace.kernel.domain.substrate.status import KernelStatus, StatusCheck, StatusState
from branespace.surfaces.http.application.asgi import create_asgi_app
from branespace.surfaces.http.application.services import HttpServices
from branespace.surfaces.http.features.extensions.plugin_management.lifecycle_schemas import (
    PluginLifecycleIdentityRequest,
)
from branespace.surfaces.http.features.extensions.plugin_management.routes import (
    PLUGIN_AGENT_ACTIVITY_CODE,
)
from branespace.surfaces.http.features.extensions.plugin_registry_sources.schemas import (
    PluginAcquisitionInstallRequest,
)
from tests.support.extensions.lifecycle_commands import (
    RecordingLifecycleCommand,
)
from tests.support.extensions.runtime_artifacts import all_events
from tests.support.http.fakes import SimpleAuthorityVerifier as FakeAuthorityVerifier
from tests.support.http.fakes import StaticStatusService
from tests.support.substrate.home import initialized_home

PLUGIN_ID = "ai.branespace.fixture.http_lifecycle"
AUTHORIZATION = {"Authorization": "Bearer local-secret"}


class HttpPluginLifecycleSchemaTests(unittest.TestCase):
    def test_identity_body_is_closed_strict_and_requires_all_four_coordinates(self) -> None:
        accepted = PluginLifecycleIdentityRequest.model_validate(
            {
                "expected_source_version": "0.1.0",
                "expected_source_manifest_digest": "sha256:" + "a" * 64,
                "expected_lifecycle_version": None,
                "expected_lifecycle_state": None,
            }
        )

        self.assertEqual(accepted.expected_source_version, "0.1.0")
        for rejected in (
            {},
            {
                "expected_source_version": "0.1.0",
                "expected_source_manifest_digest": "sha256:" + "a" * 64,
                "expected_lifecycle_version": None,
            },
            {
                "expected_source_version": "0.1.0",
                "expected_source_manifest_digest": "private-sentinel",
                "expected_lifecycle_version": None,
                "expected_lifecycle_state": None,
            },
            {
                "expected_source_version": "0.1.0",
                "expected_source_manifest_digest": "sha256:" + "a" * 64,
                "expected_lifecycle_version": None,
                "expected_lifecycle_state": None,
                "source_root": "/private/sentinel",
            },
        ):
            with self.subTest(rejected=rejected), self.assertRaises(ValidationError):
                PluginLifecycleIdentityRequest.model_validate(rejected)

    def test_registry_starter_replacement_uses_the_same_closed_identity(self) -> None:
        request = dict(plugin_id=PLUGIN_ID, version="0.2.0", expected_revision="rev_" + "b" * 32)
        self.assertIsNone(PluginAcquisitionInstallRequest(**request).replace_starter)
        identity = dict(
            identity_body(), expected_lifecycle_version="0.1.0", expected_lifecycle_state="enabled"
        )
        body = PluginAcquisitionInstallRequest(**request, replace_starter=identity)
        self.assertEqual(body.model_dump()["replace_starter"], identity)
        for invalid in (True, {}, identity | {"bundled_starter": True}):
            with self.assertRaises(ValidationError):
                PluginAcquisitionInstallRequest(**request, replace_starter=invalid)


class HttpPluginLifecycleRouteTests(unittest.TestCase):
    def test_busy_refusal_is_pre_effect_for_every_phase_and_explicit_retry_succeeds(self):
        with _plugin_home() as (home, sources):
            write_manifest(sources / "fixture" / "plugin.json")
            gate = PluginLifecycleAdmission()
            rollovers = []
            command = AppPluginLifecycleCommand(
                storage_provider=SQLiteConversationStorageProvider(database_path(home)),
                app_home=home,
                plugin_source_roots=(sources,),
                lifecycle_admission=gate,
            )
            reader = AppPluginListReader(
                storage_provider=SQLiteConversationStorageProvider(database_path(home)),
                app_home=home,
                plugin_source_roots=(sources,),
            )
            with TestClient(
                route_app(
                    command=command,
                    reader=reader,
                    requester=lambda: not rollovers.append("rollover"),
                )
            ) as client:
                for phase in ("install", "enable", "activate", "disable", "uninstall"):
                    with self.subTest(phase=phase):
                        before = client.get("/api/v1/plugins").json()
                        entry = plugin_entry(before)
                        events = all_events(home)
                        previous_rollovers = list(rollovers)
                        with gate.agent_activity():
                            response = post_transition(client, phase, entry)
                        self.assertEqual(response.status_code, 422, response.text)
                        self.assertEqual(response.json()["detail"], PLUGIN_AGENT_ACTIVITY_CODE)
                        self.assertEqual(response.headers["cache-control"], "no-store")
                        self.assertEqual(client.get("/api/v1/plugins").json(), before)
                        self.assertEqual(all_events(home), events)
                        self.assertEqual(rollovers, previous_rollovers)
                        accepted = post_transition(client, phase, entry)
                        self.assertEqual(accepted.status_code, 200, accepted.text)

    def test_disabled_uninstall_skips_rollover_only_with_complete_mounted_absence(self):
        from dataclasses import replace
        from unittest.mock import Mock

        from branespace.surfaces.http.features.extensions.plugin_management.routes import (
            _runtime_confirms_plugin_absent,
        )
        from branespace.surfaces.http.features.extensions.plugin_runtime.contracts import (
            ActivatedPluginRuntimeIdentityProjection,
        )

        inspection = Mock(
            started=True,
            lifecycle_error=None,
            activation_error=None,
            source_error_count=0,
            source_conflict_count=0,
            activated_plugin_count=0,
            activated_plugin_omitted_count=0,
            activated_plugins=(),
            plugin_results=(),
        )
        services = lifecycle_http_services(
            command=RecordingLifecycleCommand(), requester=lambda: True
        )
        reader = Mock()
        reader.inspect_runtime.return_value = inspection
        services = replace(services, plugin_runtime_inspection_reader=reader)
        self.assertTrue(_runtime_confirms_plugin_absent(services, PLUGIN_ID))
        for field, value in (
            ("activated_plugin_omitted_count", 1),
            ("activated_plugin_count", 1),
            (
                "activated_plugins",
                (ActivatedPluginRuntimeIdentityProjection(PLUGIN_ID, "digest", None),),
            ),
            ("plugin_results", (Mock(plugin_id=PLUGIN_ID, state="loaded"),)),
            ("source_error_count", 1),
            ("started", False),
        ):
            with self.subTest(field=field), patch.object(inspection, field, value):
                self.assertFalse(_runtime_confirms_plugin_absent(services, PLUGIN_ID))
        reader.inspect_runtime.side_effect = RuntimeError("inspection unavailable")
        self.assertFalse(_runtime_confirms_plugin_absent(services, PLUGIN_ID))

    def test_managed_reconciliation_is_one_shot_for_each_changed_transition(self) -> None:
        with _managed_client() as (client, rollovers, _):
            source_only = plugin_entry(client.get("/api/v1/plugins").json())
            installed = post_transition(client, "install", source_only)
            installed_entry = plugin_entry(client.get("/api/v1/plugins").json())
            enabled = post_transition(client, "enable", installed_entry)
            enabled_entry = plugin_entry(client.get("/api/v1/plugins").json())
            enabled_again = post_transition(client, "enable", enabled_entry)

        self.assertEqual(installed.json()["runtime_reconciliation"], "not_required")
        self.assertEqual(enabled.json()["runtime_reconciliation"], "managed_reconnect")
        self.assertEqual(enabled_again.json()["runtime_reconciliation"], "not_required")
        self.assertEqual(rollovers, ["requested"])

    def test_release_replacement_requests_one_managed_reconciliation(self) -> None:
        with _managed_client() as (client, rollovers, manifest_path):
            source_only = plugin_entry(client.get("/api/v1/plugins").json())
            post_transition(client, "install", source_only)
            installed_entry = plugin_entry(client.get("/api/v1/plugins").json())
            post_transition(client, "enable", installed_entry)
            rollovers.clear()

            write_manifest(manifest_path, version="0.2.0")
            replacement_entry = plugin_entry(client.get("/api/v1/plugins").json())
            replaced = post_transition(client, "install", replacement_entry)
            current_entry = plugin_entry(client.get("/api/v1/plugins").json())
            already_installed = post_transition(client, "install", current_entry)

        self.assertTrue(replaced.json()["release_replaced"])
        self.assertFalse(replaced.json()["already_installed"])
        self.assertEqual(replaced.json()["runtime_reconciliation"], "managed_reconnect")
        self.assertFalse(already_installed.json()["release_replaced"])
        self.assertTrue(already_installed.json()["already_installed"])
        self.assertEqual(
            already_installed.json()["runtime_reconciliation"],
            "not_required",
        )
        self.assertEqual(rollovers, ["requested"])

    def test_durable_success_still_requests_rollover_when_response_construction_fails(
        self,
    ) -> None:
        with _managed_client() as (client, rollovers, _):
            source_only = plugin_entry(client.get("/api/v1/plugins").json())
            post_transition(client, "install", source_only)
            installed_entry = plugin_entry(client.get("/api/v1/plugins").json())

            with patch(
                "branespace.surfaces.http.features.extensions.plugin_management.routes."
                "PluginLifecycleChangeResponse.from_projection",
                side_effect=RuntimeError("private response failure"),
            ):
                response = post_transition(client, "enable", installed_entry)

        self.assertEqual(response.status_code, 503)
        self.assertNotIn("private response failure", response.text)
        self.assertEqual(rollovers, ["requested"])

    def test_stale_catalog_identity_conflicts_without_a_second_transition(self) -> None:
        with _catalog_client() as (app_home, initial_events, client):
            stale = plugin_entry(client.get("/api/v1/plugins").json())

            first = post_transition(client, "install", stale)
            conflict = post_transition(client, "install", stale)
            events = all_events(app_home)

        self.assertEqual(first.status_code, 200, first.text)
        self.assertEqual(conflict.status_code, 409, conflict.text)
        self.assertEqual(conflict.headers["cache-control"], "no-store")
        self.assertEqual(events[: len(initial_events)], initial_events)
        self.assertEqual(
            tuple(event.event_type for event in events[len(initial_events) :]),
            ("kernel.plugin.installed",),
        )

    def test_body_is_bounded_strict_and_sanitized_before_command_work(self) -> None:
        command = RecordingLifecycleCommand()
        client = self.enterContext(closing(TestClient(route_app(command=command))))
        extra = client.post(
            f"/api/v1/plugins/{PLUGIN_ID}/install",
            headers=AUTHORIZATION,
            json={**identity_body(source=False), "private-sentinel": "raw"},
        )
        oversized = client.post(
            f"/api/v1/plugins/{PLUGIN_ID}/activate",
            headers=AUTHORIZATION,
            content="{" + " " * 3_000,
        )

        self.assertEqual(extra.status_code, 422)
        self.assertNotIn("private-sentinel", extra.text)
        self.assertNotIn('"raw"', extra.text)
        self.assertEqual(oversized.status_code, 413)
        self.assertEqual(command.calls, [])
        for response in (extra, oversized):
            self.assertEqual(response.headers["cache-control"], "no-store")


@contextmanager
def _plugin_home():
    with tempfile.TemporaryDirectory() as tmpdir:
        root = Path(tmpdir)
        yield initialized_home(root), root / "plugins"


@contextmanager
def _catalog_client():
    with _plugin_home() as (home, sources):
        initial_events = all_events(home)
        write_manifest(sources / "http-lifecycle" / "plugin.json")
        with closing(TestClient(real_route_app(app_home=home, source_root=sources))) as client:
            yield home, initial_events, client


@contextmanager
def _managed_client():
    with _plugin_home() as (app_home, source_root):
        manifest = source_root / "http-lifecycle" / "plugin.json"
        write_manifest(manifest)
        rollovers: list[str] = []
        app = real_route_app(
            app_home=app_home,
            source_root=source_root,
            requester=lambda: not rollovers.append("requested"),
        )
        with closing(TestClient(app)) as client:
            yield client, rollovers, manifest


def write_manifest(path: Path, *, version: str = "0.1.0") -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        dumps(
            {
                "id": PLUGIN_ID,
                "name": "HTTP Lifecycle Fixture",
                "version": version,
                "type": "feature",
                "entrypoints": {"python": "fixture_runtime:Plugin"},
                "capabilities": {"provides": [], "requires": []},
                "brane_types": [],
                "relation_types": [],
                "event_types": [],
                "projections": [],
                "streams": [],
                "migrations": [],
                "settings_schema": {},
            }
        ),
        encoding="utf-8",
    )


def real_route_app(
    *,
    app_home: Path,
    source_root: Path,
    requester: Callable[[], bool] | None = None,
) -> object:
    return route_app(
        command=AppPluginLifecycleCommand(
            storage_provider=SQLiteConversationStorageProvider(database_path(app_home)),
            app_home=app_home,
            plugin_source_roots=(source_root,),
        ),
        reader=AppPluginListReader(
            storage_provider=SQLiteConversationStorageProvider(database_path(app_home)),
            app_home=app_home,
            plugin_source_roots=(source_root,),
        ),
        requester=requester,
    )


def route_app(
    *,
    command: object,
    reader: object | None = None,
    verifier: object | None = None,
    requester: Callable[[], bool] | None = None,
) -> object:
    status = KernelStatus(
        checks=(StatusCheck(name="database", state=StatusState.PASS, detail="ok"),)
    )
    return create_asgi_app(
        services=HttpServices(
            status_service=StaticStatusService(status),
            local_http_command_authority_verifier=verifier or FakeAuthorityVerifier(True),
            plugin_lifecycle_command=command,
            plugin_list_reader=reader,
            request_runtime_rollover=requester,
        )
    )


def plugin_entry(catalog: dict[str, Any]) -> dict[str, Any]:
    return next(entry for entry in catalog["entries"] if entry["plugin_id"] == PLUGIN_ID)


def identity_body(entry: dict[str, Any] | None = None, *, source: bool = True) -> dict[str, Any]:
    if entry is None:
        return {
            "expected_source_version": "0.1.0" if source else None,
            "expected_source_manifest_digest": ("sha256:" + "a" * 64 if source else None),
            "expected_lifecycle_version": None,
            "expected_lifecycle_state": None,
        }
    return {
        "expected_source_version": entry["source_version"],
        "expected_source_manifest_digest": entry["source_manifest_digest"],
        "expected_lifecycle_version": entry["lifecycle_version"],
        "expected_lifecycle_state": entry["lifecycle_state"],
    }


def post_transition(
    client: TestClient,
    operation: str,
    entry: dict[str, Any],
):
    return client.post(
        f"/api/v1/plugins/{PLUGIN_ID}/{operation}",
        headers=AUTHORIZATION,
        json=identity_body(entry),
    )


def lifecycle_http_services(
    *,
    command: object,
    requester: Callable[[], bool],
) -> HttpServices:
    status = KernelStatus(
        checks=(StatusCheck(name="database", state=StatusState.PASS, detail="ok"),)
    )
    return HttpServices(
        status_service=StaticStatusService(status),
        local_http_command_authority_verifier=FakeAuthorityVerifier(True),
        plugin_lifecycle_command=command,
        request_runtime_rollover=requester,
    )


if __name__ == "__main__":
    unittest.main()
