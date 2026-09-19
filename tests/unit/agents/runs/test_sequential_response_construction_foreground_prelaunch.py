from __future__ import annotations

import os
import select
import signal
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import patch

from branespace.app.services.agents.runs.sequential.construction.local_cli.runtime import (
    foreground_prelaunch as prelaunch,
)
from branespace.app.services.agents.runs.sequential.execution.foreground.execution import (
    _open_sequential_agent_foreground_execution_owner,
    create_sequential_agent_run_live_cancellation,
)


class SequentialResponseConstructionForegroundPrelaunchTests(unittest.TestCase):
    def test_claimed_exact_slot_is_closed_and_coordinator_graph_is_scrubbed(self) -> None:
        cancellation = create_sequential_agent_run_live_cancellation()
        slot = cancellation._claim_for_invocation()
        owner = _open_sequential_agent_foreground_execution_owner(cancellation_slot=slot)
        coordinator = owner._coordinator
        claimed = threading.Event()
        claim_interrupt = type(slot)._claim_interrupt_request_from_nonowner

        def claim_interrupt_and_signal(exact_slot) -> None:
            claim_interrupt(exact_slot)
            claimed.set()

        with (
            patch.object(
                type(slot),
                "_claim_interrupt_request_from_nonowner",
                new=claim_interrupt_and_signal,
            ),
            ThreadPoolExecutor(max_workers=1) as executor,
        ):
            cancellation_result = executor.submit(cancellation.cancel)
            self.assertTrue(claimed.wait(2))
            owner._close_before_response_construction_run()
            owner._close_before_response_construction_run()
            result = cancellation_result.result(timeout=2)

        self.assertEqual(slot._state, "closed")
        self.assertIsNone(slot._control)
        self.assertIsNone(coordinator._live_control_slot)
        self.assertIsNone(owner._coordinator)
        self.assertIsNone(owner._response_construction_live_cancellation_slot)
        self.assertIsNone(owner._response_construction_coordinator_result_destination)
        self.assertEqual(owner._response_construction_settlement_kind, "prelaunch_closed")
        self.assertTrue(owner._claimed)
        self.assertFalse(owner._response_construction_started)
        self.assertFalse(owner._retains_response_construction_cleanup_authority())
        self.assertEqual(result.state, "unavailable")

    def test_slot_close_return_loss_retains_exact_graph_for_replay(self) -> None:
        cancellation = create_sequential_agent_run_live_cancellation()
        slot = cancellation._claim_for_invocation()
        owner = _open_sequential_agent_foreground_execution_owner(cancellation_slot=slot)
        coordinator = owner._coordinator
        destination = owner._response_construction_coordinator_result_destination
        close = type(slot)._close_from_owner
        calls = 0

        def close_then_interrupt(exact_slot) -> None:
            nonlocal calls
            calls += 1
            close(exact_slot)
            if calls == 1:
                raise KeyboardInterrupt

        with patch.object(type(slot), "_close_from_owner", new=close_then_interrupt):
            with self.assertRaises(KeyboardInterrupt):
                owner._close_before_response_construction_run()
            self.assertEqual(slot._state, "closed")
            self.assertEqual(owner._response_construction_settlement_kind, "prelaunch_closing")
            self.assertIs(owner._coordinator, coordinator)
            self.assertIs(coordinator._live_control_slot, slot)
            self.assertIs(
                owner._response_construction_coordinator_result_destination,
                destination,
            )
            owner._close_before_response_construction_run()

        self.assertEqual(calls, 2)
        self.assertEqual(owner._response_construction_settlement_kind, "prelaunch_closed")
        self.assertIsNone(owner._coordinator)
        self.assertIsNone(coordinator._live_control_slot)
        self.assertIsNone(owner._response_construction_live_cancellation_slot)

    def test_terminal_commit_precedes_scrub_and_replays_after_interruption(self) -> None:
        cancellation = create_sequential_agent_run_live_cancellation()
        slot = cancellation._claim_for_invocation()
        owner = _open_sequential_agent_foreground_execution_owner(cancellation_slot=slot)
        coordinator = owner._coordinator
        scrub = prelaunch._scrub_local_cli_prelaunch_close
        calls = 0

        def interrupt_before_first_scrub(exact_owner, *, coordinator, slot) -> None:
            nonlocal calls
            calls += 1
            self.assertEqual(
                exact_owner._response_construction_settlement_kind,
                "prelaunch_closed",
            )
            if calls == 1:
                raise KeyboardInterrupt
            scrub(exact_owner, coordinator=coordinator, slot=slot)

        with patch.object(
            prelaunch,
            "_scrub_local_cli_prelaunch_close",
            new=interrupt_before_first_scrub,
        ):
            with self.assertRaises(KeyboardInterrupt):
                owner._close_before_response_construction_run()
            self.assertEqual(owner._response_construction_settlement_kind, "prelaunch_closed")
            self.assertIs(owner._coordinator, coordinator)
            self.assertIs(coordinator._live_control_slot, slot)
            self.assertEqual(slot._state, "closed")
            owner._close_before_response_construction_run()

        self.assertEqual(calls, 2)
        self.assertIsNone(owner._coordinator)
        self.assertIsNone(coordinator._live_control_slot)
        self.assertIsNone(owner._response_construction_live_cancellation_slot)

    def test_terminal_scrub_replays_after_coordinator_slot_detach_interruption(self) -> None:
        cancellation = create_sequential_agent_run_live_cancellation()
        slot = cancellation._claim_for_invocation()
        owner = _open_sequential_agent_foreground_execution_owner(cancellation_slot=slot)
        coordinator = owner._coordinator
        scrub = prelaunch._scrub_local_cli_prelaunch_close
        calls = 0

        def detach_slot_then_interrupt(exact_owner, *, coordinator, slot) -> None:
            nonlocal calls
            calls += 1
            if calls == 1:
                self.assertEqual(
                    exact_owner._response_construction_settlement_kind,
                    "prelaunch_closed",
                )
                coordinator._live_control_slot = None
                raise KeyboardInterrupt
            scrub(exact_owner, coordinator=coordinator, slot=slot)

        with patch.object(
            prelaunch,
            "_scrub_local_cli_prelaunch_close",
            new=detach_slot_then_interrupt,
        ):
            with self.assertRaises(KeyboardInterrupt):
                owner._close_before_response_construction_run()
            self.assertIs(owner._coordinator, coordinator)
            self.assertIsNone(coordinator._live_control_slot)
            self.assertIs(owner._response_construction_live_cancellation_slot, slot)
            owner._close_before_response_construction_run()

        self.assertEqual(calls, 2)
        self.assertIsNone(owner._coordinator)
        self.assertIsNone(owner._response_construction_live_cancellation_slot)

    def test_closed_slot_replay_notifies_waiter_after_notify_interruption(self) -> None:
        cancellation = create_sequential_agent_run_live_cancellation()
        slot = cancellation._claim_for_invocation()
        owner = _open_sequential_agent_foreground_execution_owner(cancellation_slot=slot)
        claimed = threading.Event()
        claim_interrupt = type(slot)._claim_interrupt_request_from_nonowner

        def claim_interrupt_and_signal(exact_slot) -> None:
            claim_interrupt(exact_slot)
            claimed.set()

        with (
            patch.object(
                type(slot),
                "_claim_interrupt_request_from_nonowner",
                new=claim_interrupt_and_signal,
            ),
            ThreadPoolExecutor(max_workers=1) as executor,
        ):
            cancellation_result = executor.submit(cancellation.cancel)
            self.assertTrue(claimed.wait(2))
            with (
                patch.object(slot._condition, "notify_all", side_effect=KeyboardInterrupt),
                self.assertRaises(KeyboardInterrupt),
            ):
                owner._close_before_response_construction_run()
            self.assertEqual(slot._state, "closed")
            self.assertEqual(
                owner._response_construction_settlement_kind,
                "prelaunch_closing",
            )
            self.assertFalse(cancellation_result.done())
            owner._close_before_response_construction_run()
            result = cancellation_result.result(timeout=2)

        self.assertEqual(result.state, "unavailable")
        self.assertEqual(owner._response_construction_settlement_kind, "prelaunch_closed")
        self.assertIsNone(owner._coordinator)
        self.assertIsNone(owner._response_construction_live_cancellation_slot)

    def test_no_slot_close_and_http_hooks_path_remain_separate(self) -> None:
        no_slot = _open_sequential_agent_foreground_execution_owner()
        no_slot._close_before_response_construction_run()
        no_slot._close_before_response_construction_run()
        self.assertEqual(no_slot._response_construction_settlement_kind, "prelaunch_closed")

        cancellation = create_sequential_agent_run_live_cancellation()
        slot = cancellation._claim_for_invocation()

        def presenter_factory(*_values: object) -> None:
            return None

        def ready(*_values: object) -> None:
            return None

        http = _open_sequential_agent_foreground_execution_owner(
            cancellation_slot=slot,
            approval_presenter_factory=presenter_factory,
            live_control_ready=ready,
        )
        coordinator = http._coordinator
        with self.assertRaises(RuntimeError):
            http._close_before_response_construction_run()
        self.assertIs(http._coordinator, coordinator)
        self.assertIs(coordinator._live_control_slot, slot)
        self.assertEqual(slot._state, "open")
        self.assertIsNone(http._response_construction_settlement_kind)

        http._close_before_run()
        self.assertIsNone(http._coordinator)
        self.assertEqual(slot._state, "closed")

    def test_exact_slot_close_rejects_wrong_thread_before_mutation(self) -> None:
        cancellation = create_sequential_agent_run_live_cancellation()
        slot = cancellation._claim_for_invocation()
        owner = _open_sequential_agent_foreground_execution_owner(cancellation_slot=slot)
        coordinator = owner._coordinator

        with ThreadPoolExecutor(max_workers=1) as executor:
            error = executor.submit(_close_error, owner).result(timeout=2)

        self.assertIs(type(error), RuntimeError)
        self.assertIs(owner._coordinator, coordinator)
        self.assertIs(coordinator._live_control_slot, slot)
        self.assertEqual(slot._state, "open")
        self.assertIsNone(owner._response_construction_settlement_kind)
        owner._close_before_response_construction_run()

    def test_local_cli_authentication_rejects_foreign_exact_slot(self) -> None:
        cancellation = create_sequential_agent_run_live_cancellation()
        slot = cancellation._claim_for_invocation()
        owner = _open_sequential_agent_foreground_execution_owner(cancellation_slot=slot)
        foreign = create_sequential_agent_run_live_cancellation()._claim_for_invocation()

        owner._coordinator._live_control_slot = foreign
        with self.assertRaises(RuntimeError):
            owner._require_exact_local_cli_owner()
        self.assertIs(owner._response_construction_live_cancellation_slot, slot)

        owner._coordinator._live_control_slot = slot
        owner._require_exact_local_cli_owner()
        owner._close_before_response_construction_run()
        foreign._close_from_owner()

    @unittest.skipUnless(hasattr(os, "fork"), "fork is required")
    def test_exact_slot_close_rejects_child_before_inherited_owner_lock(self) -> None:
        cancellation = create_sequential_agent_run_live_cancellation()
        slot = cancellation._claim_for_invocation()
        owner = _open_sequential_agent_foreground_execution_owner(cancellation_slot=slot)
        coordinator = owner._coordinator

        outcome = _fork_with_held_lock(
            raw_lock=owner._lock,
            operation=owner._close_before_response_construction_run,
        )

        self.assertEqual(outcome, b"rejected")
        self.assertIs(owner._coordinator, coordinator)
        self.assertIs(coordinator._live_control_slot, slot)
        self.assertEqual(slot._state, "open")
        self.assertIsNone(owner._response_construction_settlement_kind)
        owner._close_before_response_construction_run()


