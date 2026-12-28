"""Managed-client ownership races and an explicit local TLS context-join rehearsal."""

import asyncio
import os
import threading
import unittest
from contextlib import ExitStack, asynccontextmanager
from types import SimpleNamespace
from unittest.mock import patch

from branespace.app.runtime.managed.client import ManagedClientError
from branespace.app.server.features.governance.local_access import queue as owner_module


class Sessions:
    def __init__(self):
        self.armed = True
        self.claimed = 0

    def is_armed(self, arm):
        return self.armed

    def disarm_queue(self, arm):
        self.armed = False

    @asynccontextmanager
    async def claim_queue(self, arm):
        if not self.armed:
            raise RuntimeError("Synthetic closed arm")
        self.claimed += 1
        yield SimpleNamespace(context=object(), client=object(), binding=arm.binding)


class ManagedQueueOwnerTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.sessions = Sessions()
        self.owner = owner_module.AppManagedQueueEndpoint(
            home=None,
            storage_provider=object(),
            shell_origin="https://shell.test",
            sessions=self.sessions,
            mounted_runtime=None,
            plugin_source_roots=(),
            vault=object(),
        )
        self.key = ("context", "conversation")
        self.arm = SimpleNamespace(
            binding=SimpleNamespace(
                control_revision=3,
                node_id="node",
                enrollment_event_id="enrollment",
                origin_binding_id="binding",
                origin_binding_revision=2,
                node_revision=1,
            )
        )
        self.owner._arms[self.key] = self.arm
        self.head = SimpleNamespace(
            state="pending",
            node_id="node",
            enrollment_event_id="enrollment",
            input_id="input",
            position=1,
            revision=1,
        )
        self.page = SimpleNamespace(
            control=SimpleNamespace(paused=False, revision=3),
            active_turn_id=None,
            inputs=[self.head],
        )
        self.node = SimpleNamespace(
            binding_id="binding", revision=2, node_id="node", node_revision=1
        )
        self.prepares, self.promotions, self.finishes, self.unknowns, self.holds = 0, 0, 0, 0, []
        self.error = None
        self.after_promote = lambda: None
        self.entered, self.release = threading.Event(), threading.Event()
        self.finished = threading.Event()
        self.block_finish = False
        self.finish_state = "completed"
        self.list_error_after_finish = None
        self.block_list, self.block_prepare = False, False
        self.list_entered, self.list_release = asyncio.Event(), asyncio.Event()
        owner = self

        class Prepared:
            def promotion_payload(self):
                return {"synthetic": "closed exact request"}

            def node_authorization(self):
                return "synthetic bound node proof"

            def observe_unknown(self):
                owner.unknowns += 1

            def finish(self, *args, **kwargs):
                owner.finishes += 1
                owner.entered.set()
                if owner.block_finish and not owner.release.wait(5):
                    raise AssertionError("Synthetic accepted effect never released")
                owner.page.inputs = []
                owner.finished.set()
                return {"state": owner.finish_state}, object()

        class Client:
            def __init__(self, *args, **kwargs):
                self.guard = kwargs.get("new_work_guard")

            async def list(self, conversation_id):
                if owner.block_list:
                    owner.list_entered.set()
                    await owner.list_release.wait()
                if owner.finishes and owner.list_error_after_finish is not None:
                    raise owner.list_error_after_finish
                return owner.page

            async def detail(self, conversation_id, input_id):
                return SimpleNamespace(input=owner.head)

            async def promote(self, *args, **kwargs):
                if self.guard is not None:
                    self.guard()
                owner.promotions += 1
                if owner.error is not None:
                    raise owner.error
                owner.after_promote()
                return SimpleNamespace(accepted={"synthetic": "accepted exact assignment"})

            async def hold(self, *args, **kwargs):
                owner.holds.append(kwargs["reason"])

        def prepare(**kwargs):
            self.prepares += 1
            if self.block_prepare:
                self.entered.set()
                if not self.release.wait(5):
                    raise AssertionError("Synthetic preparation never released")
            return Prepared()

        patches = self.enterContext(ExitStack())
        self.held_slots = ExitStack()
        self.addAsyncCleanup(self.close_owner)
        for target, value in (
            ("ManagedQueueClient", Client),
            ("read_active_local_node_binding", lambda **kwargs: self.node),
            ("prepare_managed_input", prepare),
        ):
            patches.enter_context(patch.object(owner_module, target, value))

    async def close_owner(self):
        # Release fixture waits without yielding to another claim before shutdown.
        self.list_release.set()
        self.release.set()
        self.held_slots.close()
        await self.owner.close()

    async def step(self):
        async with self.sessions.claim_queue(self.arm) as claim:
            await self.owner._step(self.key, self.arm, claim)

    async def test_active_direct_turn_waits_without_preparation_or_vault_attempt(self):
        self.page.active_turn_id = "current turn"
        await self.step()
        self.assertEqual((self.prepares, self.promotions), (0, 0))
        self.assertTrue(self.sessions.armed)

    async def test_control_revision_change_stops_before_preparing_an_attempt(self):
        self.page.control.revision = 4
        await self.step()
        self.assertFalse(self.sessions.armed)
        self.assertEqual((self.prepares, self.promotions), (0, 0))

    async def test_lost_ack_stays_unknown_and_never_enters_engine(self):
        self.error = ManagedClientError("outcome_unknown")
        with self.assertRaises(ManagedClientError) as error:
            await self.step()
        self.assertIs(error.exception, self.error)
        self.assertEqual(
            (self.prepares, self.promotions, self.finishes, self.unknowns), (1, 1, 0, 1)
        )
        self.assertEqual(self.holds, ["acceptance_unknown"])
        self.assertFalse(self.sessions.armed)

    async def test_definitive_refusal_holds_without_inventing_an_unknown_effect(self):
        self.error = ManagedClientError("authentication_required")
        with self.assertRaises(ManagedClientError):
            await self.step()
        self.assertEqual(
            (self.prepares, self.promotions, self.finishes, self.unknowns), (1, 1, 0, 0)
        )
        self.assertEqual(self.holds, ["prepared_refused"])

    async def test_known_failed_completion_is_not_rewritten_when_later_inspection_loses_login(self):
        self.finish_state = "failed"
        self.list_error_after_finish = ManagedClientError("authentication_required")
        await self.step()
        self.assertEqual((self.finishes, self.unknowns), (1, 0))
        self.assertEqual(self.holds, [])
        self.assertFalse(self.sessions.armed)

    async def test_disarmed_or_replaced_arm_after_head_read_never_prepares(self):
        self.block_list = True
        task = asyncio.create_task(self.step())
        try:
            await asyncio.wait_for(self.list_entered.wait(), 2)
        except BaseException:
            # This direct probe is outside the owner roster and still blocked on list.
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
            raise
        self.owner._arms[self.key] = object()
        self.list_release.set()
        with self.assertRaises(ManagedClientError):
            await task
        self.assertEqual((self.prepares, self.promotions, self.finishes), (0, 0, 0))

    async def wait_until(self, condition):
        async def wait():
            while not condition():
                await asyncio.sleep(0.005)

        await asyncio.wait_for(wait(), 3)

    async def test_update_hold_drains_issued_engine_and_preserves_resumed_queue(self):
        self.block_finish = True
        self.owner._start(self.key)
        self.assertTrue(await asyncio.to_thread(self.entered.wait, 2))
        hold = self.owner.pause_for_update()
        self.assertFalse(self.owner.update_pause_settled(hold))
        self.release.set()
        await self.wait_until(lambda: self.owner.update_pause_settled(hold))
        self.assertTrue(self.sessions.armed)
        self.assertEqual((self.prepares, self.promotions, self.finishes), (1, 1, 1))
        claimed = self.sessions.claimed
        self.page.inputs = [self.head]
        await asyncio.sleep(0.55)
        self.assertEqual(self.sessions.claimed, claimed)
        self.assertEqual(self.promotions, 1)
        self.owner.resume_after_update(hold)
        await self.wait_until(lambda: self.finishes == 2)
        self.assertEqual((self.prepares, self.promotions, self.finishes), (2, 2, 2))

    async def test_cancelled_worker_cannot_prove_native_work_has_finished(self):
        self.block_finish = True
        self.owner._start(self.key)
        self.assertTrue(await asyncio.to_thread(self.entered.wait, 2))
        hold = self.owner.pause_for_update()
        worker = self.owner._workers[self.key]
        worker.cancel()
        await asyncio.gather(worker, return_exceptions=True)
        self.assertFalse(self.finished.is_set())
        for operation in (
            self.owner.pause_for_update,
            lambda: self.owner.update_pause_settled(hold),
            lambda: self.owner.resume_after_update(hold),
        ):
            with self.assertRaises(RuntimeError):
                operation()
        self.release.set()
        self.assertTrue(await asyncio.to_thread(self.finished.wait, 2))
        self.assertEqual((self.prepares, self.promotions, self.finishes), (1, 1, 1))

    async def test_release_does_not_restore_an_arm_revoked_during_the_hold(self):
        hold = self.owner.pause_for_update()
        self.owner._start(self.key)
        await asyncio.sleep(0)
        self.sessions.disarm_queue(self.arm)
        self.assertTrue(self.owner.update_pause_settled(hold))
        self.owner.resume_after_update(hold)
        await self.wait_until(lambda: not self.owner._workers)
        self.assertEqual((self.prepares, self.promotions, self.finishes), (0, 0, 0))
        self.assertFalse(self.owner._arms)
        self.assertFalse(self.sessions.armed)


