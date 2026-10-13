"""Origin coordinator races with bounded owner doubles, not an Engine proof.

Native queue/identity/transport and actual Engine behavior have separate tests.
These scenarios isolate the ordering that must hold across those real owners.
"""

import asyncio
import threading
import unittest
from contextlib import asynccontextmanager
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

        for target, value in (
            ("ManagedQueueClient", Client),
            ("read_active_local_node_binding", lambda **kwargs: self.node),
            ("prepare_managed_input", prepare),
        ):
            patcher = patch.object(owner_module, target, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        self.addCleanup(self.release.set)
        self.addCleanup(self.list_release.set)
        self.addAsyncCleanup(self.owner.close)

    async def step(self):
        async with self.sessions.claim_queue(self.arm) as claim:
            await self.owner._step(self.key, self.arm, claim)

    async def test_active_direct_turn_waits_without_preparation_or_vault_attempt(self):
        self.page.active_turn_id = "current turn"
        await self.step()
        self.assertEqual((self.prepares, self.promotions), (0, 0))
        self.assertTrue(self.sessions.armed)

    async def test_foreign_head_stops_without_skipping_to_owned_tail(self):
        self.page.inputs = [
            SimpleNamespace(**{**vars(self.head), "node_id": "another node"}),
            self.head,
        ]
        self.head.position = 2
        await self.step()
        self.assertFalse(self.sessions.armed)
        self.assertEqual((self.prepares, self.promotions), (0, 0))

    async def test_control_revision_change_stops_before_preparing_an_attempt(self):
        self.page.control.revision = 4
        await self.step()
        self.assertFalse(self.sessions.armed)
        self.assertEqual((self.prepares, self.promotions), (0, 0))

    async def test_signout_after_accepted_reply_does_not_cancel_exact_engine_continuation(self):
        self.after_promote = lambda: self.sessions.disarm_queue(self.arm)
        await self.step()
        self.assertEqual((self.prepares, self.promotions, self.finishes), (1, 1, 1))
        self.assertFalse(self.sessions.armed)
        self.assertEqual(self.holds, [])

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

    async def test_shutdown_drains_claimed_engine_and_never_starts_the_next_head(self):
        self.block_finish = True
        self.owner._start(self.key)
        self.assertTrue(await asyncio.to_thread(self.entered.wait, 3))
        closing = asyncio.create_task(self.owner.close())
        await asyncio.sleep(0.02)
        self.assertFalse(closing.done())
        self.assertFalse(self.sessions.armed)
        self.release.set()
        await asyncio.wait_for(closing, 3)
        self.assertEqual((self.prepares, self.promotions, self.finishes), (1, 1, 1))

    async def test_shutdown_during_head_read_does_not_prepare_or_promote_later(self):
        self.block_list = True
        self.owner._start(self.key)
        await asyncio.wait_for(self.list_entered.wait(), 2)
        closing = asyncio.create_task(self.owner.close())
        await asyncio.sleep(0)
        self.assertFalse(self.sessions.armed)
        self.list_release.set()
        await asyncio.wait_for(closing, 2)
        self.assertEqual((self.prepares, self.promotions, self.finishes), (0, 0, 0))

    async def test_shutdown_retains_started_preparation_but_does_not_promote_it(self):
        self.block_prepare = True
        self.owner._start(self.key)
        self.assertTrue(await asyncio.to_thread(self.entered.wait, 2))
        closing = asyncio.create_task(self.owner.close())
        await asyncio.sleep(0)
        self.assertFalse(closing.done())
        self.release.set()
        await asyncio.wait_for(closing, 2)
        self.assertEqual(
            (self.prepares, self.promotions, self.finishes, self.unknowns), (1, 0, 0, 0)
        )
        self.assertEqual(self.holds, ["prepared_refused"])

    async def test_disarmed_or_replaced_arm_after_head_read_never_prepares(self):
        self.block_list = True
        task = asyncio.create_task(self.step())
        await asyncio.wait_for(self.list_entered.wait(), 2)
        self.owner._arms[self.key] = object()
        self.list_release.set()
        with self.assertRaises(ManagedClientError):
            await task
        self.assertEqual((self.prepares, self.promotions, self.finishes), (0, 0, 0))
