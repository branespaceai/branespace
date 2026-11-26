"""Actual lifecycle producers retain selected storage and callback lifetime."""

import os
import sqlite3
import time
import unittest
from contextlib import closing, contextmanager
from dataclasses import replace
from unittest.mock import patch
from uuid import uuid4

from branespace.app.services.extensions.management.lifecycle.commands import (
    activate_plugin,
    enable_plugin,
    install_plugin,
)
from branespace.app.services.extensions.runtime import (
    load_plugin_runtime_providers,
    mount_plugin_runtime,
)
from branespace.app.services.governance.notifications.publication import (
    NotificationPublicationError,
    create_lifecycle_notification_publisher,
)
from branespace.app.services.governance.notifications.storage import notification_session
from branespace.data_layer.sqlite.database.manager import database_path
from tests.integration.substrate.status import test_notification_publication as callbacks
from tests.integration.substrate.status import test_selected_notifications as inbox
from tests.support.extensions.runtime_artifacts import PLUGIN_ID, write_plugin_release

RUNTIME = b"""\
async def on_ready(context):
    context.publish_notification(
        source_key='startup.ready', title='Plugin ready',
        body='The local fixture is ready.', severity='success',
    )

def register(context):
    context.register_app_lifecycle_hook(
        hook_id='startup', signal_name='app.lifecycle.ready', handler=on_ready,
    )
"""


