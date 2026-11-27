"""Scheduler registration, settings and reversible background intake lifecycle."""

import asyncio
import os
import tempfile
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from branespace.app.runtime.storage.selection import initialize_selected_core, select_core_storage
from branespace.app.server.features.agents.scheduling.endpoint import AppSchedulerEndpoint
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
from tests.integration.agents.pending_inputs import test_scheduled_tasks as scheduling


class SchedulerPluginTests(unittest.TestCase):
    def test_default_foundation_registers_and_computes_real_calendar_without_execution_services(
        self,
    ):
        with tempfile.TemporaryDirectory() as temp:
            home = ensure_home(Path(temp) / "home")
            initialize_selected_core(home)
            with select_core_storage(home) as selected:
                self.exercise(home, selected.conversation_storage())

    def exercise(self, home, provider):
        repository = Path(__file__).resolve().parents[4]
        external = Path(
            os.environ.get("BRANESPACE_TEST_ENGINE_ROOT", repository.parent / "branespace_plugins")
        )
        roots = (repository / "plugins", external)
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


class SchedulerUpdatePauseTests(unittest.TestCase):
    """Real selected storage; controlled dispatch only at the execution boundary."""

    setUp = scheduling.ScheduledTaskTests.setUp
    save = scheduling.ScheduledTaskTests.save

    def test_definition_schedule_joins_one_get_and_keeps_writer_changes_and_private_authority(self):
        first = self.save()
        with self.service.transaction() as store:
            with patch.object(store.store, "get", wraps=store.store.get) as acquired:
                task = store.schedule_for_definition(first["definition_id"])
            self.assertEqual(acquired.call_args_list, [unittest.mock.call(self.schedule)])
            self.assertEqual(task, store.get(self.schedule))
            changed = store.put(task.advance(state="paused"), previous=task)
            self.assertEqual(store.schedule_for_definition(first["definition_id"]), changed)
            self.assertEqual(store.definition(first["definition_id"])["schedule_id"], self.schedule)
        for mutation in (
            "UPDATE scheduled_tasks SET state='active' WHERE schedule_id=?",
            "DELETE FROM resource_ownerships WHERE resource_id=?",
        ):

            class RollbackProbe(Exception):
                pass

            with (
                self.subTest(mutation=mutation),
                self.assertRaises(RollbackProbe),
                self.service.transaction() as store,
            ):
                store.context.session._connection.execute(mutation, (self.schedule,)).close()
                with self.assertRaises(scheduling.ScheduleConflict):
                    store.schedule_for_definition(first["definition_id"])
                raise RollbackProbe

    def scheduler(self):
        endpoint = AppSchedulerEndpoint(
            home=self.sessions.app_home,
            roots=(),
            mounted=None,
            sessions=SimpleNamespace(_service=self.sessions),
            tools=SimpleNamespace(),
            routing=None,
        )
        endpoint.service = self.service
        self.addCleanup(endpoint.stop)
        return endpoint

    def test_idle_probe_uses_selected_storage_and_preserves_due_work(self):
        provider = scheduling.selected_availability_provider(self.service)
        scheduler = self.scheduler()

        def availability():
            return provider.agent_work_availability(due_at=scheduling.timestamp(self.now)).schedules

        with patch.object(self.service, "work_availability", side_effect=availability):
            scheduler._missed_pending = True
            self.assertTrue(scheduler._idle_work_absent())
            self.assertFalse(scheduler._missed_pending)
            self.save()
            self.now += timedelta(hours=1)
            scheduler._missed_pending = True
            self.assertFalse(scheduler._idle_work_absent())
            self.assertTrue(scheduler._missed_pending)

    def test_ordinary_empty_tick_skips_full_scans_and_consumes_only_observed_jump(self):
        from dataclasses import replace

        self.service.execution = replace(
            self.service.execution,
            provider=scheduling.selected_availability_provider(self.service),
        )
        scheduler = self.scheduler()
        with (
            patch.object(self.service, "reconcile", side_effect=AssertionError("idle reconcile")),
            patch.object(self.service, "claim_due", side_effect=AssertionError("idle claims")),
            patch.object(
                self.service, "advance_missed", side_effect=AssertionError("idle advance")
            ),
        ):
            self.assertTrue(scheduler.tick(advance_missed=True))
            self.assertFalse(scheduler._missed_pending)
            self.assertTrue(scheduler.tick())

    def test_idle_probe_keeps_a_clock_jump_arriving_during_observation(self):
        from branespace.kernel.domain.agents.scheduling.collections import (
            ScheduleWorkAvailability,
        )

        scheduler = self.scheduler()
        entered, release = threading.Event(), threading.Event()

        def availability():
            entered.set()
            if not release.wait(3):
                raise AssertionError("idle observation was not released")
            return ScheduleWorkAvailability(False, False)

        scheduler._tick_active = True
        with (
            ThreadPoolExecutor(max_workers=1) as pool,
            patch.object(self.service, "work_availability", side_effect=availability),
        ):
            observed = pool.submit(scheduler._idle_work_absent)
            try:
                self.assertTrue(entered.wait(2))
                self.assertFalse(scheduler.tick(advance_missed=True))
                release.set()
                self.assertTrue(observed.result(timeout=2))
                self.assertTrue(scheduler._missed_pending)
            finally:
                release.set()
                scheduler._tick_active = False

    def test_idle_probe_preserves_failed_observation_and_local_work(self):
        scheduler = self.scheduler()
        scheduler._missed_pending = True
        with (
            patch.object(
                self.service, "work_availability", side_effect=RuntimeError("unavailable")
            ),
            self.assertRaisesRegex(RuntimeError, "unavailable"),
        ):
            scheduler._idle_work_absent()
        self.assertTrue(scheduler._missed_pending)
        scheduler._futures["local"] = object()
        try:
            with patch.object(self.service, "work_availability", side_effect=AssertionError("I/O")):
                self.assertFalse(scheduler._idle_work_absent())
        finally:
            scheduler._futures.clear()

    def test_idle_update_pause_leaves_due_occurrences_and_storage_untouched(self):
        self.save(once=True)
        self.now += timedelta(hours=1)
        scheduler = self.scheduler()
        before = self.service.snapshot()
        hold = scheduler.pause_for_update()
        with patch.object(self.service, "transaction", side_effect=AssertionError("paused I/O")):
            for _ in range(3):
                scheduler.tick()
                self.assertTrue(scheduler.update_pause_settled(hold))
        self.assertEqual(self.service.snapshot(), before)
        scheduler.resume_after_update(hold)
        with patch.object(self.service, "claim_due", wraps=self.service.claim_due) as claim:
            with patch(
                "branespace.app.server.features.agents.scheduling.endpoint.ScheduledExecution",
                side_effect=RuntimeError("fixture dispatch unavailable"),
            ):
                scheduler.tick()
            claim.assert_called_once()
        task = self.service.snapshot()[0]
        self.assertEqual(len(task["occurrences"]), 1)
        self.assertEqual(task["occurrences"][0]["state"], "outcome_unknown")
        scheduler.tick()
        self.assertEqual(self.service.snapshot(), [task])

    def test_pause_during_claim_preserves_admitted_dispatch_until_settlement(self):
        self.save()
        self.now += timedelta(hours=1)
        scheduler = self.scheduler()
        claim_entered, claim_release = threading.Event(), threading.Event()
        dispatch_entered, dispatch_release = threading.Event(), threading.Event()
        original = self.service.claim_due
        executions = []

        def claim(**kwargs):
            claim_entered.set()
            if not claim_release.wait(3):
                raise AssertionError("claim was not released")
            return original(**kwargs)

        class Execution:
            def __init__(self, owner, occurrence):
                self.owner, self.occurrence = owner, occurrence
                self.closed = False
                executions.append(self)

            def dispatch(self):
                dispatch_entered.set()
                if not dispatch_release.wait(3):
                    raise AssertionError("dispatch was not released")
                self.owner.service.fail(self.occurrence.occurrence_id, "Fixture uncertain outcome.")

            def poll(self):
                pass

            def close(self):
                self.closed = True

        with (
            ThreadPoolExecutor(max_workers=1) as pool,
            patch.object(self.service, "claim_due", side_effect=claim),
            patch(
                "branespace.app.server.features.agents.scheduling.endpoint.ScheduledExecution",
                Execution,
            ),
        ):
            future = pool.submit(scheduler.tick)
            try:
                self.assertTrue(claim_entered.wait(2))
                hold = scheduler.pause_for_update()
                self.assertFalse(scheduler.update_pause_settled(hold))
                claim_release.set()
                self.assertTrue(dispatch_entered.wait(2))
                future.result(timeout=2)
                self.assertFalse(scheduler.update_pause_settled(hold))
                self.assertFalse(executions[0].closed)
                self.now += timedelta(hours=1)
                before = self.service.snapshot()
                scheduler.tick()
                self.assertEqual(self.service.snapshot(), before)
                dispatch_release.set()
                with scheduler._lock:
                    dispatched = tuple(scheduler._futures.values())
                for dispatched_future in dispatched:
                    dispatched_future.result(timeout=2)
                scheduler.tick()
                self.assertTrue(scheduler.update_pause_settled(hold))
                self.assertTrue(executions[0].closed)
                task = self.service.snapshot()[0]
                self.assertEqual(task["state"], "paused")
                self.assertEqual(task["occurrences"][0]["state"], "outcome_unknown")
                scheduler.resume_after_update(hold)
                scheduler.tick()
                self.assertEqual(self.service.snapshot(), [task])
                self.assertEqual(len(executions), 1)
            finally:
                claim_release.set()
                dispatch_release.set()

    def test_unsettled_execution_close_keeps_update_busy(self):
        self.save(once=True)
        self.now += timedelta(hours=1)
        scheduler = self.scheduler()
        (occurrence,) = self.service.claim_due()
        self.service.fail(occurrence.occurrence_id)
        execution = SimpleNamespace(
            occurrence=occurrence,
            poll=lambda: None,
            close=lambda: None,
        )
        scheduler._executions[occurrence.occurrence_id] = execution
        hold = scheduler.pause_for_update()
        with patch.object(execution, "close", side_effect=RuntimeError("still settling")):
            with self.assertRaisesRegex(RuntimeError, "still settling"):
                scheduler.tick()
            self.assertFalse(scheduler.update_pause_settled(hold))
        scheduler.tick()
        self.assertTrue(scheduler.update_pause_settled(hold))

    def test_clock_jump_while_paused_is_applied_before_new_admission(self):
        self.save(once=True)
        scheduler = self.scheduler()
        hold = scheduler.pause_for_update()
        self.now += timedelta(hours=2)
        with patch.object(self.service, "transaction", side_effect=AssertionError("paused I/O")):
            scheduler.tick(advance_missed=True)
            scheduler.tick()
            self.assertTrue(scheduler.update_pause_settled(hold))
        scheduler.resume_after_update(hold)
        scheduler.tick()
        task = self.service.snapshot()[0]
        self.assertEqual(task["state"], "missed")
        self.assertEqual(task["occurrences"], [])

    def test_paused_clock_does_not_clear_an_unresolved_scheduler_error(self):
        scheduler = self.scheduler()
        hold = scheduler.pause_for_update()
        scheduler._error = "Scheduling needs attention. Review active tasks."
        with patch.object(scheduler._stop, "wait", side_effect=(False, True)):
            scheduler._run()
        self.assertEqual(scheduler._error, "Scheduling needs attention. Review active tasks.")
        scheduler.resume_after_update(hold)
        with patch.object(scheduler._stop, "wait", side_effect=(False, True)):
            scheduler._run()
        self.assertIsNone(scheduler._error)

    def test_pause_ownership_cannot_be_reused_or_reverse_shutdown(self):
        first, second = self.scheduler(), self.scheduler()
        hold, foreign = first.pause_for_update(), second.pause_for_update()
        for invalid in (None, object(), foreign):
            with self.assertRaises(RuntimeError):
                first.update_pause_settled(invalid)
            with self.assertRaises(RuntimeError):
                first.resume_after_update(invalid)
        with self.assertRaises(RuntimeError):
            first.pause_for_update()
        with (
            patch.object(self.service, "recover", side_effect=AssertionError("paused recovery")),
            self.assertRaises(RuntimeError),
        ):
            first.start()
        first.resume_after_update(hold)
        later = first.pause_for_update()
        with self.assertRaises(RuntimeError):
            first.resume_after_update(hold)
        self.assertTrue(first.update_pause_settled(later))
        first.begin_shutdown()
        for operation in (
            first.pause_for_update,
            lambda: first.update_pause_settled(later),
            lambda: first.resume_after_update(later),
            first.start,
        ):
            with self.assertRaises(RuntimeError):
                operation()
        second.resume_after_update(foreign)

    def test_pause_during_startup_waits_for_admitted_recovery(self):
        scheduler = self.scheduler()
        entered, release = threading.Event(), threading.Event()
        original = self.service.recover

        def recover():
            entered.set()
            if not release.wait(3):
                raise AssertionError("startup was not released")
            original()

        with (
            ThreadPoolExecutor(max_workers=1) as pool,
            patch.object(self.service, "recover", side_effect=recover),
        ):
            starting = pool.submit(scheduler.start)
            try:
                self.assertTrue(entered.wait(2))
                hold = scheduler.pause_for_update()
                self.assertFalse(scheduler.update_pause_settled(hold))
                release.set()
                starting.result(timeout=2)
                self.assertTrue(scheduler.update_pause_settled(hold))
                self.assertTrue(scheduler._thread.is_alive())
                scheduler.resume_after_update(hold)
            finally:
                release.set()
