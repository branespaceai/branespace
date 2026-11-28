"""Root tickets have a finite budget for the native work queued ahead of them."""

import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
from contextvars import Context
from functools import partial
from threading import Event
from unittest.mock import patch

from branespace.data_layer.common.transactions.connections import ConnectionOwner
from branespace.data_layer.common.transactions.connections.admission import (
    RootTicket,
    closed_writer_checkout,
)
from branespace.kernel.ports.substrate.transactions import TransactionAdmissionBusy

from .fixture import Transports, wait_state


class RootServiceBudgetTests(unittest.TestCase):
    def test_deadline_is_fixed_at_entry_and_only_counts_prior_root_batches(self):
        source = Transports()
        owner = ConnectionOwner(
            binding=lambda: source.binding,
            opener=source.open,
            root_capacity=2,
            wait_timeout=0.1,
            root_service_timeout=5,
        )
        self.addCleanup(owner.close)
        # Reserve capacity without inheriting another request's context.
        for _ in range(2):
            token = owner._reserve(readonly=True, confirmation=False, nonblocking=False)
            self.addCleanup(owner._release, token)
        for ahead, budget in ((0, 5), (1, 5), (2, 10), (4, 15)):
            with self.subTest(ahead=ahead):
                queue = owner._root_waiters
                queue.extend(object() for _ in range(ahead))
                clock = [100.0]
                waits = []

                def advance(seconds, waits=waits, clock=clock, queue=queue):
                    waits.append(seconds)
                    if len(waits) == 1:
                        queue.extend((object(), object()))
                        clock[0] += 1
                    else:
                        clock[0] += seconds

                try:
                    with (
                        patch(
                            "branespace.data_layer.common.transactions.connections.monotonic",
                            side_effect=lambda clock=clock: clock[0],
                        ),
                        patch.object(owner._condition, "wait", side_effect=advance),
                        self.assertRaises(TransactionAdmissionBusy),
                    ):
                        owner._reserve(readonly=True, confirmation=True, nonblocking=False)
                    self.assertEqual(waits, [budget, budget - 1])
                    self.assertEqual(len(queue), ahead + 2)
                finally:
                    queue.clear()

    def test_budget_must_fit_the_native_wait_even_for_the_full_queue(self):
        for budget in (True, 0, -1, float("nan"), float("inf"), 1e300):
            with self.subTest(budget=budget), self.assertRaises(ValueError):
                ConnectionOwner(
                    binding=lambda: (), opener=lambda *_: None, root_service_timeout=budget
                )