class ManagedClientUpdateCompositionTests(unittest.TestCase):
    pass


@unittest.skipUnless(
    os.environ.get("BRANESPACE_TEST_ENGINE_ROOT"), "explicit Engine source not supplied"
)
class ManagedContextUpdateWorkflowTests(unittest.TestCase):
    def test_native_context_join_publishes_once_while_an_update_hold_waits(self):
        import tempfile
        from pathlib import Path
        from uuid import uuid4

        from branespace.app.services.governance.identity.context_join import ManagedContextJoin
        from branespace.app.services.governance.identity.contexts import inspect_managed_contexts
        from tests.integration.agents.pending_inputs import (
            test_managed_queue_execution as execution,
        )
        from tests.support.plugins.lifecycle import initialized_home
        from tests.support.substrate.home import sqlite_storage_provider

        fixture = execution.SQLiteManagedQueueExecutionTests()
        fixture.addCleanup = self.addCleanup
        fixture.setUp()
        home = initialized_home(Path(self.enterContext(tempfile.TemporaryDirectory())))
        storage = sqlite_storage_provider(home)
        owner = ManagedContextJoin(
            home=home, storage_provider=storage, opener=fixture.open_login_browser
        )

        async def scenario():
            try:
                attempt = str(uuid4())
                await owner.start(
                    attempt_id=attempt,
                    action="join",
                    configuration=fixture.context.configuration,
                    configuration_digest=fixture.context.configuration.digest,
                )
                hold = owner.pause_for_update()
                self.assertFalse(owner.update_pause_settled(hold))
                deadline = asyncio.get_running_loop().time() + 15
                while owner.inspect(attempt_id=attempt)["state"] not in {"ready", "failed"}:
                    self.assertLess(asyncio.get_running_loop().time(), deadline)
                    await asyncio.sleep(0.01)
                self.assertEqual(owner.inspect(attempt_id=attempt)["state"], "ready")
                self.assertFalse(owner.update_pause_settled(hold))
                result = await owner.complete(attempt_id=attempt)
                self.assertEqual(result["state"], "completed")
                self.assertTrue(owner.update_pause_settled(hold))
                saved = inspect_managed_contexts(
                    home=home, storage_provider=storage, command_origin="local.cli"
                )
                self.assertEqual(len(saved), 1)
                self.assertEqual(saved[0].payload(), result["context"])
                self.assertEqual(await owner.complete(attempt_id=attempt), result)
                owner.resume_after_update(hold)
            finally:
                await owner.close()

        asyncio.run(scenario())
