from __future__ import annotations

import asyncio
import shutil
import tempfile
import time
import unittest
from dataclasses import replace
from pathlib import Path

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
    notification_service_for_connection,
    publish_core_notification,
)
from branespace.data_layer.sqlite.database.manager import (
    SQLiteDatabaseSessionFactory,
    connect_database,
    database_path,
    load_migrations,
    run_migrations,
)
from branespace.kernel.domain.substrate.notifications import NotificationEvidence

PLUGIN_ID = "ai.branespace.fixture.notices"
RELEASE = ActivatedPluginManifestDigest(
    plugin_id=PLUGIN_ID,
    manifest_digest="sha256:" + "a" * 64,
    runtime_artifact_revision="sha256:" + "b" * 64,
)
NOTICE = {"source_key": "ready", "title": "Ready", "body": "The plugin is ready."}


class NotificationPublicationTests(unittest.IsolatedAsyncioTestCase):
    @classmethod
    def setUpClass(cls):
        directory = tempfile.TemporaryDirectory()
        cls.addClassCleanup(directory.cleanup)
        cls.baseline = Path(directory.name) / "baseline.sqlite3"
        connection = connect_database(cls.baseline)
        try:
            run_migrations(connection, load_migrations())
        finally:
            connection.close()

    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.home = Path(directory.name)
        self.path = database_path(self.home)
        self.path.parent.mkdir(parents=True)
        shutil.copyfile(self.baseline, self.path)

    def notices(self):
        with SQLiteDatabaseSessionFactory(self.path).readonly() as connection:
            service, _, _ = notification_service_for_connection(connection)
            return service.list_page().items

    async def deliver(self, handler, *, releases=(RELEASE,), hook_id="startup", **kwargs):
        return await deliver_app_lifecycle_signal(
            home=kwargs.pop("home", self.home),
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
            self.home,
            "agent.turn",
            "turn-1.completed",
            "Turn finished",
            "The assistant turn completed.",
            "success",
            (NotificationEvidence("job", "job-1"),),
        )
        self.assertEqual(self.notices(), (notice,))
        self.assertEqual(notice.source_kind, "kernel")
        self.assertEqual(notice.source_scope, "")
        self.assertEqual(notice.release_id, "")
        with self.assertRaisesRegex(
            NotificationPublicationError, "^Local notification publication failed\\.$"
        ):
            publish_core_notification(
                self.home / "private-missing-home", "agent.turn", "fact", "Title", "Body"
            )

    async def test_host_provenance_is_fixed_and_retained_context_is_revoked(self):
        retained = []

        async def hook(context):
            retained.append(context)
            for extra in (
                {"source_id": "another.plugin"},
                {"release_id": "forged"},
                {"evidence": ()},
            ):
                with self.assertRaises(TypeError):
                    context.publish_notification(**NOTICE, **extra)
            # Even mutation through Python's low-level escape hatch cannot
            # change the publisher's captured host attribution.
            object.__setattr__(context, "hook_plugin_id", "another.plugin")
            object.__setattr__(context, "hook_id", "another-hook")
            first = context.publish_notification(**NOTICE)
            self.assertEqual(context.publish_notification(**NOTICE), first)
            with self.assertRaises(NotificationPublicationError):
                context.publish_notification(**{**NOTICE, "body": "Changed facts"})

        self.assertEqual((await self.deliver(hook)).delivered_count, 1)
        (notice,) = self.notices()
        self.assertEqual(notice.source_kind, "plugin")
        self.assertEqual(notice.source_id, PLUGIN_ID)
        self.assertTrue(notice.release_id.startswith("sha256:"))
        self.assertTrue(notice.source_scope.startswith("sha256:"))
        with self.assertRaises(NotificationPublicationError):
            retained[0].publish_notification(**NOTICE)
        self.assertEqual(len(self.notices()), 1)

    async def test_deduplication_is_scoped_to_exact_release_and_hook(self):
        async def hook(context):
            context.publish_notification(**NOTICE)

        await self.deliver(hook)
        await self.deliver(hook)
        await self.deliver(hook, hook_id="another-hook")
        await self.deliver(
            hook, releases=(replace(RELEASE, runtime_artifact_revision="sha256:" + "c" * 64),)
        )
        notices = self.notices()
        self.assertEqual(len(notices), 3)
        self.assertEqual(len({notice.release_id for notice in notices}), 2)
        self.assertEqual(len({notice.source_scope for notice in notices}), 2)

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
        self.assertEqual(self.notices(), ())

    async def test_attempt_budget_counts_repeated_and_invalid_keys(self):
        async def hook(context):
            for _ in range(15):
                with self.assertRaises(NotificationPublicationError):
                    context.publish_notification(**{**NOTICE, "source_key": "x" * 129})
            context.publish_notification(**NOTICE)
            with self.assertRaisesRegex(NotificationPublicationError, "limit reached"):
                context.publish_notification(**NOTICE)

        self.assertEqual((await self.deliver(hook)).delivered_count, 1)
        self.assertEqual(len(self.notices()), 1)

    async def test_failed_callback_revokes_retained_context(self):
        retained = []

        async def hook(context):
            retained.append(context)
            raise ValueError("private failure details")

        self.assertEqual((await self.deliver(hook)).failed_count, 1)
        with self.assertRaises(NotificationPublicationError):
            retained[0].publish_notification(**NOTICE)
        self.assertEqual(self.notices(), ())

    async def test_spawned_task_cannot_publish_after_success(self):
        resume = asyncio.Event()
        spawned = []

        async def hook(context):
            async def late():
                await resume.wait()
                return context.publish_notification(**NOTICE)

            spawned.append(asyncio.create_task(late()))

        self.assertEqual((await self.deliver(hook)).delivered_count, 1)
        resume.set()
        with self.assertRaises(NotificationPublicationError):
            await spawned[0]
        self.assertEqual(self.notices(), ())

    async def test_live_same_loop_task_can_publish_but_other_thread_cannot(self):
        async def hook(context):
            with self.assertRaises(NotificationPublicationError):
                await asyncio.to_thread(context.publish_notification, **NOTICE)

            async def live():
                return context.publish_notification(**NOTICE)

            await asyncio.create_task(live())

        self.assertEqual((await self.deliver(hook)).delivered_count, 1)
        self.assertEqual(len(self.notices()), 1)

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

    async def test_dispatcher_cancellation_revokes_before_propagating(self):
        entered = asyncio.Event()
        retained = []

        async def hook(context):
            retained.append(context)
            entered.set()
            await asyncio.Future()

        delivery = asyncio.create_task(self.deliver(hook))
        await entered.wait()
        delivery.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await delivery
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

    async def test_nonfinite_delivery_budget_does_not_disable_lifetime_bound(self):
        async def hook(context):
            self.fail("invalid budget must not dispatch")

        for budget in (float("nan"), float("inf")):
            with self.assertRaises(ValueError):
                await self.deliver(hook, per_hook_timeout_seconds=budget)