class WriterAdmissionTests(unittest.TestCase):
    def selected_owner(self, capacity=3):
        source = Transports()
        owner = ConnectionOwner(
            binding=lambda: source.binding,
            opener=source.open,
            root_capacity=capacity,
            writer_root_limit=2,
            root_service_timeout=3,
        )
        self.addCleanup(owner.close)
        return owner

    def hold(self, owner, *, readonly, closed=False, confirmation=False):
        # Each root belongs to an independent request, even on the test thread.
        context = Context()
        context.run(closed_writer_checkout.set, closed)
        stack = ExitStack()
        context.run(
            stack.enter_context,
            owner.lease("fixture", readonly=readonly, confirmation=confirmation, nonblocking=True),
        )
        release = partial(context.run, stack.close)
        self.addCleanup(release)
        return release

    def test_closed_writes_share_the_writer_limit_and_reserve_reader_capacity(self):
        for capacity in (2, 3, 4):
            with self.subTest(capacity=capacity):
                owner = self.selected_owner(capacity)
                first = self.hold(owner, readonly=False, closed=True)
                with self.assertRaises(TransactionAdmissionBusy):
                    self.hold(owner, readonly=False, closed=True)
                ordinary = self.hold(owner, readonly=False)
                with self.assertRaises(TransactionAdmissionBusy):
                    self.hold(owner, readonly=False)
                reads = [self.hold(owner, readonly=True, confirmation=True)]
                if capacity == 4:
                    reads.append(self.hold(owner, readonly=True))
                self.assertEqual(owner.state().roots, max(3, capacity))
                with self.assertRaises(TransactionAdmissionBusy):
                    self.hold(owner, readonly=True)
                ordinary()
                with self.assertRaises(TransactionAdmissionBusy):
                    self.hold(owner, readonly=False, closed=True)
                first()
                self.hold(owner, readonly=False, closed=True)()
                for release in reads:
                    release()
                self.assertEqual(owner.state().roots, 0)

    def test_two_root_provider_preserves_read_only_checkout_capacity(self):
        owner = self.selected_owner(capacity=2)
        self.hold(owner, readonly=True)
        writer = self.hold(owner, readonly=False)
        self.hold(owner, readonly=True, confirmation=True)
        writer()
        with self.assertRaises(TransactionAdmissionBusy):
            self.hold(owner, readonly=True)
        # Two readers are still active. A following writer can occupy the
        # vacated writer slot and keep work moving.
        self.hold(owner, readonly=False)()

    def test_writer_deadline_accounts_for_other_writers_queued_behind_readers(self):
        source = Transports()
        owner = ConnectionOwner(
            binding=lambda: source.binding,
            opener=source.open,
            root_capacity=3,
            writer_root_limit=2,
            wait_timeout=0.5,
        )
        self.addCleanup(owner.close)
        for _ in range(3):
            self.hold(owner, readonly=True)

        for incoming_closed, earlier_writers, minimum_wait in (
            (True, (), 0.5),
            (True, (True,), 5),
            (False, (True, False), 10),
        ):
            with self.subTest(incoming_closed=incoming_closed, earlier_writers=earlier_writers):
                queue, clock, waits = owner._root_waiters, [10.0], []
                queue.extend(
                    RootTicket(readonly=False, closed_writer=closed) for closed in earlier_writers
                )

                def wake(seconds, waits=waits, queue=queue, clock=clock):
                    waits.append(seconds)
                    if len(waits) == 1:
                        queue.append(RootTicket(readonly=False))
                        clock[0] += 0.25
                    else:
                        clock[0] += seconds

                try:
                    with (
                        patch(
                            "branespace.data_layer.common.transactions.connections.monotonic",
                            side_effect=lambda clock=clock: clock[0],
                        ),
                        patch.object(owner._condition, "wait", side_effect=wake),
                        closed_writer_checkout.set(incoming_closed),
                        self.assertRaises(TransactionAdmissionBusy),
                        owner.lease("waiting writer", readonly=False),
                    ):
                        self.fail("Read-held pool admitted an extra writer")
                    if not earlier_writers:
                        self.assertEqual(waits[0], 0.5)
                    self.assertGreaterEqual(waits[0], minimum_wait)
                    self.assertEqual(waits, [waits[0], waits[0] - 0.25])
                finally:
                    queue.clear()

    def test_oldest_eligible_request_wins_and_nonblocking_requests_cannot_barge(self):
        owner = self.selected_owner()
        writer = self.hold(owner, readonly=False)
        self.hold(owner, readonly=False)
        reader = self.hold(owner, readonly=True)
        with ThreadPoolExecutor(max_workers=4) as workers, ExitStack() as releases:

            def enqueue(readonly, waiting):
                entered, release = Event(), Event()
                releases.callback(release.set)

                def visit():
                    with owner.lease("fixture", readonly=readonly):
                        entered.set()
                        self.assertTrue(release.wait(5))

                future = workers.submit(visit)
                wait_state(owner, lambda state: state.root_waiters == waiting)
                return entered, release, future

            w1, release_w1, first_writer = enqueue(False, 1)
            r1, release_r1, first_reader = enqueue(True, 2)
            r2, release_r2, next_reader = enqueue(True, 3)
            w2, release_w2, next_writer = enqueue(False, 4)

            # Suppress scheduler races between freeing a slot and the late
            # nonblocking request. The oldest eligible ticket owns that slot.
            with owner._condition:
                reader()
                with self.assertRaises(TransactionAdmissionBusy):
                    self.hold(owner, readonly=True)
            self.assertTrue(r1.wait(1))
            self.assertFalse(w1.is_set() or r2.is_set() or w2.is_set())
            release_r1.set()
            self.assertTrue(r2.wait(1))
            with owner._condition:
                writer()
                with self.assertRaises(TransactionAdmissionBusy):
                    self.hold(owner, readonly=False)
            self.assertTrue(w1.wait(1))
            self.assertFalse(w2.is_set())
            release_w1.set()
            self.assertTrue(w2.wait(1))
            release_w2.set()
            release_r2.set()
            for future in (first_writer, next_writer, first_reader, next_reader):
                future.result(timeout=1)

    def test_saturated_writer_queue_leaves_room_for_a_reader(self):
        owner = self.selected_owner()
        writers = [self.hold(owner, readonly=False) for _ in range(2)]

        def write():
            with owner.lease("writer", readonly=False):
                pass

        with ThreadPoolExecutor(max_workers=15) as workers:
            pending = []
            try:
                for count in range(1, 16):
                    pending.append(workers.submit(write))
                    wait_state(owner, lambda state, count=count: state.root_waiters == count)
                with (
                    owner._condition,
                    patch.object(
                        owner._condition,
                        "wait",
                        side_effect=AssertionError("full writer queue waited"),
                    ),
                    self.assertRaises(TransactionAdmissionBusy),
                ):
                    write()
                self.assertEqual(owner.state().root_waiters, 15)
                with owner.lease("reader", readonly=True, nonblocking=True):
                    self.assertEqual(owner.state().roots + owner.state().root_waiters, 18)
            finally:
                for release in writers:
                    release()
            for item in pending:
                item.result(timeout=2)

    def test_failed_closed_writer_releases_capacity_for_another_request(self):
        owner = self.selected_owner()
        with closed_writer_checkout.set(True):
            with self.assertRaises(ValueError), owner.lease("writer", readonly=False):
                # Dependent work must still be admitted under the writer.
                with (
                    owner.lease("nested", readonly=True),
                    owner.lease("proof", readonly=True, confirmation=True),
                ):
                    self.assertEqual((owner.state().roots, owner.state().active), (1, 3))
                raise ValueError("fixture body failed")
            with owner.lease("writer", readonly=False, nonblocking=True):
                self.assertEqual(owner.state().roots, 1)
        self.assertEqual((owner.state().active, owner.state().root_waiters), (0, 0))
