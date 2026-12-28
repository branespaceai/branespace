"""Composed update holds preserve issued work and exact release ownership."""

import asyncio
import unittest
from types import SimpleNamespace

from branespace.app.server.application.update_preparation import (
    ServerUpdatePreparation,
    ServerUpdatePreparationUnavailable,
)
from branespace.app.services.extensions.management.lifecycle.admission import (
    PluginLifecycleAdmission,
    PluginLifecycleUpdatePaused,
)
from branespace.surfaces.http.application.update_admission import (
    HttpUpdateAdmission,
    HttpUpdateAdmissionUnavailable,
)


class Lane:
    def __init__(self):
        self.hold = None
        self.busy = False
        self.acquisition_fails = self.release_fails = False
        self.releases = 0

    def pause_for_update(self):
        if self.acquisition_fails or self.hold is not None:
            raise RuntimeError("unavailable")
        self.hold = object()
        return self.hold

    def update_pause_settled(self, hold):
        assert hold is self.hold
        return not self.busy

    def resume_after_update(self, hold):
        assert hold is self.hold
        if self.release_fails:
            raise RuntimeError("release unavailable")
        self.hold = None
        self.releases += 1


class Memory(Lane):
    def __init__(self):
        super().__init__()
        self.sealed = False
        self.seal_refused = False

    async def try_pause_for_update(self):
        return None if self.busy else self.pause_for_update()

    def seal_for_update(self, hold):
        assert hold is self.hold
        if self.seal_refused:
            return False
        self.sealed = True
        return True

    def resume_after_update(self, hold):
        super().resume_after_update(hold)
        self.sealed = False


class ServerUpdatePreparationTests(unittest.IsolatedAsyncioTestCase):
    def make_owner(self, *, activity=lambda: False, wait=0.0, start=True):
        self.http = HttpUpdateAdmission()
        self.first, self.second = Lane(), Lane()
        self.memory = Memory()
        self.lifecycle = PluginLifecycleAdmission(has_pending_activity=activity)
        self.computer_busy = False
        self.owner = ServerUpdatePreparation(
            http=self.http,
            owners=(self.first, None, self.second),
            memory=self.memory,
            lifecycle=self.lifecycle,
            computer=SimpleNamespace(has_active_work=lambda: self.computer_busy),
            settlement_wait_seconds=wait,
        )
        if start:
            self.owner.start()
        return self.owner

    def assert_intake_open(self):
        token = self.http._enter("new_work")
        self.http._completed(token)
        with self.lifecycle.agent_activity():
            pass
        self.assertIsNone(self.first.hold)
        self.assertIsNone(self.second.hold)
        self.assertIsNone(self.memory.hold)

    async def test_idle_hold_seals_then_exact_release_restores_intake(self):
        owner = self.make_owner()
        hold = owner.pause_for_update()
        self.assertFalse(owner.update_pause_settled(hold))
        self.assertTrue(await owner.prepare_for_update(hold))
        self.assertTrue(owner.update_pause_settled(hold))
        self.assertTrue(self.memory.sealed)
        for role in ("new_work", "continuation", "observation"):
            with self.subTest(role=role), self.assertRaises(HttpUpdateAdmissionUnavailable):
                self.http._enter(role)
        with self.assertRaises(PluginLifecycleUpdatePaused), self.lifecycle.agent_activity():
            pass
        with self.assertRaises(ServerUpdatePreparationUnavailable):
            owner.resume_after_update(object())
        owner.resume_after_update(hold)
        self.assert_intake_open()
        with self.assertRaises(ServerUpdatePreparationUnavailable):
            owner.update_pause_settled(hold)

    async def test_busy_owner_or_computer_or_memory_postpones_and_restores(self):
        for source in ("first", "computer", "memory"):
            with self.subTest(source=source):
                owner = self.make_owner()
                if source == "computer":
                    self.computer_busy = True
                else:
                    getattr(self, source).busy = True
                hold = owner.pause_for_update()
                self.assertFalse(await owner.prepare_for_update(hold))
                self.assert_intake_open()

    async def test_pending_durable_turn_postpones_without_replaying_it(self):
        owner = self.make_owner(activity=lambda: True)
        hold = owner.pause_for_update()
        self.assertFalse(await owner.prepare_for_update(hold))
        self.assert_intake_open()

    async def test_partial_acquisition_is_released_without_ready_claim(self):
        owner = self.make_owner()
        self.second.acquisition_fails = True
        hold = owner.pause_for_update()
        self.assertFalse(await owner.prepare_for_update(hold))
        self.assertEqual(self.first.releases, 1)
        self.assertEqual(self.second.releases, 0)
        self.assert_intake_open()

    async def test_memory_seal_failure_reopens_http_too(self):
        owner = self.make_owner()
        self.memory.seal_refused = True
        hold = owner.pause_for_update()
        self.assertFalse(await owner.prepare_for_update(hold))
        self.assert_intake_open()

    async def test_activity_probe_failure_releases_and_sanitizes_failure(self):
        def failed():
            raise RuntimeError("private database details")

        owner = self.make_owner(activity=failed)
        hold = owner.pause_for_update()
        with self.assertRaises(ServerUpdatePreparationUnavailable) as caught:
            await owner.prepare_for_update(hold)
        self.assertNotIn("private", str(caught.exception))
        self.assert_intake_open()

    async def test_late_effect_custody_invalidates_final_readiness(self):
        owner = self.make_owner()
        seal = self.memory.seal_for_update

        def seal_with_effect(hold):
            self.computer_busy = True
            return seal(hold)

        self.memory.seal_for_update = seal_with_effect
        hold = owner.pause_for_update()
        self.assertFalse(await owner.prepare_for_update(hold))
        self.assert_intake_open()

    async def test_unstarted_owner_and_concurrent_preparation_are_rejected(self):
        owner = self.make_owner(start=False, wait=0.1)
        with self.assertRaises(ServerUpdatePreparationUnavailable):
            owner.pause_for_update()
        owner.start()
        self.first.busy = True
        hold = owner.pause_for_update()
        task = asyncio.create_task(owner.prepare_for_update(hold))
        await asyncio.sleep(0)
        with self.assertRaises(ServerUpdatePreparationUnavailable):
            await owner.prepare_for_update(hold)
        with self.assertRaises(ServerUpdatePreparationUnavailable):
            owner.pause_for_update()
        self.assertFalse(await task)
        self.assert_intake_open()
