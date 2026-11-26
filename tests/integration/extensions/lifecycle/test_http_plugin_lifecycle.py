from __future__ import annotations

import asyncio
import tempfile
import threading
import unittest
from collections.abc import Callable
from contextlib import closing
from json import dumps
from pathlib import Path
from typing import Any
from unittest.mock import patch

from fastapi.testclient import TestClient
from pydantic import ValidationError
from starlette.requests import Request

from branespace.app.runtime.storage.selection import initialize_selected_core
from branespace.app.server.features.extensions.plugin_management.composition import (
    AppPluginLifecycleCommand,
    AppPluginListReader,
)
from branespace.app.services.extensions.management.lifecycle.admission import (
    PluginLifecycleAdmission,
)
from branespace.bootstrap.home.paths import ensure_home
from branespace.data_layer.sqlite.agents.conversation_turns.provider import (
    SQLiteConversationStorageProvider,
)
from branespace.data_layer.sqlite.database.manager import (
    connect_database,
    database_path,
)
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
from branespace.kernel.domain.governance.http_command_authority import (
    LocalHttpCommandAuthorityDecision,
)
from branespace.kernel.domain.substrate.status import KernelStatus, StatusCheck, StatusState
from branespace.surfaces.http.application.asgi import create_asgi_app
from branespace.surfaces.http.application.runtime_reconciliation import (
    RuntimeRolloverAfterResponseMiddleware,
    arm_runtime_rollover_after_response,
)
from branespace.surfaces.http.application.services import HttpServices
from branespace.surfaces.http.features.extensions.plugin_management.contracts import (
    PluginLifecycleChangeProjection,
    PluginLifecycleCommandRejected,
    PluginListEntryProjection,
)
from branespace.surfaces.http.features.extensions.plugin_management.lifecycle_schemas import (
    PluginLifecycleIdentityRequest,
)
from branespace.surfaces.http.features.extensions.plugin_management.routes import (
    PLUGIN_AGENT_ACTIVITY_CODE,
    post_plugin_enable,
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
    def test_busy_refusal_is_pre_effect_for_every_phase_and_explicit_retry_succeeds(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            home = initialized_home(root)
            sources = root / "plugins"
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
                        with closing(connect_database(database_path(home))) as db:
                            events = SQLiteEventStore(db).list_events()
                        previous_rollovers = list(rollovers)
                        with gate.agent_activity():
                            response = post_transition(client, phase, entry)
                        self.assertEqual(response.status_code, 422, response.text)
                        self.assertEqual(response.json()["detail"], PLUGIN_AGENT_ACTIVITY_CODE)
                        self.assertEqual(response.headers["cache-control"], "no-store")
                        self.assertEqual(client.get("/api/v1/plugins").json(), before)
                        with closing(connect_database(database_path(home))) as db:
                            self.assertEqual(SQLiteEventStore(db).list_events(), events)
                        self.assertEqual(rollovers, previous_rollovers)
                        accepted = post_transition(client, phase, entry)
                        self.assertEqual(accepted.status_code, 200, accepted.text)

    def test_four_routes_share_real_commands_and_preserve_distinct_phases(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home = initialized_home(root)
            with closing(connect_database(database_path(app_home))) as connection:
                initial_events = SQLiteEventStore(connection).list_events()
            source_root = root / "plugins"
            write_manifest(source_root / "http-lifecycle" / "plugin.json")
            client = TestClient(real_route_app(app_home=app_home, source_root=source_root))

            catalog = client.get("/api/v1/plugins")
            source_only = plugin_entry(catalog.json())
            installed = post_transition(client, "install", source_only)
            self.assertEqual(installed.json()["state"], "installed")
            self.assertFalse(installed.json()["runtime_loaded"])
            self.assertEqual(installed.json()["runtime_reconciliation"], "not_required")

            catalog = client.get("/api/v1/plugins")
            installed_entry = plugin_entry(catalog.json())
            enabled = post_transition(client, "enable", installed_entry)
            self.assertEqual(enabled.json()["state"], "enabled")
            self.assertEqual(
                enabled.json()["runtime_reconciliation"],
                "manual_development_restart",
            )

            catalog = client.get("/api/v1/plugins")
            enabled_entry = plugin_entry(catalog.json())
            activated = post_transition(client, "activate", enabled_entry)
            self.assertTrue(activated.json()["activated"])
            self.assertEqual(
                activated.json()["runtime_reconciliation"],
                "manual_development_restart",
            )

            catalog = client.get("/api/v1/plugins")
            activated_entry = plugin_entry(catalog.json())
            self.assertTrue(activated_entry["activated"])
            self.assertFalse(activated_entry["runtime_loaded"])
            disabled = post_transition(client, "disable", activated_entry)
            self.assertEqual(disabled.json()["state"], "disabled")
            self.assertEqual(
                disabled.json()["runtime_reconciliation"],
                "manual_development_restart",
            )

            with closing(connect_database(database_path(app_home))) as connection:
                events = SQLiteEventStore(connection).list_events()
                idempotency_count = connection.execute(
                    "SELECT count(*) FROM command_idempotency"
                ).fetchone()[0]

        self.assertEqual(events[: len(initial_events)], initial_events)
        events = events[len(initial_events) :]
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

    def test_uninstall_ends_only_one_installation_and_reinstall_starts_inactive(self):
        def current(client):
            return plugin_entry(client.get("/api/v1/plugins").json())

        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            home = initialized_home(root)
            sources = root / "plugins"
            manifest = sources / "fixture" / "plugin.json"
            write_manifest(manifest)
            peer_id = "ai.branespace.fixture.peer"
            peer = sources / "peer" / "plugin.json"
            peer.parent.mkdir()
            peer.write_bytes(manifest.read_bytes().replace(PLUGIN_ID.encode(), peer_id.encode()))
            with TestClient(real_route_app(app_home=home, source_root=sources)) as client:
                peer_entry = next(
                    entry
                    for entry in client.get("/api/v1/plugins").json()["entries"]
                    if entry["plugin_id"] == peer_id
                )
                self.assertEqual(
                    client.post(
                        f"/api/v1/plugins/{peer_id}/install",
                        headers=AUTHORIZATION,
                        json=identity_body(peer_entry),
                    ).status_code,
                    200,
                )
                for phase in ("install", "enable", "activate"):
                    self.assertEqual(
                        post_transition(client, phase, current(client)).status_code, 200
                    )
                target = current(client)
                url = f"/api/v1/plugins/{PLUGIN_ID}/uninstall"
                self.assertEqual(client.post(url, json=identity_body(target)).status_code, 401)
                removed = post_transition(client, "uninstall", target)
                self.assertEqual(removed.status_code, 200, removed.text)
                self.assertIsNone(removed.json()["state"])
                self.assertEqual(post_transition(client, "uninstall", target).status_code, 409)
            with TestClient(real_route_app(app_home=home, source_root=sources)) as client:
                entries = client.get("/api/v1/plugins").json()["entries"]
                self.assertTrue(
                    next(row for row in entries if row["plugin_id"] == peer_id)["installed"]
                )
                self.assertFalse(current(client)["installed"])
                self.assertTrue(current(client)["source_discovered"])
                for phase in ("install", "enable"):
                    self.assertEqual(
                        post_transition(client, phase, current(client)).status_code, 200
                    )
                self.assertFalse(current(client)["activated"])
                self.assertFalse(current(client)["installed_release_activated"])
                self.assertTrue(
                    post_transition(client, "activate", current(client)).json()["activated"]
                )
                manifest.unlink()  # Removing a source does not remove its installed row.
                self.assertEqual(
                    post_transition(client, "uninstall", current(client)).status_code, 200
                )
                after = client.get("/api/v1/plugins").json()["entries"]
                self.assertNotIn(PLUGIN_ID, [row["plugin_id"] for row in after])
            with closing(connect_database(database_path(home))) as db:
                history = [
                    event.event_type
                    for event in SQLiteEventStore(db).list_events()
                    if event.payload.get("plugin_id") == PLUGIN_ID
                ]
            self.assertEqual(history.count("kernel.plugin.uninstalled"), 2)
            self.assertEqual(history.count("kernel.plugin.activation.succeeded"), 2)
            self.assertEqual(history[-2:], ["kernel.plugin.disabled", "kernel.plugin.uninstalled"])

    def test_newer_source_preserves_installed_activation_history_only_until_replacement(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home = initialized_home(root)
            source_root = root / "plugins"
            manifest_path = source_root / "http-lifecycle" / "plugin.json"
            write_manifest(manifest_path)
            client = TestClient(real_route_app(app_home=app_home, source_root=source_root))
            for operation in ("install", "enable", "activate"):
                entry = plugin_entry(client.get("/api/v1/plugins").json())
                result = post_transition(client, operation, entry)
                self.assertEqual(result.status_code, 200, result.text)
            entry = plugin_entry(client.get("/api/v1/plugins").json())
            self.assertTrue(entry["activated"])
            self.assertTrue(entry["installed_release_activated"])
            self.assertFalse(entry["runtime_loaded"])

            write_manifest(manifest_path, version="0.2.0")
            for current in (
                client,
                TestClient(real_route_app(app_home=app_home, source_root=source_root)),
            ):
                entry = plugin_entry(current.get("/api/v1/plugins").json())
                self.assertEqual(entry["source_version"], "0.2.0")
                self.assertEqual(entry["lifecycle_version"], "0.1.0")
                self.assertTrue(entry["enabled"])
                self.assertTrue(entry["installed_release_activated"])
                self.assertFalse(entry["activated"])
                self.assertFalse(entry["runtime_loaded"])

            for operation in ("install", "enable"):
                result = post_transition(client, operation, entry)
                self.assertEqual(result.status_code, 200, result.text)
                entry = plugin_entry(client.get("/api/v1/plugins").json())
                self.assertEqual(entry["lifecycle_version"], "0.2.0")
                self.assertFalse(entry["activated"])
                self.assertFalse(entry["installed_release_activated"])
            result = post_transition(client, "activate", entry)
            self.assertEqual(result.status_code, 200, result.text)
            entry = plugin_entry(client.get("/api/v1/plugins").json())
            self.assertTrue(entry["activated"])
            self.assertTrue(entry["installed_release_activated"])

    def test_managed_reconciliation_is_one_shot_for_each_changed_transition(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home = initialized_home(root)
            source_root = root / "plugins"
            write_manifest(source_root / "http-lifecycle" / "plugin.json")
            rollovers: list[str] = []
            client = TestClient(
                real_route_app(
                    app_home=app_home,
                    source_root=source_root,
                    requester=lambda: not rollovers.append("requested"),
                )
            )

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
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home = initialized_home(root)
            source_root = root / "plugins"
            manifest_path = source_root / "http-lifecycle" / "plugin.json"
            write_manifest(manifest_path)
            rollovers: list[str] = []
            client = TestClient(
                real_route_app(
                    app_home=app_home,
                    source_root=source_root,
                    requester=lambda: not rollovers.append("requested"),
                )
            )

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

    def test_rollover_finalizer_runs_after_send_attempt_without_hiding_failures(self) -> None:
        async def exercise(
            *,
            marked: bool,
            fail_send: bool,
            fail_inner: bool = False,
            requester_fails: bool = False,
        ) -> list[str]:
            events: list[str] = []

            async def inner(scope, _receive, send) -> None:
                if marked:
                    arm_runtime_rollover_after_response(scope)
                if fail_inner:
                    events.append("inner_failed")
                    raise RuntimeError("inner failed")
                await send({"type": "http.response.start", "status": 200, "headers": []})
                await send({"type": "http.response.body", "body": b"{}"})

            async def receive() -> dict[str, object]:
                return {"type": "http.disconnect"}

            async def send(message: dict[str, object]) -> None:
                events.append(str(message["type"]))
                if fail_send and message["type"] == "http.response.body":
                    events.append("send_failed")
                    raise RuntimeError("send failed")

            def request_rollover() -> bool:
                events.append("rollover")
                if requester_fails:
                    raise RuntimeError("private requester failure")
                return True

            middleware = RuntimeRolloverAfterResponseMiddleware(inner, requester=request_rollover)
            scope: dict[str, object] = {"type": "http", "state": {}}
            if fail_send or fail_inner:
                expected_failure = "send failed" if fail_send else "inner failed"
                with self.assertRaisesRegex(RuntimeError, expected_failure):
                    await middleware(scope, receive, send)  # type: ignore[arg-type]
            else:
                await middleware(scope, receive, send)  # type: ignore[arg-type]
            return events

        self.assertEqual(
            asyncio.run(exercise(marked=True, fail_send=False)),
            ["http.response.start", "http.response.body", "rollover"],
        )
        self.assertEqual(
            asyncio.run(exercise(marked=True, fail_send=True)),
            ["http.response.start", "http.response.body", "send_failed", "rollover"],
        )
        self.assertEqual(
            asyncio.run(exercise(marked=False, fail_send=True)),
            ["http.response.start", "http.response.body", "send_failed"],
        )
        self.assertEqual(
            asyncio.run(exercise(marked=True, fail_send=False, fail_inner=True)),
            ["inner_failed", "rollover"],
        )
        self.assertEqual(
            asyncio.run(exercise(marked=False, fail_send=False, fail_inner=True)),
            ["inner_failed"],
        )
        with self.assertLogs(
            "branespace.surfaces.http.application.runtime_reconciliation",
            level="ERROR",
        ) as logged:
            requester_failure_events = asyncio.run(
                exercise(marked=True, fail_send=False, requester_fails=True)
            )
            send_and_requester_failure_events = asyncio.run(
                exercise(marked=True, fail_send=True, requester_fails=True)
            )
        self.assertEqual(
            requester_failure_events,
            ["http.response.start", "http.response.body", "rollover"],
        )
        self.assertEqual(
            send_and_requester_failure_events,
            [
                "http.response.start",
                "http.response.body",
                "send_failed",
                "rollover",
            ],
        )
        self.assertNotIn("private requester failure", "\n".join(logged.output))

        app = route_app(command=RecordingLifecycleCommand(), requester=lambda: True)
        from starlette.middleware.base import BaseHTTPMiddleware

        from branespace.surfaces.http.application.update_admission import (
            HttpUpdateAdmissionMiddleware,
        )

        layers = [middleware.cls for middleware in app.user_middleware]
        finalizer = layers.index(RuntimeRolloverAfterResponseMiddleware)
        self.assertLess(layers.index(HttpUpdateAdmissionMiddleware), finalizer)
        self.assertTrue(
            all(
                finalizer < i
                for i, layer in enumerate(layers)
                if issubclass(layer, BaseHTTPMiddleware)
            )
        )

    def test_durable_success_still_requests_rollover_when_response_construction_fails(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home = initialized_home(root)
            source_root = root / "plugins"
            write_manifest(source_root / "http-lifecycle" / "plugin.json")
            rollovers: list[str] = []
            client = TestClient(
                real_route_app(
                    app_home=app_home,
                    source_root=source_root,
                    requester=lambda: not rollovers.append("requested"),
                )
            )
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

    def test_cancelled_route_settles_durable_success_before_requesting_rollover(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home = initialized_home(root)
            with closing(connect_database(database_path(app_home))) as connection:
                initial_events = SQLiteEventStore(connection).list_events()
            source_root = root / "plugins"
            write_manifest(source_root / "http-lifecycle" / "plugin.json")
            delegate = AppPluginLifecycleCommand(
                storage_provider=SQLiteConversationStorageProvider(database_path(app_home)),
                app_home=app_home,
                plugin_source_roots=(source_root,),
            )
            reader = AppPluginListReader(
                storage_provider=SQLiteConversationStorageProvider(database_path(app_home)),
                app_home=app_home,
                plugin_source_roots=(source_root,),
            )
            source_only = lifecycle_entry(reader)
            delegate.install(
                plugin_id=PLUGIN_ID,
                **projection_identity_arguments(source_only),
            )
            installed = lifecycle_entry(reader)
            command = PostcommitBlockingEnableCommand(delegate)
            rollovers: list[str] = []
            services = lifecycle_http_services(
                command=command,
                requester=lambda: not rollovers.append("requested"),
            )

            cancellation = asyncio.run(
                cancel_enable_request_after_worker_signal(
                    services=services,
                    identity=projection_identity_arguments(installed),
                    started=command.committed,
                    release=command.release,
                )
            )

            with closing(connect_database(database_path(app_home))) as connection:
                events = SQLiteEventStore(connection).list_events()

        self.assertEqual(cancellation.args, ("first cancellation",))
        self.assertTrue(command.completed.is_set())
        self.assertEqual(rollovers, ["requested"])
        self.assertEqual(events[: len(initial_events)], initial_events)
        self.assertEqual(
            tuple(event.event_type for event in events[len(initial_events) :]),
            ("kernel.plugin.installed", "kernel.plugin.enabled"),
        )

    def test_cancelled_route_does_not_request_rollover_when_worker_rejects(self) -> None:
        command = BlockingRejectedEnableCommand()
        rollovers: list[str] = []
        services = lifecycle_http_services(
            command=command,
            requester=lambda: not rollovers.append("requested"),
        )

        cancellation = asyncio.run(
            cancel_enable_request_after_worker_signal(
                services=services,
                identity=identity_body(source=False),
                started=command.started,
                release=command.release,
            )
        )

        self.assertEqual(cancellation.args, ("first cancellation",))
        self.assertTrue(command.completed.is_set())
        self.assertEqual(rollovers, [])

    def test_stale_catalog_identity_conflicts_without_a_second_transition(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home = initialized_home(root)
            with closing(connect_database(database_path(app_home))) as connection:
                initial_events = SQLiteEventStore(connection).list_events()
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
        self.assertEqual(events[: len(initial_events)], initial_events)
        self.assertEqual(
            tuple(event.event_type for event in events[len(initial_events) :]),
            ("kernel.plugin.installed",),
        )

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
    initialize_selected_core(app_home)
    return app_home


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


def lifecycle_entry(reader: AppPluginListReader) -> PluginListEntryProjection:
    return next(entry for entry in reader.list_plugins().entries if entry.plugin_id == PLUGIN_ID)


def projection_identity_arguments(
    entry: PluginListEntryProjection,
) -> dict[str, str | None]:
    return {
        "expected_source_version": entry.source_version,
        "expected_source_manifest_digest": entry.source_manifest_digest,
        "expected_lifecycle_version": entry.lifecycle_version,
        "expected_lifecycle_state": entry.lifecycle_state,
    }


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


async def cancel_enable_request_after_worker_signal(
    *,
    services: HttpServices,
    identity: dict[str, str | None],
    started: threading.Event,
    release: threading.Event,
) -> asyncio.CancelledError:
    body = dumps(identity).encode("utf-8")
    body_delivered = False

    async def receive() -> dict[str, object]:
        nonlocal body_delivered
        if body_delivered:
            return {"type": "http.disconnect"}
        body_delivered = True
        return {"type": "http.request", "body": body, "more_body": False}

    async def send(_message: dict[str, object]) -> None:
        raise AssertionError("a cancelled route must not construct a response")

    async def inner(scope, receive, _send) -> None:
        await post_plugin_enable(
            request=Request(scope, receive),
            plugin_id=PLUGIN_ID,
            services=services,
            authorization=[AUTHORIZATION["Authorization"]],
        )

    middleware = RuntimeRolloverAfterResponseMiddleware(
        inner,
        requester=services.request_runtime_rollover,
    )
    scope: dict[str, object] = {
        "type": "http",
        "asgi": {"version": "3.0"},
        "http_version": "1.1",
        "method": "POST",
        "scheme": "http",
        "path": f"/api/v1/plugins/{PLUGIN_ID}/enable",
        "raw_path": f"/api/v1/plugins/{PLUGIN_ID}/enable".encode(),
        "query_string": b"",
        "headers": [],
        "client": ("127.0.0.1", 1),
        "server": ("testserver", 80),
        "state": {},
    }
    route_task = asyncio.create_task(
        middleware(scope, receive, send)  # type: ignore[arg-type]
    )
    loop = asyncio.get_running_loop()
    deadline = loop.time() + 1.0
    try:
        while not started.is_set():
            if route_task.done():
                await route_task
                raise AssertionError("lifecycle route ended before its worker started")
            if loop.time() >= deadline:
                raise AssertionError("lifecycle worker did not start within one second")
            await asyncio.sleep(0.01)

        route_task.cancel("first cancellation")
        await asyncio.sleep(0)
        route_task.cancel("second cancellation")
        await asyncio.sleep(0)
        if route_task.done():
            raise AssertionError("cancelled lifecycle route abandoned active worker")
    finally:
        release.set()

    try:
        await route_task
    except asyncio.CancelledError as error:
        return error
    raise AssertionError("cancelled lifecycle route did not preserve cancellation")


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


class PostcommitBlockingEnableCommand:
    def __init__(self, delegate: AppPluginLifecycleCommand) -> None:
        self._delegate = delegate
        self.committed = threading.Event()
        self.release = threading.Event()
        self.completed = threading.Event()

    def enable(self, **kwargs: Any) -> PluginLifecycleChangeProjection:
        projection = self._delegate.enable(**kwargs)
        self.committed.set()
        try:
            if not self.release.wait(timeout=2.0):
                raise AssertionError("test did not release postcommit lifecycle worker")
            return projection
        finally:
            self.completed.set()


class BlockingRejectedEnableCommand:
    def __init__(self) -> None:
        self.started = threading.Event()
        self.release = threading.Event()
        self.completed = threading.Event()

    def enable(self, **_kwargs: Any) -> object:
        self.started.set()
        try:
            if not self.release.wait(timeout=2.0):
                raise AssertionError("test did not release rejected lifecycle worker")
            raise PluginLifecycleCommandRejected
        finally:
            self.completed.set()


if __name__ == "__main__":
    unittest.main()
