"""Closed, generation-bound native update commands and retained preparation."""

import asyncio
import tempfile
import threading
import unittest
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch
from uuid import uuid4

from branespace.app.runtime.custody.handoff import InstanceUpdateGroup
from branespace.app.runtime.web_shell.control import (
    WebShellControlError,
    WebShellUpdateRequest,
    WebShellUpdateResult,
)
from branespace.bootstrap.home.paths import ensure_home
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


class InstanceUpdateCoordinationTests(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.homes = (root / "first", root / "second")
        for home in self.homes:
            ensure_home(home)
        self.generations = {home: str(uuid4()) for home in self.homes}
        self.states = dict.fromkeys(self.homes, "idle")
        self.attempts = {}
        self.calls = []
        self.after = lambda home, request: None
        self.busy = set()
        self.fail_stop = set()
        self.fail_cancel = set()
        # The fake owners respond synchronously. Advance only the coordinator's polling clock.
        clock = self.enterContext(patch("branespace.app.runtime.custody.handoff.time"))
        clock.monotonic.return_value = 0.0

        def advance(seconds):
            clock.monotonic.return_value += seconds

        clock.sleep.side_effect = advance
        self.enterContext(
            patch(
                "branespace.app.runtime.custody.handoff.request_installed_runtime_control",
                side_effect=self.control,
            )
        )
        self.group = InstanceUpdateGroup(
            self.homes, update_id=str(uuid4()), selection_digest="f" * 64
        )

    def control(self, home, request, *, timeout_seconds):
        self.assertGreater(timeout_seconds, 0)
        self.assertLessEqual(timeout_seconds, 2)
        self.calls.append((home, request))
        if not request.update_id:
            if self.states[home] == "idle":
                return WebShellUpdateResult.for_request(
                    request, generation_id=self.generations[home], state="idle"
                )
            previous = self.attempts[home]
            return WebShellUpdateResult(
                request.request_id,
                request.operation,
                self.generations[home],
                previous.update_id,
                previous.selection_digest,
                self.states[home],
            )
        if request.generation_id != self.generations[home]:
            return WebShellUpdateResult.for_request(
                request, generation_id=self.generations[home], state="unavailable"
            )
        if request.operation == "prepare_update":
            self.attempts[home] = request
            self.states[home] = "postponed" if home in self.busy else "ready"
        elif request.operation == "cancel_update":
            self.states[home] = "unavailable" if home in self.fail_cancel else "cancelled"
        elif request.operation == "stop_update":
            if home not in self.fail_stop:
                self.states[home] = "stopped"
            else:
                raise WebShellControlError("uncertain stop")
        self.after(home, request)
        return WebShellUpdateResult.for_request(
            request, generation_id=self.generations[home], state=self.states[home]
        )

    def operations(self, home=None):
        return [
            request.operation for target, request in self.calls if home is None or target == home
        ]

    def test_all_generations_are_inspected_before_any_preparation_and_shutdown(self):
        self.assertEqual(self.group.prepare(), "ready")
        self.assertEqual(self.operations()[:2], ["inspect_update", "inspect_update"])
        self.assertEqual(self.group.stop(), "stopped")
        self.assertEqual(self.group.inspect(), "stopped")
        self.assertEqual(self.group.stop(), "stopped")
        for home in self.homes:
            self.assertEqual(self.operations(home).count("prepare_update"), 1)
            self.assertEqual(self.operations(home).count("stop_update"), 1)
        self.assertEqual({value.state for value in self.group.observations}, {"stopped"})

    def test_busy_consumer_postpones_and_releases_every_acquired_hold(self):
        self.busy.add(self.homes[1])
        self.assertEqual(self.group.prepare(), "postponed")
        self.assertEqual(self.states[self.homes[0]], "cancelled")
        self.assertNotIn("stop_update", self.operations())
        self.assertEqual(self.operations(self.homes[0]).count("cancel_update"), 1)
        self.assertNotIn("cancel_update", self.operations(self.homes[1]))

    def test_existing_other_attempt_is_not_touched(self):
        home = self.homes[1]
        self.states[home] = "ready"
        self.attempts[home] = WebShellUpdateRequest(
            str(uuid4()), "prepare_update", self.generations[home], str(uuid4()), "a" * 64
        )
        self.assertEqual(self.group.prepare(), "postponed")
        self.assertEqual(set(self.operations()), {"inspect_update"})
        self.assertEqual(self.states[home], "ready")

    def test_unreachable_preflight_acquires_no_other_holds(self):
        original = self.control

        def missing(home, request, **kwargs):
            if home == self.homes[1]:
                raise WebShellControlError("unavailable")
            return original(home, request, **kwargs)

        with patch(
            "branespace.app.runtime.custody.handoff.request_installed_runtime_control",
            side_effect=missing,
        ):
            self.assertEqual(self.group.prepare(), "postponed")
        self.assertNotIn("prepare_update", self.operations())

    def test_lost_prepare_reply_is_inspected_without_replaying_it(self):
        def lost(home, request):
            if home == self.homes[0] and request.operation == "prepare_update":
                raise WebShellControlError("reply lost after acceptance")

        self.after = lost
        self.assertEqual(self.group.prepare(), "ready")
        self.assertEqual(self.operations(self.homes[0]).count("prepare_update"), 1)
        self.assertEqual(self.group.cancel(), "postponed")

    def test_lost_stop_reply_reconciles_actual_completion_without_replay(self):
        self.assertEqual(self.group.prepare(), "ready")

        def lost(home, request):
            if home == self.homes[0] and request.operation == "stop_update":
                raise WebShellControlError("reply lost after exit")

        self.after = lost
        self.assertEqual(self.group.stop(), "stopped")
        self.assertEqual(self.operations(self.homes[0]).count("stop_update"), 1)
        with self.assertRaises(RuntimeError):
            self.group.cancel()

    def test_uncertain_stop_never_retries_or_reopens_an_instance(self):
        self.assertEqual(self.group.prepare(), "ready")
        self.fail_stop.add(self.homes[0])
        self.assertEqual(self.group.stop(), "unavailable")
        self.assertEqual(self.group.stop(), "unavailable")
        self.assertEqual(self.operations(self.homes[0]).count("stop_update"), 1)
        self.assertNotIn("cancel_update", self.operations())
        with self.assertRaises(RuntimeError):
            self.group.cancel()
        self.states[self.homes[0]] = "stopped"
        self.assertEqual(self.group.inspect(), "stopped")

    def test_lost_cancellation_retains_uncertainty_until_inspected(self):
        self.busy.add(self.homes[1])
        self.fail_cancel.add(self.homes[0])
        self.assertEqual(self.group.prepare(timeout_seconds=0.08), "unavailable")
        self.assertEqual(self.group.cancel(timeout_seconds=0.08), "unavailable")
        self.assertEqual(self.operations(self.homes[0]).count("cancel_update"), 1)
        self.states[self.homes[0]] = "cancelled"
        self.assertEqual(self.group.inspect(), "postponed")
        self.assertNotIn("stop_update", self.operations())

    def test_generation_change_never_prepares_or_cancels_the_new_owner(self):
        first, second = self.homes
        initial = self.generations[second]

        def changed(home, request):
            if home == first and request.operation == "prepare_update":
                self.generations[second] = str(uuid4())

        self.after = changed
        self.assertEqual(self.group.prepare(timeout_seconds=0.08), "unavailable")
        self.assertEqual(self.states[first], "cancelled")
        self.assertEqual(self.states[second], "idle")
        for home, request in self.calls:
            if home == second and request.update_id:
                self.assertEqual(request.generation_id, initial)
        self.assertNotIn("stop_update", self.operations())

    def test_lost_readiness_before_shutdown_cancels_every_prepared_owner(self):
        self.assertEqual(self.group.prepare(), "ready")
        self.states[self.homes[1]] = "unavailable"
        self.assertEqual(self.group.stop(), "postponed")
        self.assertEqual(set(self.states.values()), {"cancelled"})
        self.assertNotIn("stop_update", self.operations())

    def test_repeated_preparation_and_invalid_inventory_have_no_effect(self):
        self.assertEqual(self.group.prepare(), "ready")
        before = len(self.calls)
        with self.assertRaises(RuntimeError):
            self.group.prepare()
        self.assertEqual(len(self.calls), before)
        for homes in ((), (self.homes[0], self.homes[0]), (Path("relative"),)):
            with self.subTest(homes=homes), self.assertRaises(ValueError):
                InstanceUpdateGroup(homes, update_id=str(uuid4()), selection_digest="f" * 64)
        for timeout in (0, float("nan"), float("inf"), True, 31):
            with self.subTest(timeout=timeout), self.assertRaises(ValueError):
                self.group.inspect(timeout_seconds=timeout)

    def test_other_threads_cannot_dispatch_or_interleave_update_mutations(self):
        from concurrent.futures import ThreadPoolExecutor

        with ThreadPoolExecutor(max_workers=1) as executor:
            for method in (
                self.group.prepare,
                self.group.stop,
                self.group.cancel,
                self.group.inspect,
            ):
                with self.subTest(method=method.__name__):
                    self.assertIsInstance(
                        executor.submit(method).exception(timeout=1), RuntimeError
                    )
        self.assertEqual(self.calls, [])

    def test_unaccepted_prepare_reconciles_same_generation_idle_without_replay(self):
        original = self.control

        def not_received(home, request, **kwargs):
            if home == self.homes[0] and request.update_id:
                self.calls.append((home, request))
                if request.operation == "prepare_update":
                    raise WebShellControlError("request did not reach its owner")
                return WebShellUpdateResult.for_request(
                    request, generation_id=self.generations[home], state="unavailable"
                )
            return original(home, request, **kwargs)

        with patch(
            "branespace.app.runtime.custody.handoff.request_installed_runtime_control",
            side_effect=not_received,
        ):
            self.assertEqual(self.group.prepare(timeout_seconds=0.08), "postponed")
        self.assertEqual(self.states[self.homes[0]], "idle")
        self.assertEqual(self.states[self.homes[1]], "cancelled")
        self.assertEqual(self.operations(self.homes[0]).count("prepare_update"), 1)
        self.assertEqual(self.operations(self.homes[0]).count("cancel_update"), 1)
        self.assertNotIn("stop_update", self.operations())