class SelectedLifecycleContract:
    initialize = inbox.SelectedInboxContract.initialize

    def notices(self):
        with notification_session(self.reopen(), readonly=True) as (service, _):
            return service.list_page().items

    def mount(self, *, mounted_home=None):
        root = self.home / "plugins"
        write_plugin_release(
            root,
            version="0.1.0",
            artifact_contents={"runtime.py": RUNTIME},
            declared_paths=("runtime.py",),
        )
        arguments = dict(
            home=self.home,
            plugin_id=PLUGIN_ID,
            command_origin="local.cli",
            storage_provider=self.reopen(),
        )
        install_plugin(plugin_source_roots=(root,), **arguments)
        enable_plugin(**arguments)
        activation = activate_plugin(plugin_source_roots=(root,), **arguments)
        self.assertTrue(activation.activated, activation.failure_code)
        loading = load_plugin_runtime_providers(
            home=self.home,
            plugin_source_roots=(root,),
            storage_provider=self.reopen(),
        )
        self.assertEqual(len(loading.app_lifecycle_hooks), 1)
        mounted = mount_plugin_runtime(
            home=self.home if mounted_home is None else mounted_home,
            loading_result=loading,
            source_roots=(root,),
        )
        self.addAsyncCleanup(mounted.stop)
        return mounted

    async def test_actual_mounted_hook_publishes_to_selected_store_once(self):
        mounted = self.mount()
        self.assertEqual(self.notices(), ())
        first = await mounted.start()
        self.assertEqual(first.delivered_count, 1, first)
        self.assertEqual(first.failed_count, 0)
        self.assertIs(await mounted.start(), first)
        (notice,) = self.notices()
        self.assertEqual(notice.source_id, PLUGIN_ID)
        self.assertEqual(notice.source_kind, "plugin")
        self.assertEqual(notice.title, "Plugin ready")

    async def deliver(self, handler, **kwargs):
        result = await callbacks.NotificationPublicationTests.deliver(
            self,
            handler,
            storage_provider=kwargs.pop("storage_provider", self.reopen()),
            **kwargs,
        )
        return result

    async def test_mounted_provider_remains_captured_when_home_has_no_store(self):
        mounted = self.mount(mounted_home=self.home / "unrelated-home")
        self.assertEqual((await mounted.start()).delivered_count, 1)
        self.assertEqual(len(self.notices()), 1)
        self.assertFalse((self.home / "unrelated-home" / "data").exists())

    async def test_stale_mounted_history_cannot_publish_or_observe_a_current_failure(self):
        mounted = self.mount()
        metadata = mounted.loading_result._publication_metadata
        self.assertIsNotNone(metadata.history)
        foreign = replace(
            metadata.history, identity=replace(metadata.history.identity, store_id=str(uuid4()))
        )
        # Retain a generation whose admitted history differs from the selected
        # store. This is a custody mismatch, not a simulated physical restore.
        mounted._loading_result = replace(
            mounted.loading_result, _publication_metadata=replace(metadata, history=foreign)
        )
        result = await mounted.start()
        self.assertEqual(result.failed_count, 1)
        self.assertEqual(self.notices(), ())
        with self.reopen().session(readonly=True) as storage, storage.read_snapshot():
            self.assertEqual(storage.operational_failures.list_active(), ())

    async def test_failure_observation_and_recovery_stay_on_selected_store(self):
        async def fail(context):
            raise ValueError("synthetic private exception, not evidence")

        async def ready(context):
            context.publish_notification(**callbacks.NOTICE)

        self.assertEqual((await self.deliver(fail)).failed_count, 1)
        with self.reopen().session(readonly=True) as storage, storage.read_snapshot():
            (failure,) = storage.operational_failures.list_active()
            self.assertEqual(failure.observation.plugin_id, callbacks.PLUGIN_ID)
        self.assertEqual((await self.deliver(ready)).delivered_count, 1)
        with self.reopen().session(readonly=True) as storage, storage.read_snapshot():
            self.assertEqual(storage.operational_failures.list_active(), ())
            self.assertEqual(len(storage.operational_failures.history(failure.failure_id)), 2)

    async def test_writer_and_opening_table_contention_decline_without_waiting(self):
        @contextmanager
        def competing_writer():
            if hasattr(self, "destination"):
                with self.reopen().session() as held:
                    yield (
                        held._connection,
                        (
                            ("BEGIN", "SELECT singleton FROM core_write_serialization FOR UPDATE"),
                            ("BEGIN", "LOCK TABLE events IN ACCESS EXCLUSIVE MODE"),
                        ),
                    )
            else:
                # A separate connection holds the lock. Core owns transaction
                # control on its selected SQLite sessions.
                with closing(sqlite3.connect(database_path(self.home))) as connection:
                    yield connection, (("BEGIN IMMEDIATE",), ("BEGIN EXCLUSIVE",))

        async def hook(context):
            with competing_writer() as (connection, statements):
                for commands in statements:
                    for command in commands:
                        connection.execute(command)
                    try:
                        started = time.monotonic()
                        with self.assertRaises(NotificationPublicationError):
                            context.publish_notification(**callbacks.NOTICE)
                        self.assertLess(time.monotonic() - started, 0.5)
                    finally:
                        connection.execute("ROLLBACK")

        self.assertEqual((await self.deliver(hook)).delivered_count, 1)
        self.assertEqual(self.notices(), ())

    async def test_deadline_after_last_participant_check_aborts_publication(self):
        provider = self.reopen()
        reached = []

        class SlowFinalValidation:
            @contextmanager
            def session(self, **kwargs):
                with provider.session(**kwargs) as storage:
                    original = storage.require_participants
                    with patch.object(
                        storage.notifications, "put", wraps=storage.notifications.put
                    ) as put:

                        def check(scope):
                            original(scope)
                            if put.called:
                                reached.append(True)
                                time.sleep(0.3)

                        with patch.object(storage, "require_participants", check):
                            yield storage

        async def hook(context):
            with self.assertRaises(NotificationPublicationError):
                context.publish_notification(**callbacks.NOTICE)

        result = await self.deliver(
            hook,
            storage_provider=SlowFinalValidation(),
            per_hook_timeout_seconds=0.25,
        )
        self.assertEqual(result.delivered_count, 1)
        self.assertEqual(reached, [True])
        self.assertEqual(self.notices(), ())

    async def test_foreign_history_rejects_publication_before_graph_write(self):
        import asyncio

        with self.reopen().session(readonly=True) as storage, storage.read_snapshot():
            history = storage.history.require_current(None)
        publisher, revoke = create_lifecycle_notification_publisher(
            plugin_id=callbacks.PLUGIN_ID,
            manifest_digest=callbacks.RELEASE.manifest_digest,
            runtime_artifact_revision=callbacks.RELEASE.runtime_artifact_revision,
            hook_id="startup",
            signal_name="app.lifecycle.ready",
            deadline=asyncio.get_running_loop().time() + 1,
            storage_provider=self.reopen(),
            expected_history=replace(
                history, identity=replace(history.identity, store_id=str(uuid4()))
            ),
        )
        try:
            with self.assertRaises(NotificationPublicationError):
                publisher(**callbacks.NOTICE)
        finally:
            revoke()
        self.assertEqual(self.notices(), ())

    _callbacks = callbacks.NotificationPublicationTests

    test_host_provenance_is_fixed_and_retained_context_is_revoked = (
        _callbacks.test_host_provenance_is_fixed_and_retained_context_is_revoked
    )
    test_deduplication_is_scoped_to_exact_release_and_hook = (
        _callbacks.test_deduplication_is_scoped_to_exact_release_and_hook
    )
    test_missing_ambiguous_foreign_or_unpinned_release_has_no_publisher = (
        _callbacks.test_missing_ambiguous_foreign_or_unpinned_release_has_no_publisher
    )
    test_attempt_budget_counts_repeated_and_invalid_keys = (
        _callbacks.test_attempt_budget_counts_repeated_and_invalid_keys
    )
    test_failed_callback_revokes_retained_context = (
        _callbacks.test_failed_callback_revokes_retained_context
    )
    test_spawned_task_cannot_publish_after_success = (
        _callbacks.test_spawned_task_cannot_publish_after_success
    )
    test_live_same_loop_task_can_publish_but_other_thread_cannot = (
        _callbacks.test_live_same_loop_task_can_publish_but_other_thread_cannot
    )
    test_timeout_denies_publication_during_cancellation_cleanup = (
        _callbacks.test_timeout_denies_publication_during_cancellation_cleanup
    )
    test_dispatcher_cancellation_revokes_before_propagating = (
        _callbacks.test_dispatcher_cancellation_revokes_before_propagating
    )


class SQLiteLifecycleTests(SelectedLifecycleContract, unittest.IsolatedAsyncioTestCase):
    setUp = inbox.SQLiteInboxTests.setUp
    reopen = inbox.SQLiteInboxTests.reopen


@unittest.skipUnless(
    os.environ.get("BRANESPACE_TEST_POSTGRES_ENV"), "disposable PostgreSQL required"
)
class PostgreSQLLifecycleTests(SelectedLifecycleContract, unittest.IsolatedAsyncioTestCase):
    setUp = inbox.PostgreSQLInboxTests.setUp
    reopen = inbox.PostgreSQLInboxTests.reopen
