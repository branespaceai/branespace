"""Closed, generation-bound native update commands and retained preparation."""

import asyncio
import threading
import unittest
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import Mock
from uuid import uuid4

from branespace.app.runtime.web_shell.control import (
    WebShellControlError,
    WebShellUpdateRequest,
    WebShellUpdateResult,
)
from tests.unit.app.server import test_update_preparation as fixture


class NativeUpdateProtocolTests(unittest.TestCase):
    def test_closed_request_and_result_round_trip(self):
        request = WebShellUpdateRequest(
            request_id=str(uuid4()),
            operation="prepare_update",
            generation_id=str(uuid4()),
            update_id=str(uuid4()),
            selection_digest="a" * 64,
        )
        self.assertEqual(WebShellUpdateRequest.from_payload(request.to_payload()), request)
        result = WebShellUpdateResult.for_request(
            request, generation_id=request.generation_id, state="preparing"
        )
        self.assertEqual(WebShellUpdateResult.from_payload(result.to_payload()), result)


class NativeUpdatePreparationTests(unittest.IsolatedAsyncioTestCase):
    make_owner = fixture.ServerUpdatePreparationTests.make_owner
    assert_intake_open = fixture.ServerUpdatePreparationTests.assert_intake_open

    def request(self, operation="prepare_update", **changes):
        return WebShellUpdateRequest(
            request_id=str(uuid4()),
            operation=operation,
            generation_id=self.owner.generation_id,
            update_id=str(uuid4()),
            selection_digest="a" * 64,
            **changes,
        )

    async def test_preparation_is_retained_after_response_and_same_selection_is_idempotent(self):
        owner = self.make_owner()
        request = self.request()
        started = await owner.native_update_request(request)
        self.assertEqual(started.state, "preparing")
        await owner._native_attempts[request.update_id].task
        result = await owner.native_update_request(replace(request, request_id=str(uuid4())))
        self.assertEqual(result.state, "ready")
        self.assertEqual(len(owner._native_attempts), 1)
        result = await owner.native_update_request(replace(request, operation="cancel_update"))
        self.assertEqual(result.state, "cancelled")

    async def test_cancel_before_driver_starts_releases_its_hold_and_retries_do_not_reacquire(self):
        owner = self.make_owner()
        request = self.request()
        await owner.native_update_request(request)
        result = await owner.native_update_request(replace(request, operation="cancel_update"))
        self.assertEqual(result.state, "cancelling")
        await owner._native_attempts[request.update_id].task
        self.assert_intake_open()
        result = await owner.native_update_request(request)
        self.assertEqual(result.state, "cancelled")
        self.assertIsNone(owner._hold)

    async def test_stale_generation_and_changed_selection_never_acquire_or_release(self):
        owner = self.make_owner()
        request = self.request()
        result = await owner.native_update_request(replace(request, generation_id=str(uuid4())))
        self.assertEqual(result.state, "unavailable")
        self.assertIsNone(owner._hold)
        await owner.native_update_request(request)
        await owner._native_attempts[request.update_id].task
        result = await owner.native_update_request(
            replace(request, operation="cancel_update", selection_digest="b" * 64)
        )
        self.assertEqual(result.state, "unavailable")
        self.assertTrue(owner.update_pause_settled(owner._hold))
        await owner.native_update_request(replace(request, operation="cancel_update"))
        self.assert_intake_open()

    async def test_cancel_during_native_probe_waits_and_never_reports_early_release(self):
        entered, release = threading.Event(), threading.Event()
        self.addCleanup(release.set)

        def inspect():
            entered.set()
            release.wait(3)
            return False

        owner = self.make_owner(activity=inspect)
        request = self.request()
        await owner.native_update_request(request)
        self.assertTrue(await asyncio.to_thread(entered.wait, 1))
        result = await owner.native_update_request(replace(request, operation="cancel_update"))
        self.assertEqual(result.state, "cancelling")
        self.assertIsNotNone(owner._hold)
        result = await owner.native_update_request(self.request())
        self.assertEqual(result.state, "postponed")
        release.set()
        await owner._native_attempts[request.update_id].task
        result = await owner.native_update_request(replace(request, operation="inspect_update"))
        self.assertEqual(result.state, "cancelled")
        self.assert_intake_open()

    async def test_failed_release_stays_inspectable_and_exact_cancel_can_retry(self):
        owner = self.make_owner()
        request = self.request()
        await owner.native_update_request(request)
        await owner._native_attempts[request.update_id].task
        self.first.release_fails = True
        result = await owner.native_update_request(replace(request, operation="cancel_update"))
        self.assertEqual(result.state, "unavailable")
        self.assertIsNotNone(owner._hold)
        self.assertEqual(self.second.releases, 1)
        self.first.release_fails = False
        result = await owner.native_update_request(replace(request, operation="cancel_update"))
        self.assertEqual(result.state, "cancelled")
        self.assertEqual(self.second.releases, 1)
        self.assert_intake_open()

    async def test_shutdown_owns_an_unstarted_native_driver(self):
        owner = self.make_owner()
        request = self.request()
        await owner.native_update_request(request)
        await owner.close()
        self.assertTrue(owner._native_attempts[request.update_id].task.done())
        self.assertEqual(owner._native_attempts[request.update_id].state, "unavailable")
        self.assertEqual(self.first.releases, 0)

    async def test_terminal_receipts_are_bounded_and_never_evicted_into_replay(self):
        owner = self.make_owner()
        self.first.busy = True
        first = None
        for _ in range(32):
            request = self.request()
            first = first or request
            await owner.native_update_request(request)
            await owner._native_attempts[request.update_id].task
        self.first.busy = False
        result = await owner.native_update_request(self.request())
        self.assertEqual(result.state, "unavailable")
        result = await owner.native_update_request(first)
        self.assertEqual(result.state, "postponed")
        self.assertIsNone(owner._hold)
        self.assertEqual(len(owner._native_attempts), 32)

    async def test_observation_timeout_does_not_cancel_a_late_accepted_request(self):
        owner = self.make_owner()
        request = self.request()
        original = owner.native_update_request
        release, dispatched = asyncio.Event(), asyncio.Event()

        async def delayed(current):
            await release.wait()
            result = await original(current)
            dispatched.set()
            return result

        owner.native_update_request = delayed
        with self.assertRaises(TimeoutError):
            await asyncio.to_thread(owner.request_native_update, request)
        self.assertIsNone(owner._hold)
        release.set()
        await asyncio.wait_for(dispatched.wait(), 1)
        await owner._native_attempts[request.update_id].task
        observed = await original(replace(request, operation="inspect_update"))
        self.assertEqual(observed.state, "ready")
        observed = await original(replace(request, operation="cancel_update"))
        self.assertEqual(observed.state, "cancelled")
        self.assert_intake_open()

    async def test_inspection_rechecks_late_effect_custody(self):
        owner = self.make_owner()
        request = self.request()
        await owner.native_update_request(request)
        await owner._native_attempts[request.update_id].task
        self.computer_busy = True
        observed = await owner.native_update_request(replace(request, operation="inspect_update"))
        self.assertEqual(observed.state, "unavailable")
        self.assertIsNotNone(owner._hold)
        observed = await owner.native_update_request(replace(request, operation="cancel_update"))
        self.assertEqual(observed.state, "cancelled")
        self.assert_intake_open()

    async def test_exact_ready_stop_is_once_only_and_cannot_reopen_intake(self):
        from branespace.app.server.application.update_preparation import (
            ServerUpdatePreparationUnavailable,
        )

        owner = self.make_owner()
        stop = Mock(return_value=True)
        owner.bind_native_stop_requester(stop)
        request = self.request()
        await owner.native_update_request(request)
        await owner._native_attempts[request.update_id].task
        command = replace(request, operation="stop_update")
        wrong = await owner.native_update_request(replace(command, selection_digest="b" * 64))
        self.assertEqual(wrong.state, "unavailable")
        stop.assert_not_called()
        self.assertEqual((await owner.native_update_request(command)).state, "stopping")
        self.assertEqual((await owner.native_update_request(command)).state, "stopping")
        self.assertEqual(
            (await owner.native_update_request(replace(request, operation="cancel_update"))).state,
            "unavailable",
        )
        stop.assert_called_once_with()
        with self.assertRaises(ServerUpdatePreparationUnavailable):
            owner.resume_after_update(owner._hold)
        self.assertEqual(self.first.releases, 0)

    async def test_stop_requires_ready_hold_and_rechecks_actual_work(self):
        owner = self.make_owner()
        stop = Mock(return_value=True)
        owner.bind_native_stop_requester(stop)
        request = self.request()
        command = replace(request, operation="stop_update")
        self.assertEqual((await owner.native_update_request(command)).state, "unavailable")
        await owner.native_update_request(request)
        self.assertEqual((await owner.native_update_request(command)).state, "unavailable")
        await owner._native_attempts[request.update_id].task
        self.computer_busy = True
        self.assertEqual((await owner.native_update_request(command)).state, "unavailable")
        stop.assert_not_called()
        self.computer_busy = False
        await owner.native_update_request(replace(request, operation="cancel_update"))
        self.assert_intake_open()

    async def test_unknown_latch_return_cannot_become_reversible_refusal(self):
        owner = self.make_owner()
        owner.bind_native_stop_requester(lambda: None)
        request = self.request()
        await owner.native_update_request(request)
        await owner._native_attempts[request.update_id].task
        self.assertEqual(
            (await owner.native_update_request(replace(request, operation="stop_update"))).state,
            "unavailable",
        )
        self.assertEqual(
            (await owner.native_update_request(replace(request, operation="cancel_update"))).state,
            "unavailable",
        )
        self.assertIsNotNone(owner._hold)

    async def test_definite_latch_refusal_remains_reversible_but_uncertain_dispatch_does_not(self):
        for raises in (False, True):
            with self.subTest(raises=raises):
                owner = self.make_owner()
                stop = Mock(
                    side_effect=RuntimeError("uncertain") if raises else None, return_value=False
                )
                owner.bind_native_stop_requester(stop)
                request = self.request()
                await owner.native_update_request(request)
                await owner._native_attempts[request.update_id].task
                command = replace(request, operation="stop_update")
                if raises:
                    with self.assertRaises(RuntimeError):
                        await owner.native_update_request(command)
                else:
                    self.assertEqual(
                        (await owner.native_update_request(command)).state, "unavailable"
                    )
                inspection = await owner.native_update_request(
                    replace(request, operation="inspect_update")
                )
                self.assertEqual(inspection.state, "unavailable" if raises else "ready")
                cancelled = await owner.native_update_request(
                    replace(request, operation="cancel_update")
                )
                self.assertEqual(cancelled.state, "unavailable" if raises else "cancelled")
                if not raises:
                    self.assert_intake_open()


