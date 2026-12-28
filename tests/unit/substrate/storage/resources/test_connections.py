"""Adversarial resource lifecycle and bounded concurrency, without native I/O."""

import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
from contextvars import copy_context
from threading import Barrier, Event, get_ident
from time import monotonic
from unittest.mock import patch

from branespace.data_layer.common.transactions.connections import (
    ConnectionOwner,
    StorageVisitCounter,
)
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable
from branespace.kernel.ports.substrate.transactions import (
    TransactionAdmissionBusy,
    TransactionOutcomeUnknownError,
    TransactionScopeError,
)

from .fixture import Transports, wait_state


class ConnectionOwnerLifecycleTests(unittest.TestCase):
    def test_visit_counter_counts_acquisitions_once_and_separates_failed_admission(self):
        source, counter = Transports(), StorageVisitCounter()
        with counter.capture():
            with source.owner.lease("private destination", readonly=False) as root:
                with source.owner.lease("private secret", readonly=True) as nested:
                    nested.mark_reusable()
                with source.owner.lease(
                    "private grant", readonly=True, confirmation=True
                ) as confirm:
                    confirm.mark_reusable()
                root.mark_reusable()
            source.owner.close()
            with (
                self.assertRaises(CoreStorageUnavailable),
                source.owner.lease("private destination", readonly=True),
            ):
                pass
        result = counter.snapshot()
        self.assertEqual(result["visits"], 3)
        self.assertEqual(result["failed_acquisitions"], 1)
        self.assertEqual(
            {row["role"] for row in result["rows"]}, {"root", "nested", "confirmation"}
        )
        self.assertNotIn("private", str(result))
        self.assertNotIn("/Users/", str(result))

    def test_caught_unknown_outcome_cannot_be_marked_clean(self):
        source = Transports()
        with source.owner.lease("write", readonly=False) as lease:
            lease.discard()
            with self.assertRaises(TransactionScopeError):
                lease.mark_reusable()
        self.assertTrue(source.handles[0].closed)
        source.owner.close()

    def test_failed_close_preserves_original_unknown_outcome(self):
        source = Transports()
        error = TransactionOutcomeUnknownError("private unknown outcome")
        with (
            self.assertRaises(TransactionOutcomeUnknownError) as raised,
            source.owner.lease("write", readonly=False) as lease,
        ):
            lease.connection.fail_close = True
            raise error
        self.assertIs(raised.exception, error)
        self.assertEqual(source.owner.state().failed_closures, 1)

    def test_wrong_thread_return_fences_without_calling_native_close_or_rewriting_result(self):
        source = Transports()
        context = source.owner.lease("write", readonly=False)
        lease = context.__enter__()
        handle = lease.connection
        with ThreadPoolExecutor(max_workers=1) as executor:
            executor.submit(context.__exit__, None, None, None).result(timeout=1)
        self.assertEqual(handle.close_calls, 0)
        self.assertEqual((source.owner.state().owned, source.owner.state().failed_closures), (1, 1))
        with self.assertRaises(CoreStorageUnavailable):
            source.owner.close()

    def test_nesting_and_cross_thread_context_rejected_before_waiting(self):
        source = Transports()
        with source.owner.lease("write", readonly=False):
            with (
                self.assertRaises(TransactionScopeError),
                source.owner.lease("nested-writer", readonly=False),
            ):
                self.fail("Nested writer admitted")
            with (
                source.owner.lease("read", readonly=True),
                self.assertRaises(TransactionScopeError),
                source.owner.lease("deep", readonly=True),
            ):
                self.fail("Extra depth admitted")
            inherited = copy_context()

            def cross_thread():
                with source.owner.lease("cross-thread", readonly=True):
                    self.fail("Cross-thread chain admitted")

            with (
                ThreadPoolExecutor(max_workers=1) as executor,
                self.assertRaises(TransactionScopeError),
            ):
                executor.submit(inherited.run, cross_thread).result(timeout=1)
        with source.owner.lease("confirmation", readonly=True, confirmation=True):
            inherited = copy_context()
            self.assertEqual((source.owner.state().roots, source.owner.state().active), (1, 1))
            for confirmation in (False, True):
                with (
                    self.assertRaises(TransactionScopeError),
                    source.owner.lease("ordinary", readonly=True, confirmation=confirmation),
                ):
                    self.fail("Confirmation acquired another resource")
            with (
                ThreadPoolExecutor(max_workers=1) as executor,
                self.assertRaises(TransactionScopeError),
            ):
                executor.submit(inherited.run, cross_thread).result(timeout=1)
        with self.assertRaises(TransactionScopeError):
            inherited.run(cross_thread)
        with (
            self.assertRaises(TransactionScopeError),
            source.owner.lease("writable-confirmation", readonly=False, confirmation=True),
        ):
            self.fail("Standalone confirmation admitted a writer")
        source.owner.close()


