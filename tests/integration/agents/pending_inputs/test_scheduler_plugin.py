"""Real plugin loading, replacement-neutral contract and module settings."""

import asyncio
import os
import tempfile
import unittest
from pathlib import Path

from branespace.app.runtime.storage.selection import initialize_selected_core, select_core_storage
from branespace.app.services.agents.scheduling.planner import CalendarPlanner
from branespace.app.services.extensions.management.lifecycle.commands import (
    activate_plugin,
    enable_plugin,
    install_plugin,
)
from branespace.app.services.extensions.management.settings.commands import replace_plugin_settings
from branespace.app.services.extensions.runtime import load_and_mount_plugin_runtime
from branespace.app.services.onboarding.provider_catalog import onboarding_foundations
from branespace.bootstrap.home.paths import ensure_home
from branespace.kernel.domain.governance.commands import LOCAL_CLI_COMMAND_ORIGIN


class SchedulerPluginTests(unittest.TestCase):
    def test_default_foundation_registers_and_computes_real_calendar_without_execution_services(
        self,
    ):
        with tempfile.TemporaryDirectory() as temp:
            home = ensure_home(Path(temp) / "home")
            initialize_selected_core(home)
            self.exercise(home, select_core_storage(home).conversation_storage())

    def exercise(self, home, provider):
        repository = Path(__file__).resolve().parents[4]
        roots = (repository / "plugins", repository.parent / "branespace_plugins")
        plugin = "ai.branespace.scheduler.local"
        self.assertIn(plugin, {f.plugin_id for f in onboarding_foundations()})
        install_plugin(
            home=home,
            plugin_id=plugin,
            plugin_source_roots=roots,
            command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            storage_provider=provider,
        )
        enable_plugin(
            home=home,
            plugin_id=plugin,
            command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            storage_provider=provider,
        )
        activation = activate_plugin(
            home=home,
            plugin_id=plugin,
            plugin_source_roots=roots,
            command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            storage_provider=provider,
        )
        self.assertTrue(activation.activated, activation.failure_detail)
        runtime = load_and_mount_plugin_runtime(
            home=home, plugin_source_roots=roots, storage_provider=provider
        )
        try:
            planner = CalendarPlanner(
                home=home,
                roots=roots,
                mounted=runtime,
                storage_provider=provider,
            )
            (calendar,) = planner.providers()
            self.assertEqual(calendar["conversation_mode"], "new")
            replace_plugin_settings(
                home=home,
                plugin_source_roots=roots,
                plugin_id=plugin,
                settings={"conversation_mode": "reuse"},
                expected_revision=None,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                storage_provider=provider,
                runtime_snapshot=runtime.loading_result,
            )
            self.assertEqual(planner.providers()[0]["conversation_mode"], "reuse")
            rule = dict(
                frequency="daily",
                timezone="Europe/Warsaw",
                hour=2,
                minute=30,
                weekday=0,
                monthday=1,
                once_at="",
            )
            self.assertEqual(
                planner.next(calendar["provider_id"], rule, "2026-03-28T02:00:00Z"),
                "2026-03-30T00:30:00Z",
            )
            with self.assertRaises(ValueError):
                planner.next("absent.scheduler", rule, "2026-03-28T02:00:00Z")
        finally:
            asyncio.run(runtime.stop())


@unittest.skipUnless(
    os.environ.get("BRANESPACE_TEST_POSTGRES_ENV"), "disposable PostgreSQL required"
)
class PostgreSQLSchedulerPluginTests(unittest.TestCase):
    def setUp(self):
        from tests.integration.substrate.persistence.test_conversation_storage import (
            PostgreSQLConversationStorageTests,
        )

        PostgreSQLConversationStorageTests.setUp(self)

    def reopen(self):
        from tests.integration.substrate.persistence.test_conversation_storage import (
            PostgreSQLConversationStorageTests,
        )

        return PostgreSQLConversationStorageTests.reopen(self)

    def test_registered_calendar_and_settings_use_supplied_runtime(self):
        SchedulerPluginTests.exercise(self, self.home, self.provider)
