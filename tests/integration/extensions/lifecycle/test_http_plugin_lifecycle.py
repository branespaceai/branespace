from __future__ import annotations

import tempfile
import unittest
from contextlib import closing
from json import dumps
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient
from pydantic import ValidationError

from branespace.app.server.features.plugin_management.composition import (
    AppPluginLifecycleCommand,
    AppPluginListReader,
)
from branespace.bootstrap.home.paths import ensure_home
from branespace.data_layer.sqlite.database.manager import (
    connect_database,
    database_path,
    initialize_database,
)
from branespace.data_layer.sqlite.events.store import SQLiteEventStore
from branespace.kernel.domain.governance.http_command_authority import (
    LocalHttpCommandAuthorityDecision,
)
from branespace.kernel.domain.substrate.status import KernelStatus, StatusCheck, StatusState
from branespace.surfaces.http.application.asgi import create_asgi_app
from branespace.surfaces.http.application.services import HttpServices
from branespace.surfaces.http.features.plugin_management.lifecycle_schemas import (
    PluginLifecycleIdentityRequest,
)
from tests.support.http.fakes import StaticStatusService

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


class HttpPluginLifecycleRouteTests(unittest.TestCase):
    def test_four_routes_share_real_commands_and_preserve_distinct_phases(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home = initialized_home(root)
            source_root = root / "plugins"
            write_manifest(source_root / "http-lifecycle" / "plugin.json")
            client = TestClient(real_route_app(app_home=app_home, source_root=source_root))

            catalog = client.get("/api/v1/plugins")
            source_only = plugin_entry(catalog.json())
            installed = post_transition(client, "install", source_only)
            self.assertEqual(installed.json()["state"], "installed")
            self.assertFalse(installed.json()["runtime_loaded"])

            catalog = client.get("/api/v1/plugins")
            installed_entry = plugin_entry(catalog.json())
            enabled = post_transition(client, "enable", installed_entry)
            self.assertEqual(enabled.json()["state"], "enabled")
            self.assertTrue(enabled.json()["runtime_restart_required"])

            catalog = client.get("/api/v1/plugins")
            enabled_entry = plugin_entry(catalog.json())
            activated = post_transition(client, "activate", enabled_entry)
            self.assertTrue(activated.json()["activated"])
            self.assertTrue(activated.json()["runtime_restart_required"])

            catalog = client.get("/api/v1/plugins")
            activated_entry = plugin_entry(catalog.json())
            self.assertTrue(activated_entry["activated"])
            self.assertFalse(activated_entry["runtime_loaded"])
            disabled = post_transition(client, "disable", activated_entry)
            self.assertEqual(disabled.json()["state"], "disabled")
            self.assertTrue(disabled.json()["runtime_restart_required"])

            with closing(connect_database(database_path(app_home))) as connection:
                events = SQLiteEventStore(connection).list_events()
                idempotency_count = connection.execute(
                    "SELECT count(*) FROM command_idempotency"
                ).fetchone()[0]

        self.assertEqual(
            tuple(event.event_type for event in events),
            (
                "kernel.plugin.installed",
                "kernel.plugin.enabled",
                "kernel.plugin.activation.succeeded",
                "kernel.plugin.disabled",
            ),
        )
        self.assertEqual({event.actor_id for event in events}, {"local.node.operator"})
        self.assertEqual(idempotency_count, 0)
        for response in (installed, enabled, activated, disabled):
            self.assertEqual(response.status_code, 200, response.text)
            self.assertEqual(response.headers["cache-control"], "no-store")

    def test_stale_catalog_identity_conflicts_without_a_second_transition(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home = initialized_home(root)
            source_root = root / "plugins"
            write_manifest(source_root / "http-lifecycle" / "plugin.json")
            client = TestClient(real_route_app(app_home=app_home, source_root=source_root))
            stale = plugin_entry(client.get("/api/v1/plugins").json())

            first = post_transition(client, "install", stale)
            conflict = post_transition(client, "install", stale)
            with closing(connect_database(database_path(app_home))) as connection:
                events = SQLiteEventStore(connection).list_events()

        self.assertEqual(first.status_code, 200, first.text)
        self.assertEqual(conflict.status_code, 409, conflict.text)
        self.assertEqual(conflict.headers["cache-control"], "no-store")
        self.assertEqual(tuple(event.event_type for event in events), ("kernel.plugin.installed",))

    def test_authority_precedes_path_body_and_command_work(self) -> None:
        command = RecordingLifecycleCommand()
        denied = TestClient(route_app(command=command, verifier=FakeAuthorityVerifier(False)))
        unauthorized = denied.post(
            "/api/v1/plugins/private%24sentinel/install",
            headers=AUTHORIZATION,
            content="private-sentinel-not-json",
        )

        allowed = TestClient(route_app(command=command))
        duplicate = allowed.post(
            f"/api/v1/plugins/{PLUGIN_ID}/install",
            headers=[
                ("Authorization", "Bearer local-secret"),
                ("Authorization", "Bearer second-secret"),
            ],
            json=identity_body(source=False),
        )

        self.assertEqual(unauthorized.status_code, 401)
        self.assertNotIn("private-sentinel", unauthorized.text)
        self.assertEqual(duplicate.status_code, 401)
        self.assertEqual(command.calls, [])
        for response in (unauthorized, duplicate):
            self.assertEqual(response.headers["cache-control"], "no-store")

    def test_body_is_bounded_strict_and_sanitized_before_command_work(self) -> None:
        command = RecordingLifecycleCommand()
        client = TestClient(route_app(command=command))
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


def initialized_home(root: Path) -> Path:
    app_home = ensure_home(root / ".branespace")
    initialize_database(app_home)
    return app_home


def write_manifest(path: Path) -> None:
    path.parent.mkdir(parents=True)
    path.write_text(
        dumps(
            {
                "id": PLUGIN_ID,
                "name": "HTTP Lifecycle Fixture",
                "version": "0.1.0",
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


def real_route_app(*, app_home: Path, source_root: Path) -> object:
    return route_app(
        command=AppPluginLifecycleCommand(
            app_home=app_home,
            plugin_source_roots=(source_root,),
        ),
        reader=AppPluginListReader(
            app_home=app_home,
            plugin_source_roots=(source_root,),
        ),
    )


def route_app(
    *,
    command: object,
    reader: object | None = None,
    verifier: object | None = None,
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
        )
    )


def plugin_entry(catalog: dict[str, Any]) -> dict[str, Any]:
    return next(entry for entry in catalog["entries"] if entry["plugin_id"] == PLUGIN_ID)


def identity_body(entry: dict[str, Any] | None = None, *, source: bool = True) -> dict[str, Any]:
    if entry is None:
        return {
            "expected_source_version": "0.1.0" if source else None,
            "expected_source_manifest_digest": (
                "sha256:" + "a" * 64 if source else None
            ),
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


class FakeAuthorityVerifier:
    def __init__(self, allowed: bool) -> None:
        self._allowed = allowed

    def verify(
        self,
        *,
        authorization_header: str | None,
    ) -> LocalHttpCommandAuthorityDecision:
        return LocalHttpCommandAuthorityDecision(
            allowed=self._allowed,
            reason="allowed" if self._allowed else "authority rejected",
            authority_scope="local-node:test" if self._allowed else None,
        )


class RecordingLifecycleCommand:
    def __init__(self) -> None:
        self.calls: list[tuple[str, dict[str, Any]]] = []

    def install(self, **kwargs: Any) -> object:
        self.calls.append(("install", kwargs))
        raise AssertionError("command must not be reached")

    def enable(self, **kwargs: Any) -> object:
        self.calls.append(("enable", kwargs))
        raise AssertionError("command must not be reached")

    def disable(self, **kwargs: Any) -> object:
        self.calls.append(("disable", kwargs))
        raise AssertionError("command must not be reached")

    def activate(self, **kwargs: Any) -> object:
        self.calls.append(("activate", kwargs))
        raise AssertionError("command must not be reached")


if __name__ == "__main__":
    unittest.main()
