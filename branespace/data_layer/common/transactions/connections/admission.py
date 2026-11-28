"""Scheduling of independent physical leases, before any native checkout."""

from contextvars import ContextVar
from dataclasses import dataclass

# The bundled adapters allow five seconds for one native writer lock wait.
_NATIVE_WRITER_WAIT_SECONDS = 5

# A closed command knows it will write before it opens its phase. General
# writable phases may read first and depend on a separate writer committing.
closed_writer_checkout = ContextVar("closed_writer_checkout", default=False)


@dataclass(frozen=True, eq=False, slots=True)
class RootTicket:
    readonly: bool
    closed_writer: bool = False


class RootAdmission:
    """Choose the oldest ticket that can use the currently available capacity."""

    def __init__(self, roots, capacity, writer_limit):
        self.active = len(roots)
        self.regular = sum(not root.reader_relief for root in roots)
        self.writers = sum(not root.ticket.readonly for root in roots)
        self.closed_writer = any(root.ticket.closed_writer for root in roots)
        self.capacity = capacity
        self.writer_limit = writer_limit
        self.relief_available = (
            writer_limit == capacity and self.writers > 0 and self.regular == len(roots)
        )

    def eligible(self, ticket):
        if ticket.readonly:
            if not self.writers:
                return self.active < self.capacity
            return self.regular < self.capacity or self.relief_available
        return (
            self.regular < self.capacity
            and self.writers < self.writer_limit
            and not (ticket.closed_writer and self.closed_writer)
        )

    def first_eligible(self, ticket, queue):
        return (
            self.eligible(ticket)
            and next((other for other in queue if self.eligible(other)), ticket) is ticket
        )

    def writer_wait(self, ticket, queue, service_seconds):
        # Writers previously inside the native singleton queue got time for
        # earlier writers to run. Preserve that time when moving the wait
        # before checkout. A saturated pool of readers retains its own timeout.
        if ticket.readonly:
            return 0
        writers_ahead = self.writers + sum(not other.readonly for other in queue)
        if writers_ahead < self.writer_limit and not (
            ticket.closed_writer
            and (self.closed_writer or any(other.closed_writer for other in queue))
        ):
            return 0
        return (service_seconds or _NATIVE_WRITER_WAIT_SECONDS) * (1 + writers_ahead)

    def outstanding_limit(self, ticket, queue, active):
        # Keep a place for an arriving reader even when every writer is queued.
        if (
            not ticket.readonly
            and active == self.writers
            and all(not other.readonly for other in queue)
        ):
            return 17
        return 18