class NativeUpdateValidationTests(unittest.TestCase):
    def request(self):
        return WebShellUpdateRequest(
            str(uuid4()), "prepare_update", str(uuid4()), str(uuid4()), "a" * 64
        )

    def test_missing_binding_unknown_fields_versions_and_operations_are_rejected(self):
        original = self.request().to_payload()
        variants = (
            {**original, "generation_id": ""},
            {**original, "update_id": ""},
            {**original, "selection_digest": "a" * 63},
            {**original, "operation": "replace_files"},
            {**original, "command": "arbitrary"},
            {**original, "version": True},
        )
        for payload in variants:
            with self.subTest(payload=payload), self.assertRaises(WebShellControlError):
                WebShellUpdateRequest.from_payload(payload)

    def test_response_cannot_change_attempt_selection_generation_or_request(self):
        request = self.request()
        result = WebShellUpdateResult.for_request(
            request, generation_id=request.generation_id, state="ready"
        )
        for changes in (
            {"request_id": str(uuid4())},
            {"update_id": str(uuid4())},
            {"generation_id": str(uuid4())},
            {"selection_digest": "b" * 64},
        ):
            with self.subTest(changes=changes), self.assertRaises(WebShellControlError):
                replace(result, **changes).require_response_to(request)

    def test_shutdown_response_cannot_assert_preparation_or_cancellation(self):
        request = replace(self.request(), operation="stop_update")
        for state in ("idle", "preparing", "ready", "postponed", "cancelling", "cancelled"):
            with self.subTest(state=state), self.assertRaises(WebShellControlError):
                WebShellUpdateResult.for_request(
                    request, generation_id=request.generation_id, state=state
                )

    def test_cancel_response_cannot_assert_update_readiness(self):
        request = replace(self.request(), operation="cancel_update")
        with self.assertRaises(WebShellControlError):
            WebShellUpdateResult.for_request(
                request, generation_id=request.generation_id, state="ready"
            )

    def test_interrupted_core_stream_is_closed_before_another_exchange(self):
        from branespace.app.runtime.web_shell.supervisor import WebShellSession

        session = object.__new__(WebShellSession)
        channel = Mock()
        channel.recv.side_effect = TimeoutError()
        child = SimpleNamespace(role="Core", control=channel, process=Mock())
        child.process.poll.return_value = None
        session._children = [child]
        session._lock = threading.Lock()
        request = self.request()
        for _ in range(2):
            with self.assertRaises(WebShellControlError):
                session._exchange_core_control(request)
        channel.close.assert_called_once()
        channel.sendall.assert_called_once()
        self.assertIsNone(child.control)

    def test_failed_stream_close_still_discards_the_channel(self):
        from branespace.app.runtime.web_shell.supervisor import WebShellSession

        session = object.__new__(WebShellSession)
        channel = Mock()
        channel.recv.side_effect = TimeoutError()
        channel.close.side_effect = OSError("already lost")
        child = SimpleNamespace(role="Core", control=channel, process=Mock())
        child.process.poll.return_value = None
        session._children = [child]
        session._lock = threading.Lock()
        with self.assertRaises(WebShellControlError):
            session._exchange_core_control(self.request())
        self.assertIsNone(child.control)
