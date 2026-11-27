"""Root tickets have a finite budget for the native work queued ahead of them."""

import unittest
from unittest.mock import patch

from branespace.data_layer.common.transactions.connections import ConnectionOwner
from branespace.kernel.ports.substrate.transactions import TransactionAdmissionBusy
from tests.unit.substrate.storage.resources.fixture import Transports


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