def _close_error(owner: object) -> BaseException:
    try:
        owner._close_before_response_construction_run()
    except BaseException as error:
        return error
    raise AssertionError("wrong-thread prelaunch close unexpectedly succeeded")


def _fork_with_held_lock(*, raw_lock: object, operation: object) -> bytes:
    lock_held = threading.Event()
    release_lock = threading.Event()

    def hold_lock() -> None:
        with raw_lock:
            lock_held.set()
            release_lock.wait(5)

    holder = threading.Thread(target=hold_lock, daemon=True)
    holder.start()
    if not lock_held.wait(2):
        raise AssertionError("owner lock was not acquired")
    read_fd, write_fd = os.pipe()
    child = os.fork()
    if child == 0:
        os.close(read_fd)
        try:
            operation()
        except RuntimeError:
            os.write(write_fd, b"rejected")
        except BaseException:
            os.write(write_fd, b"wrong")
        else:
            os.write(write_fd, b"accepted")
        os.close(write_fd)
        os._exit(0)
    os.close(write_fd)
    try:
        readable, _, _ = select.select([read_fd], [], [], 2)
        if not readable:
            os.kill(child, signal.SIGKILL)
            raise AssertionError("child blocked on the inherited owner lock")
        outcome = os.read(read_fd, 16)
    finally:
        os.close(read_fd)
        os.waitpid(child, 0)
        release_lock.set()
        holder.join(2)
    return outcome


if __name__ == "__main__":
    unittest.main()