class ConnectionOwnerConcurrencyTests(unittest.TestCase):
    def test_four_roots_preserve_nested_reads_confirmation_and_physical_bound(self):
        source = Transports(root_capacity=4)
        entered, release = Barrier(5), Event()
        confirmed = Event()

        def worker(index):
            with source.owner.lease("root", readonly=True) as root:
                with source.owner.lease("nested", readonly=True) as nested:
                    entered.wait(timeout=2)
                    if index == 0:
                        with source.owner.lease(
                            "confirm", readonly=True, confirmation=True
                        ) as proof:
                            confirmed.set()
                            self.assertTrue(release.wait(2))
                            proof.mark_reusable()
                    else:
                        self.assertTrue(release.wait(2))
                    nested.mark_reusable()
                root.mark_reusable()

        with ThreadPoolExecutor(max_workers=4) as executor:
            futures = [executor.submit(worker, i) for i in range(4)]
            try:
                entered.wait(timeout=2)
                self.assertTrue(confirmed.wait(2))
                state = source.owner.state()
                self.assertEqual((state.roots, state.active, state.owned), (4, 9, 9))
                for confirmation in (False, True):
                    with (
                        self.assertRaises(TransactionAdmissionBusy),
                        source.owner.lease(
                            "fifth root", readonly=True, confirmation=confirmation, nonblocking=True
                        ),
                    ):
                        self.fail("A fifth independent root was admitted")
            finally:
                release.set()
            for future in futures:
                future.result(timeout=2)
        self.assertEqual(source.peak, 9)
        self.assertEqual(source.owner.state().idle, 9)
        source.owner.close()

    def test_root_capacity_is_strict_and_bounded(self):
        for value in (0, -1, 5, True, 2.0, "4"):
            with self.subTest(value=value), self.assertRaises(ValueError):
                Transports(root_capacity=value)

    def _vacant_slot_admission(self, *, confirmation=False, release_all=False, outcome="serve"):
        """Ordinary and standalone confirmation reads share the root FIFO."""
        source = Transports()
        owner, clock = source.owner, [10.0]
        active_count, older_count = 2, 16
        released_count = active_count if release_all else 1
        held = [Event() for _ in range(active_count)]
        releases = [Event() for _ in range(active_count)]
        parked = [Event() for _ in range(older_count)]
        pause, resume = Event(), Event()
        threads, order = {}, []
        original_wait = owner._condition.wait

        def delayed_wait(timeout=None):
            result = original_wait(timeout)
            index = threads.get(get_ident())
            if index is not None and index < older_count and pause.is_set() and not resume.is_set():
                owner._condition.release()
                try:
                    parked[index].set()
                    self.assertTrue(resume.wait(2), "Older FIFO ticket was not released")
                finally:
                    owner._condition.acquire()
            return result

        def blocker(index):
            with owner.lease("held", readonly=True, confirmation=confirmation):
                held[index].set()
                self.assertTrue(releases[index].wait(2))

        def queued(index):
            with owner._condition:
                threads[get_ident()] = index
            with owner.lease("queued", readonly=True, confirmation=confirmation):
                order.append(index)

        def waiters(state):
            self.assertEqual(state.confirmation_waiters, 0)
            return state.root_waiters

        with (
            patch(
                "branespace.data_layer.common.transactions.connections.monotonic", lambda: clock[0]
            ),
            patch.object(owner._condition, "wait", side_effect=delayed_wait),
            ThreadPoolExecutor(max_workers=20) as executor,
        ):
            blockers = [executor.submit(blocker, index) for index in range(active_count)]
            pending = []
            try:
                self.assertTrue(all(event.wait(1) for event in held))
                for index in range(older_count):
                    pending.append(executor.submit(queued, index))
                    wait_state(owner, lambda state, expected=index + 1: waiters(state) == expected)
                pause.set()
                for index in range(released_count):
                    releases[index].set()
                    blockers[index].result(timeout=1)
                self.assertTrue(all(event.wait(1) for event in parked))
                self.assertEqual(owner.state().active, active_count - released_count)
                for index in range(older_count, older_count + released_count):
                    pending.append(executor.submit(queued, index))
                    wait_state(owner, lambda state, expected=index + 1: waiters(state) == expected)
                self.assertEqual(waiters(owner.state()), older_count + released_count)
                self.assertEqual(order, [], "New work passed a parked older ticket")
                with (
                    self.assertRaises(TransactionAdmissionBusy),
                    owner.lease("over-total", readonly=True, confirmation=confirmation),
                ):
                    self.fail("Outstanding request limit was exceeded")
                with (
                    patch.object(owner._condition, "wait", side_effect=AssertionError("waited")),
                    self.assertRaises(TransactionAdmissionBusy),
                    owner.lease(
                        "nonblocking", readonly=True, confirmation=confirmation, nonblocking=True
                    ),
                ):
                    self.fail("Nonblocking work overtook an older ticket")
                if outcome == "expire":
                    clock[0] += 3
                elif outcome == "close":
                    if owner.state().active:
                        with self.assertRaises(CoreStorageUnavailable):
                            owner.close()
                    else:
                        owner.close()
                resume.set()
                with owner._condition:
                    owner._condition.notify_all()
                for future in pending:
                    if outcome == "serve":
                        future.result(timeout=1)
                    else:
                        error = (
                            TransactionAdmissionBusy
                            if outcome == "expire"
                            else CoreStorageUnavailable
                        )
                        with self.assertRaises(error):
                            future.result(timeout=1)
                self.assertEqual(waiters(owner.state()), 0)
                if outcome == "serve":
                    self.assertEqual(sorted(order), list(range(older_count + released_count)))
                    if not release_all:
                        self.assertEqual(order, sorted(order), "FIFO order changed")
                else:
                    self.assertEqual(order, [], "Expired or closed request entered its body")
            finally:
                resume.set()
                for event in releases:
                    event.set()
                with owner._condition:
                    owner._condition.notify_all()
            for future in blockers:
                future.result(timeout=1)
        owner.close()
        self.assertEqual((source.live, owner.state().active, owner.state().owned), (0, 0, 0))
        self.assertLessEqual(source.peak, active_count)

    def test_expired_vacant_slot_waiters_cannot_enter_and_leave_no_queue_entries(self):
        for confirmation in (False, True):
            with self.subTest(confirmation=confirmation):
                self._vacant_slot_admission(confirmation=confirmation, outcome="expire")

    def test_close_releases_all_vacant_slot_waiters_without_entering_bodies(self):
        for confirmation in (False, True):
            with self.subTest(confirmation=confirmation):
                self._vacant_slot_admission(confirmation=confirmation, outcome="close")

    def test_two_roots_keep_nested_confirmation_capacity_with_standalone_queued(self):
        source = Transports()
        owner = source.owner
        nested = [Event(), Event()]
        start, entered, finish = ([Event(), Event()] for _ in range(3))
        release_confirmation, release_roots = [Event(), Event()], Event()
        standalone_entered = Event()

        def worker(index):
            with (
                owner.lease("write", readonly=False) as root,
                owner.lease("read", readonly=True) as child,
            ):
                nested[index].set()
                self.assertTrue(start[index].wait(2))
                with owner.lease("confirmation", readonly=True, confirmation=True) as proof:
                    self.assertEqual(len({root.connection, child.connection, proof.connection}), 3)
                    entered[index].set()
                    self.assertTrue(release_confirmation[index].wait(2))
                finish[index].set()
                self.assertTrue(release_roots.wait(2))

        def standalone():
            with owner.lease("standalone", readonly=True, confirmation=True):
                standalone_entered.set()

        with ThreadPoolExecutor(max_workers=3) as executor:
            workers = [executor.submit(worker, index) for index in range(2)]
            try:
                self.assertTrue(all(event.wait(1) for event in nested))
                pending = executor.submit(standalone)
                wait_state(owner, lambda state: state.root_waiters == 1)
                start[0].set()
                self.assertTrue(entered[0].wait(1))
                start[1].set()
                wait_state(owner, lambda state: state.confirmation_waiters == 1)
                state = owner.state()
                self.assertEqual((state.roots, state.active, state.owned), (2, 5, 5))
                self.assertFalse(standalone_entered.is_set())
                release_confirmation[0].set()
                self.assertTrue(finish[0].wait(1))
                self.assertTrue(entered[1].wait(1))
                self.assertFalse(standalone_entered.is_set())
                release_confirmation[1].set()
                self.assertTrue(finish[1].wait(1))
                state = owner.state()
                self.assertEqual(
                    (state.active, state.root_waiters, state.confirmation_waiters), (4, 1, 0)
                )
                self.assertFalse(state.closing)
            finally:
                for event in (*start, *release_confirmation):
                    event.set()
                release_roots.set()
            for future in workers:
                future.result(timeout=1)
            pending.result(timeout=1)
        self.assertTrue(standalone_entered.is_set())
        self.assertEqual(source.peak, 5)
        state = owner.state()
        self.assertEqual((state.active, state.root_waiters, state.confirmation_waiters), (0, 0, 0))
        self.assertFalse(state.closing)
        owner.close()
        self.assertEqual((source.live, owner.state().owned), (0, 0))

    def test_root_waiters_are_fifo_bounded_and_nonblocking_never_waits(self):
        source = Transports()
        held, releases = [Event(), Event()], [Event(), Event()]
        order = []

        def blocker(index):
            with source.owner.lease("read", readonly=True):
                held[index].set()
                self.assertTrue(releases[index].wait(1))

        def queued(index):
            with source.owner.lease("read", readonly=True):
                order.append(index)

        with ThreadPoolExecutor(max_workers=18) as executor:
            blockers = [executor.submit(blocker, index) for index in range(2)]
            self.assertTrue(all(event.wait(1) for event in held))
            pending = []
            for index in range(1, 17):
                pending.append(executor.submit(queued, index))
                wait_state(
                    source.owner, lambda state, expected=index: state.root_waiters == expected
                )
            try:
                with (
                    self.assertRaises(TransactionAdmissionBusy),
                    source.owner.lease("full", readonly=True),
                ):
                    self.fail("Queue bound exceeded")
                with (
                    patch.object(
                        source.owner._condition,
                        "wait",
                        side_effect=AssertionError("nonblocking waited"),
                    ),
                    self.assertRaises(TransactionAdmissionBusy),
                    source.owner.lease("immediate", readonly=True, nonblocking=True),
                ):
                    self.fail("Saturated owner admitted nonblocking work")
                releases[0].set()
                for future in pending:
                    future.result(timeout=1)
                self.assertEqual(order, list(range(1, 17)))
            finally:
                for event in releases:
                    event.set()
            for future in blockers:
                future.result(timeout=1)
        source.owner.close()

    def test_fresh_binding_is_evaluated_after_wait_not_when_request_queues(self):
        source = Transports()
        held, release = Barrier(3), Event()

        def blocker():
            with source.owner.lease("read", readonly=True):
                held.wait(timeout=1)
                self.assertTrue(release.wait(1))

        def queued():
            with source.owner.lease("read", readonly=True) as lease:
                return lease.connection.binding

        with ThreadPoolExecutor(max_workers=3) as executor:
            blockers = [executor.submit(blocker) for _ in range(2)]
            held.wait(timeout=1)
            pending = executor.submit(queued)
            wait_state(source.owner, lambda state: state.root_waiters == 1)
            source.binding = ("selected-store", "credential-generation-2")
            release.set()
            self.assertEqual(pending.result(timeout=1), source.binding)
            for future in blockers:
                future.result(timeout=1)
        source.owner.close()

    def test_bounded_wait_and_cancelled_waiter_remove_queue_entries(self):
        source = Transports(wait_timeout=0.02)
        held, release = Barrier(3), Event()

        def blocker():
            with source.owner.lease("read", readonly=True):
                held.wait(timeout=1)
                self.assertTrue(release.wait(1))

        with ThreadPoolExecutor(max_workers=2) as executor:
            blockers = [executor.submit(blocker) for _ in range(2)]
            held.wait(timeout=1)
            try:
                started = monotonic()
                with (
                    self.assertRaises(TransactionAdmissionBusy),
                    source.owner.lease("timeout", readonly=True),
                ):
                    self.fail("Wait should expire")
                self.assertLess(monotonic() - started, 0.5)
                self.assertEqual(source.owner.state().root_waiters, 0)
                with (
                    patch.object(source.owner._condition, "wait", side_effect=KeyboardInterrupt),
                    self.assertRaises(KeyboardInterrupt),
                    source.owner.lease("cancelled", readonly=True),
                ):
                    self.fail("Cancelled waiter entered body")
                self.assertEqual(source.owner.state().root_waiters, 0)
            finally:
                release.set()
            for future in blockers:
                future.result(timeout=1)
        source.owner.close()

    def test_dependent_confirmation_timeout_and_close_release_only_its_queue(self):
        for outcome in ("expire", "close"):
            with self.subTest(outcome=outcome):
                source, clock = Transports(), [10.0]
                owner = source.owner
                active, release = Event(), Event()

                def holder(owner=owner, active=active, release=release):
                    with (
                        owner.lease("root", readonly=False),
                        owner.lease("proof", readonly=True, confirmation=True),
                    ):
                        active.set()
                        self.assertTrue(release.wait(2))

                def pending_confirmation(owner=owner):
                    with (
                        owner.lease("root", readonly=False),
                        owner.lease("proof", readonly=True, confirmation=True),
                    ):
                        self.fail("Expired or closing dependent confirmation entered its body")

                with (
                    patch(
                        "branespace.data_layer.common.transactions.connections.monotonic",
                        lambda clock=clock: clock[0],
                    ),
                    ThreadPoolExecutor(max_workers=2) as executor,
                ):
                    first = executor.submit(holder)
                    try:
                        self.assertTrue(active.wait(1))
                        pending = executor.submit(pending_confirmation)
                        wait_state(owner, lambda state: state.confirmation_waiters == 1)
                        self.assertEqual((owner.state().roots, owner.state().active), (2, 3))
                        if outcome == "expire":
                            clock[0] += 3
                            error = TransactionAdmissionBusy
                            with owner._condition:
                                owner._condition.notify_all()
                        else:
                            error = CoreStorageUnavailable
                            with self.assertRaises(CoreStorageUnavailable):
                                owner.close()
                        with self.assertRaises(error):
                            pending.result(timeout=1)
                        state = owner.state()
                        self.assertEqual(
                            (state.roots, state.active, state.confirmation_waiters), (1, 2, 0)
                        )
                    finally:
                        release.set()
                    first.result(timeout=1)
                owner.close()
                self.assertEqual(
                    (source.live, owner.state().active, owner.state().owned), (0, 0, 0)
                )

    def test_standalone_open_failure_releases_root_without_releasing_live_confirmation(self):
        source = Transports()
        owner = source.owner
        active, release = Event(), Event()

        def holder():
            with (
                owner.lease("root", readonly=False),
                owner.lease("proof", readonly=True, confirmation=True),
            ):
                active.set()
                self.assertTrue(release.wait(2))

        with ThreadPoolExecutor(max_workers=1) as executor:
            first = executor.submit(holder)
            try:
                self.assertTrue(active.wait(1))
                with (
                    patch.object(source, "fail_open", True),
                    self.assertRaises(OSError),
                    owner.lease("standalone", readonly=True, confirmation=True),
                ):
                    self.fail("Failed standalone opener entered its body")
                state = owner.state()
                self.assertEqual((state.roots, state.active, state.confirmation_waiters), (1, 2, 0))
                self.assertFalse(state.closing)
                with owner.lease("other-root", readonly=True):
                    self.assertEqual((owner.state().roots, owner.state().active), (2, 3))
            finally:
                release.set()
            first.result(timeout=1)
        owner.close()
        self.assertEqual((source.live, owner.state().active, owner.state().owned), (0, 0, 0))

    def test_shutdown_during_open_rejects_body_and_cleans_new_transport(self):
        source = Transports()
        opening, release = Event(), Event()

        def on_open():
            opening.set()
            self.assertTrue(release.wait(1))

        def acquire():
            with source.owner.lease("read", readonly=True):
                self.fail("Shutdown acquisition entered caller body")

        source.on_open = on_open
        with ThreadPoolExecutor(max_workers=1) as executor:
            pending = executor.submit(acquire)
            self.assertTrue(opening.wait(1))
            with self.assertRaises(CoreStorageUnavailable):
                source.owner.close()
            release.set()
            with self.assertRaises(CoreStorageUnavailable):
                pending.result(timeout=1)
        source.owner.close()
        self.assertTrue(source.owner.state().closed)
        self.assertEqual(source.live, 0)

    def test_shutdown_wakes_queued_requests_without_admitting_their_bodies(self):
        source = Transports()
        held, release = Barrier(3), Event()

        def blocker():
            with source.owner.lease("read", readonly=True):
                held.wait(timeout=1)
                self.assertTrue(release.wait(1))

        def queued():
            with source.owner.lease("read", readonly=True):
                self.fail("Closing owner admitted queued work")

        with ThreadPoolExecutor(max_workers=3) as executor:
            blockers = [executor.submit(blocker) for _ in range(2)]
            held.wait(timeout=1)
            pending = executor.submit(queued)
            wait_state(source.owner, lambda state: state.root_waiters == 1)
            try:
                with self.assertRaises(CoreStorageUnavailable):
                    source.owner.close()
                with self.assertRaises(CoreStorageUnavailable):
                    pending.result(timeout=1)
                self.assertEqual(source.owner.state().root_waiters, 0)
            finally:
                release.set()
            for future in blockers:
                future.result(timeout=1)
        source.owner.close()
        self.assertTrue(source.owner.state().closed)

    def test_parallel_open_reservations_never_overshoot_global_cap(self):
        source = Transports()
        for profile in range(4):
            with source.owner.lease(profile, readonly=True) as lease:
                lease.mark_reusable()
        entered, release = Barrier(3), Event()

        def worker(profile):
            with source.owner.lease(profile, readonly=True) as lease:
                entered.wait(timeout=1)
                self.assertTrue(release.wait(1))
                lease.mark_reusable()

        with ThreadPoolExecutor(max_workers=2) as executor:
            pending = [executor.submit(worker, index) for index in (4, 5)]
            entered.wait(timeout=1)
            self.assertLessEqual(source.peak, 5)
            self.assertLessEqual(source.owner.state().owned, 5)
            release.set()
            for future in pending:
                future.result(timeout=1)
        source.owner.close()

    def test_constructor_rejects_unbounded_wait_configuration(self):
        for timeout in (0, -1, 2.1, float("inf"), float("nan"), True):
            with self.assertRaises(ValueError):
                ConnectionOwner(
                    binding=lambda: None, opener=lambda *_: ExitStack(), wait_timeout=timeout
                )
