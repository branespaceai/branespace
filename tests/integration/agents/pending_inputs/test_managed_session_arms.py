"""Queue-arm lifetime over real ID sign-in and managed HTTPS membership checks.

Queue receipts are supplied as validated binding values here; the queue owner's
separate tests exercise its actual Resume/acceptance protocol.
"""

import asyncio
import json
import os
import unittest
from dataclasses import replace
from unittest.mock import AsyncMock, patch
from uuid import uuid4

from branespace.app.runtime.managed.client import ManagedClientError
from branespace.app.services.governance.identity.contexts import leave_managed_context
from branespace.app.services.governance.identity.human_sessions import (
    ManagedHumanSessionError,
    ManagedHumanSessions,
)
from branespace.app.services.governance.identity.session_arms import (
    MAX_QUEUE_ARMS,
    ManagedQueueArm,
    ManagedQueueBinding,
)
from tests.integration.governance.managed_access import test_context_http as session_fixture


@unittest.skipUnless(os.environ.get("BRANESPACE_ID_SOURCE_ROOT"), "explicit ID source not supplied")
class ManagedQueueArmTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.harness = session_fixture.ManagedHumanSessionTests()
        self.harness.addCleanup = self.addCleanup
        self.harness.addAsyncCleanup = self.addAsyncCleanup
        self.harness.setUp()
        self.sessions = self.harness.sessions
        self.binding = ManagedQueueBinding(
            str(uuid4()), str(uuid4()), 1, str(uuid4()), 1, str(uuid4()), 1
        )

    async def asyncSetUp(self):
        await self.harness.asyncSetUp()
        self.context = self.harness.context
        await self.harness.login()

    async def lease(self):
        async with self.sessions.lease(self.context.context_id) as value:
            pass
        return value

    async def arm(self, binding=None):
        return await self.sessions.arm_queue(
            await self.lease(), binding=self.binding if binding is None else binding
        )

    async def test_only_completed_exact_lease_can_arm_and_proof_cannot_be_reused(self):
        async with self.sessions.lease(self.context.context_id) as lease:
            with self.assertRaises(ManagedHumanSessionError):
                await self.sessions.arm_queue(lease, binding=self.binding)
        arm = await self.sessions.arm_queue(lease, binding=self.binding)
        self.assertTrue(self.sessions.is_armed(arm))
        self.assertFalse(self.sessions.is_armed(ManagedQueueArm(self.binding)))
        self.sessions.disarm_queue(arm)
        with self.assertRaises(ManagedHumanSessionError):
            await self.sessions.arm_queue(lease, binding=self.binding)
        self.assertFalse(self.sessions.is_armed(arm))

    async def test_new_login_does_not_arm_or_reuse_a_previous_sessions_resume(self):
        lease = await self.lease()
        arm = await self.arm()
        await self.sessions.sign_out(context_id=self.context.context_id)
        await self.harness.login()
        self.assertFalse(self.sessions.is_armed(arm))
        with self.assertRaises(ManagedHumanSessionError):
            await self.sessions.arm_queue(lease, binding=self.binding)
        with self.assertRaises(ManagedHumanSessionError):
            async with self.sessions.claim_queue(arm):
                self.fail("A fresh sign-in revived an old Resume.")
        self.assertEqual(
            self.sessions.queue_state(
                context_id=self.context.context_id,
                conversation_id=self.binding.conversation_id,
            ),
            {"armed": False, "promotion_in_flight": False, "control_revision": None},
        )
        self.assertTrue(self.sessions.is_armed(await self.arm()))

    async def test_replacement_while_resume_reply_arrives_never_completes_old_lease(self):
        self.harness.hold_browser = True
        with self.assertRaises(ManagedHumanSessionError):
            async with self.sessions.lease(self.context.context_id) as lease:
                attempt = await self.harness.start()
        await self.sessions.cancel(attempt_id=attempt)
        with self.assertRaises(ManagedHumanSessionError):
            await self.sessions.arm_queue(lease, binding=self.binding)

    async def test_expiry_is_checked_synchronously_even_when_timer_has_not_run(self):
        lease = await self.lease()
        arm = await self.arm()
        expires_at = lease._proof.session.expires_at
        with patch(
            "branespace.app.services.governance.identity.human_sessions.time.time",
            return_value=expires_at,
        ):
            self.assertFalse(self.sessions.is_armed(arm))
            with self.assertRaises(ManagedHumanSessionError):
                async with self.sessions.claim_queue(arm):
                    self.fail("An expired session claimed new work.")
            with self.assertRaises(ManagedHumanSessionError):
                await self.sessions.arm_queue(lease, binding=self.binding)
        self.assertIsNone(lease.client._login)

    async def test_per_conversation_replacement_and_live_claim_have_distinct_lifetimes(self):
        first = await self.arm()
        next_binding = replace(self.binding, control_revision=2)
        async with self.sessions.claim_queue(first) as claim:
            self.assertEqual(claim.binding, self.binding)
            second = await self.arm(next_binding)
            self.assertFalse(self.sessions.is_armed(first))
            self.sessions.disarm_queue(first)
            self.assertTrue(self.sessions.is_armed(second))
            with self.assertRaises(ManagedHumanSessionError):
                async with self.sessions.claim_queue(second):
                    self.fail("Replacement bypassed the in-flight conversation slot.")
        async with self.sessions.claim_queue(second):
            pass
        with self.assertRaises(ManagedHumanSessionError):
            await self.arm(self.binding)
        self.assertTrue(self.sessions.is_armed(second))

    async def test_signout_after_claim_never_rewrites_accepted_or_unknown_outcome(self):
        for unknown in (False, True):
            if unknown:
                await self.harness.login()
            arm = await self.arm()
            sentinel = ManagedClientError("outcome_unknown")
            try:
                async with self.sessions.claim_queue(arm):
                    await self.sessions.sign_out(context_id=self.context.context_id)
                    if unknown:
                        raise sentinel
                    outcome = "accepted"
            except ManagedClientError as error:
                self.assertIs(error, sentinel)
            else:
                self.assertFalse(unknown)
                self.assertEqual(outcome, "accepted")
            self.assertFalse(self.sessions.is_armed(arm))

    async def test_claim_cancellation_disarms_without_replacing_cancellation(self):
        arm = await self.arm()
        entered = asyncio.Event()

        async def operation():
            async with self.sessions.claim_queue(arm):
                entered.set()
                await asyncio.Future()

        task = asyncio.create_task(operation())
        await asyncio.wait_for(entered.wait(), 5)
        task.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await task
        self.assertFalse(self.sessions.is_armed(arm))
        self.assertFalse(
            self.sessions.queue_state(
                context_id=self.context.context_id,
                conversation_id=self.binding.conversation_id,
            )["promotion_in_flight"]
        )

    async def test_capacity_never_evicts_and_restart_never_restores_an_arm(self):
        # Capacity is local bookkeeping, after one real authenticated lease.
        # Avoid 64 redundant network checks for this fixed-size registry test.
        with patch.object(self.sessions, "_validate", AsyncMock()):
            arms = [
                await self.arm(replace(self.binding, conversation_id=str(uuid4())))
                for _ in range(MAX_QUEUE_ARMS)
            ]
            with self.assertRaises(ManagedHumanSessionError):
                await self.arm()
            self.assertTrue(all(self.sessions.is_armed(arm) for arm in arms))
            self.sessions.disarm_queue(arms[0])
            self.assertTrue(self.sessions.is_armed(await self.arm()))
        restarted = ManagedHumanSessions(home=self.harness.fixture.home, opener=lambda _: False)
        self.addAsyncCleanup(restarted.close)
        self.assertFalse(restarted.is_armed(arms[1]))
        view = self.sessions.queue_state(
            context_id=self.context.context_id,
            conversation_id=arms[1].binding.conversation_id,
        )
        self.assertEqual(set(view), {"armed", "promotion_in_flight", "control_revision"})
        self.assertNotIn("access_token", json.dumps(view))

    async def test_cancellation_while_waiting_for_claim_gate_closes_the_arm(self):
        arm = await self.arm()
        validated = asyncio.Event()

        async def validate(_session):
            validated.set()

        async def operation():
            async with self.sessions.claim_queue(arm):
                self.fail("A cancelled gate waiter dispatched.")

        await self.sessions._gate.acquire()
        try:
            with patch.object(self.sessions, "_validate", validate):
                task = asyncio.create_task(operation())
                await asyncio.wait_for(validated.wait(), 5)
                task.cancel()
                with self.assertRaises(asyncio.CancelledError):
                    await task
        finally:
            self.sessions._gate.release()
        self.assertFalse(self.sessions.is_armed(arm))

    async def test_local_context_loss_denies_claim_even_with_unexpired_login(self):
        arm = await self.arm()
        await asyncio.to_thread(
            leave_managed_context,
            context_id=self.context.context_id,
            expected_revision=self.context.revision,
            **self.harness.fixture.common,
        )
        with self.assertRaises(ManagedHumanSessionError):
            async with self.sessions.claim_queue(arm):
                self.fail("An old Resume survived canonical context leave.")
        self.assertFalse(self.sessions.is_armed(arm))
