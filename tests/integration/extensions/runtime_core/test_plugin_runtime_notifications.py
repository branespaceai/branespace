from __future__ import annotations

import asyncio
import json
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

from branespace.app.runtime.storage.selection import initialize_selected_core
from branespace.app.services.extensions.management.lifecycle.commands import activate_plugin
from branespace.app.services.extensions.management.lifecycle.queries import list_plugins
from branespace.app.services.extensions.runtime import (
    PluginRuntimeLoadState,
    load_plugin_runtime_providers,
    mount_plugin_runtime,
)
from branespace.data_layer.sqlite.database.manager import connect_database, database_path
from branespace.data_layer.sqlite.substrate.notifications.repository import (
    SQLiteNotificationRepository,
)
from branespace.kernel.domain.governance.commands import LOCAL_CLI_COMMAND_ORIGIN
from branespace.kernel.domain.substrate.notifications import PUBLISHED, NotificationPage
from tests.support.extensions.runtime_artifacts import (
    PLUGIN_ID,
    all_events,
    install_enable,
    write_plugin_release,
)


class PluginRuntimeNotificationTests(unittest.TestCase):
    def test_loaded_lifecycle_publishes_one_durable_notice_with_pinned_attribution(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            home = root / ".branespace"
            initialize_selected_core(home)
            source_root = root / "plugins"
            manifest_path = write_plugin_release(
                source_root,
                version="0.1.0",
                artifact_contents={
                    "runtime.py": b"""\
async def on_ready(context):
    context.publish_notification(
        source_key='startup.ready',
        title='Plugin ready',
        body='The local fixture is ready.',
        severity='success',
    )

def register(context):
    context.register_app_lifecycle_hook(
        hook_id='startup',
        signal_name='app.lifecycle.ready',
        handler=on_ready,
    )
""",
                },
                declared_paths=("runtime.py",),
            )

            discovery = list_plugins(home=home, plugin_source_roots=(source_root,))
            self.assertEqual(discovery.source_discovered_count, 1)
            self.assertEqual(self.read_notices(home).items, ())
            install_enable(home, source_root)
            activation = activate_plugin(
                home=home,
                plugin_id=PLUGIN_ID,
                plugin_source_roots=(source_root,),
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                actor_id="test-user",
            )
            self.assertTrue(activation.activated)

            loading = load_plugin_runtime_providers(home=home, plugin_source_roots=(source_root,))
            self.assertEqual(len(loading.plugin_results), 1)
            self.assertIs(loading.plugin_results[0].state, PluginRuntimeLoadState.LOADED)
            self.assertEqual(len(loading.activated_manifest_digests), 1)
            loaded_release = loading.activated_manifest_digests[0]
            self.assertEqual(loaded_release.plugin_id, PLUGIN_ID)
            self.assertIsNotNone(loaded_release.runtime_artifact_revision)
            self.assertEqual(
                loaded_release.runtime_artifact_revision, activation.runtime_artifact_revision
            )
            mounted = mount_plugin_runtime(
                home=home, loading_result=loading, source_roots=(source_root,)
            )
            self.assertEqual(self.read_notices(home).items, ())
            self.assertEqual(
                [event for event in all_events(home) if event.event_type == PUBLISHED], []
            )

            async def start_twice():
                first = await mounted.start()
                return first, await mounted.start()

            first_delivery, repeated_start = asyncio.run(start_twice())
            self.assertEqual(first_delivery.delivered_count, 1, first_delivery)
            self.assertEqual(first_delivery.failed_count, 0)
            self.assertIs(repeated_start, first_delivery)
            published = self.read_notices(home)
            self.assertEqual(len(published.items), 1)
            self.assertEqual(published.unread_count, 1)
            notice = published.items[0]
            self.assertEqual(notice.source_kind, "plugin")
            self.assertEqual(notice.source_id, PLUGIN_ID)
            self.assertTrue(notice.release_id)
            self.assertTrue(notice.source_scope)
            self.assertEqual(notice.title, "Plugin ready")
            self.assertEqual(notice.body, "The local fixture is ready.")
            self.assertEqual(notice.severity, "success")

            # Out-of-band source changes do not replace this already loaded release.
            (manifest_path.parent / "runtime.py").write_text(
                "raise AssertionError('changed source must not execute')\n", encoding="utf-8"
            )
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            manifest["version"] = "0.2.0"
            manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
            another_mount = mount_plugin_runtime(
                home=home, loading_result=loading, source_roots=(source_root,)
            )
            repeated_delivery = asyncio.run(another_mount.start())
            self.assertEqual(repeated_delivery.delivered_count, 1, repeated_delivery)
            self.assertEqual(repeated_delivery.failed_count, 0)
            self.assertEqual(self.read_notices(home), published)
            publication_events = tuple(
                event for event in all_events(home) if event.event_type == PUBLISHED
            )
            self.assertEqual(len(publication_events), 1)
            self.assertEqual(publication_events[0].id, notice.published_event_id)
            self.assertEqual(publication_events[0].actor_id, PLUGIN_ID)
            self.assertEqual(
                publication_events[0].payload["notice"]["release_id"], notice.release_id
            )

    @staticmethod
    def read_notices(home: Path) -> NotificationPage:
        with closing(connect_database(database_path(home))) as connection:
            return SQLiteNotificationRepository(connection).list_page()


if __name__ == "__main__":
    unittest.main()
