from __future__ import annotations

import tempfile
import unittest
from inspect import Parameter, signature
from pathlib import Path
from textwrap import dedent, indent

from fastapi.testclient import TestClient

from branespace.app.server.application.main import create_server_app
from branespace.app.services.extensions.management.lifecycle.commands import (
    activate_plugin,
    disable_plugin,
    enable_plugin,
    install_plugin,
)
from branespace.kernel.domain.extensions.plugins import PluginLifecycleState
from branespace.kernel.domain.governance.commands import LOCAL_CLI_COMMAND_ORIGIN
from tests.support.extensions.http_plugins import (
    read_plugin_runtime_observation_events,
    write_manifest,
    write_runtime_module,
)
from tests.support.plugins.lifecycle import install_lifecycle_record
from tests.support.substrate.home import initialized_home


def _activated_server(
    root: Path, plugin_id: str, name: str, source: str, *, provides: tuple[str, ...] = ()
):
    app_home = initialized_home(root)
    source_root = root / "plugin-sources"
    plugin_dir = source_root / plugin_id.removeprefix("ai.branespace.")
    manifest_path = plugin_dir / "plugin.json"
    write_runtime_module(plugin_dir, "activated_runtime", dedent(source))
    write_manifest(
        manifest_path,
        plugin_id=plugin_id,
        name=name,
        entrypoints={"python": "activated_runtime:register"},
        provides=provides,
    )
    install_lifecycle_record(
        app_home,
        plugin_id=plugin_id,
        name=name,
        state=PluginLifecycleState.ENABLED,
        source_root=str(source_root),
        manifest_path=str(manifest_path),
    )
    activation = activate_plugin(
        home=app_home,
        plugin_id=plugin_id,
        plugin_source_roots=(source_root,),
        command_origin=LOCAL_CLI_COMMAND_ORIGIN,
    )
    app = create_server_app(app_home=app_home, plugin_source_roots=(source_root,))
    return app, app_home, activation


def _ready_hook(body: str) -> str:
    return f"""async def on_ready(context):
{indent(body, "    ")}

def register(context):
    context.register_app_lifecycle_hook(
        hook_id='startup',
        signal_name='app.lifecycle.ready',
        handler=on_ready,
    )
"""


class HttpPluginSurfaceTests(unittest.TestCase):
    def test_plugin_mutation_commands_require_explicit_command_origin(self) -> None:
        for command in (install_plugin, enable_plugin, disable_plugin, activate_plugin):
            with self.subTest(command=command.__name__):
                command_origin = signature(command).parameters["command_origin"]

                self.assertEqual(command_origin.kind, Parameter.KEYWORD_ONLY)
                self.assertIs(command_origin.default, Parameter.empty)

    def test_malformed_plugin_runtime_observation_fails_hook_without_event(self) -> None:
        self._assert_ready_hook_failure(
            "ai.branespace.fixture.observer",
            "Observer Plugin",
            "context.record_observation(kind='ready', data=[])",
            "data must be a JSON object",
        )

    def _assert_ready_hook_failure(self, plugin_id, name, hook, private_detail):
        from branespace.app.services.extensions.runtime import AppLifecycleHookDeliveryState

        with tempfile.TemporaryDirectory() as tmpdir:
            app, app_home, _ = _activated_server(Path(tmpdir), plugin_id, name, _ready_hook(hook))
            with TestClient(app) as client:
                response = client.get("/api/v1/plugins/runtime")

            self.assertEqual(read_plugin_runtime_observation_events(app_home), ())
            delivery = app.state.plugin_runtime.app_lifecycle_ready_delivery
            self.assertEqual(delivery.delivered_count, 0)
            self.assertEqual(delivery.failed_count, 1)
            self.assertEqual(len(delivery.hook_results), 1)
            self.assertEqual(delivery.hook_results[0].state, AppLifecycleHookDeliveryState.FAILED)
            self.assertEqual(delivery.hook_results[0].detail, "app lifecycle hook failed.")

            self.assertEqual(response.status_code, 200)
            body = response.json()
            self.assertIn("started", body)
            self.assertIn("app_lifecycle_ready_delivery", body)
            self.assertTrue(body["started"])
            reported = body["app_lifecycle_ready_delivery"]
            self.assertEqual(reported["delivered_count"], 0)
            self.assertEqual(reported["failed_count"], 1)
            self.assertEqual(len(reported["hook_results"]), 1)
            self.assertEqual(reported["hook_results"][0]["state"], "failed")
            self.assertEqual(reported["hook_results"][0]["detail"], "app lifecycle hook failed.")
            self.assertNotIn(private_detail, response.text)


if __name__ == "__main__":
    unittest.main()
