from __future__ import annotations

import asyncio
import tempfile
import time
import unittest
from dataclasses import replace

from branespace.app.runtime.storage.selection import select_core_storage
from branespace.app.services.extensions.runtime.loading.dtos import (
    APP_LIFECYCLE_READY_SIGNAL,
    ActivatedPluginManifestDigest,
    AppLifecycleHookDescriptor,
)
from branespace.app.services.extensions.runtime.mounted.lifecycle import (
    AppLifecycleHookHandlerReference,
    deliver_app_lifecycle_signal,
)
from branespace.app.services.governance.notifications.publication import (
    NotificationPublicationError,
    publish_core_notification,
)
from branespace.app.services.governance.notifications.storage import notification_session
from branespace.data_layer.sqlite.database.manager import connect_database, database_path
from branespace.kernel.domain.substrate.notifications import NotificationEvidence
from tests.support.substrate.home import initialized_home, sqlite_storage_provider

PLUGIN_ID = "ai.branespace.fixture.notices"
RELEASE = ActivatedPluginManifestDigest(
    plugin_id=PLUGIN_ID,
    manifest_digest="sha256:" + "a" * 64,
    runtime_artifact_revision="sha256:" + "b" * 64,
)
NOTICE = {"source_key": "ready", "title": "Ready", "body": "The plugin is ready."}


class NotificationPublicationTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.home = initialized_home(self.enterContext(tempfile.TemporaryDirectory()))
        self.provider = self.enterContext(select_core_storage(self.home)).conversation_storage()
        self.path = database_path(self.home)

    def notices(self):
        with notification_session(self.provider, readonly=True) as (service, _):
            return service.list_page().items

    async def deliver(self, handler, *, releases=(RELEASE,), hook_id="startup", **kwargs):
        return await deliver_app_lifecycle_signal(
            home=kwargs.pop("home", self.home),
            storage_provider=kwargs.pop("storage_provider", self.provider),
            signal_name=APP_LIFECYCLE_READY_SIGNAL,
            descriptors=(
                AppLifecycleHookDescriptor(hook_id, PLUGIN_ID, APP_LIFECYCLE_READY_SIGNAL),
            ),
            handlers=(
                AppLifecycleHookHandlerReference(
                    hook_id, PLUGIN_ID, APP_LIFECYCLE_READY_SIGNAL, handler
                ),
            ),
            activated_manifest_digests=releases,
            **kwargs,
        )

    def test_core_adapter_persists_owner_fact_and_sanitizes_failure(self):
        notice = publish_core_notification(
            "agent.turn",
            "turn-1.completed",
            "Turn finished",
            "The assistant turn completed.",
            "success",
            (NotificationEvidence("job", "job-1"),),
            storage_provider=self.provider,
        )
        self.assertEqual(self.notices(), (notice,))
        self.assertEqual(notice.source_kind, "kernel")
        self.assertEqual(notice.source_scope, "")
        self.assertEqual(notice.release_id, "")
        with self.assertRaisesRegex(
            NotificationPublicationError, "^Local notification publication failed\\.$"
        ):
            publish_core_notification(
                "agent.turn",
                "fact",
                "Title",
                "Body",
                storage_provider=sqlite_storage_provider(self.home / "private-missing-home"),
            )

    async def test_missing_ambiguous_foreign_or_unpinned_release_has_no_publisher(self):
        async def hook(context):
            with self.assertRaises(NotificationPublicationError):
                context.publish_notification(**NOTICE)

        for releases in (
            (),
            (RELEASE, RELEASE),
            (replace(RELEASE, plugin_id="other.plugin"),),
            (replace(RELEASE, runtime_artifact_revision=None),),
        ):
            with self.subTest(releases=releases):
                self.assertEqual((await self.deliver(hook, releases=releases)).delivered_count, 1)
        self.assertEqual((await self.deliver(hook, home=None)).delivered_count, 1)
        self.assertEqual((await self.deliver(hook, storage_provider=None)).delivered_count, 1)
        self.assertEqual(self.notices(), ())

    async def test_timeout_denies_publication_during_cancellation_cleanup(self):
        retained = []
        rejected = []

        async def hook(context):
            retained.append(context)
            try:
                await asyncio.Future()
            finally:
                with self.assertRaises(NotificationPublicationError):
                    context.publish_notification(**NOTICE)
                rejected.append(True)

        result = await self.deliver(hook, per_hook_timeout_seconds=0.01)
        self.assertEqual(result.failed_count, 1)
        self.assertEqual(rejected, [True])
        with self.assertRaises(NotificationPublicationError):
            retained[0].publish_notification(**NOTICE)
        self.assertEqual(self.notices(), ())

    async def test_publication_fails_promptly_for_writer_and_exclusive_open_locks(self):
        connection = connect_database(self.path)
        self.addCleanup(connection.close)

        async def hook(context):
            for mode in ("IMMEDIATE", "EXCLUSIVE"):
                connection.execute(f"BEGIN {mode}")
                try:
                    started = time.monotonic()
                    with self.assertRaises(NotificationPublicationError):
                        context.publish_notification(**NOTICE)
                    self.assertLess(time.monotonic() - started, 0.5)
                finally:
                    connection.execute("ROLLBACK")

        self.assertEqual((await self.deliver(hook)).delivered_count, 1)
        self.assertEqual(self.notices(), ())
