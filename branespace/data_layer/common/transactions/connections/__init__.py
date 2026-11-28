"""Bounded physical transport ownership shared by selected storage adapters.

This owner has no transaction, authority, repository, or application cache. Each
lease receives a fresh adapter UOW. The opener is a transport-only context
manager: it yields the unchanged native object and closes it on normal exit;
failed entry must clean up its own partially opened resource or raise
ConnectionOpenCleanupError when a known open cannot be closed. Its context is
never asked to interpret a caller transaction exception.

The default profile reserves two root chains; an adapter may admit up to four.
Selected adapters bound writers before checkout and keep room for independent
readers. When both regular roots can write, one extra read chain opens under
writer pressure. Each root reserves one additional readonly lease. Live chains
share one independent confirmation slot. Standalone confirmation readers use
root capacity and cannot borrow recursively. Idle transports count against
the physical limit of two leases per possible root plus one (at most nine).
At most eighteen ordinary roots and two confirmations may be outstanding, counting
both active and queued requests. Vacant slots go to the oldest eligible ticket.
Queued requests cannot enter after their wait deadline.
Profiles and freshly resolved private bindings are compared only in memory;
they must be immutable adapter values and are never included in diagnostics.

Lease return defaults to discard. The adapter explicitly attests successful
transaction/guard/cursor/session cleanup before reuse. Cleanup failure fences
the owner but does not turn an acknowledged transaction into an apparent
rollback: the original body result or exception survives, and admission/close
reports the latched failure. A failed one-shot opener exit remains owned and
failed; retrying its exhausted generator cannot establish a successful close.
"""

import sys
from collections import Counter, deque
from contextlib import contextmanager, suppress
from contextvars import ContextVar
from dataclasses import dataclass
from threading import TIMEOUT_MAX, Condition, Lock, get_ident
from time import monotonic
from weakref import ref

from branespace.data_layer.common.transactions.fact_retention import SelectedFactRetention
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable
from branespace.kernel.ports.substrate.transactions import (
    TransactionAdmissionBusy,
    TransactionScopeError,
)

from .admission import RootAdmission, RootTicket, closed_writer_checkout
from .local_changes import (
    PROMPT_DEPENDENCIES as PROMPT_DEPENDENCIES,
)
from .local_changes import (
    LocalStorageChanges as LocalStorageChanges,
)
from .local_changes import (
    _change_owners as _change_owners,
)
from .local_changes import (
    _change_owners_lock as _change_owners_lock,
)
from .local_changes import (
    _prompt_dependencies as _prompt_dependencies,
)
from .local_changes import (
    _visit_capture as _visit_capture,
)
from .local_changes import (
    fence_local_storage_mutation as fence_local_storage_mutation,
)
from .local_changes import (
    local_storage_changes as local_storage_changes,
)
from .local_changes import (
    publishes_storage_changes as publishes_storage_changes,
)
from .operation import acquisition_site


class StorageVisitCounter:
    """Opt-in, content-free acquisition counts; no SQL, arguments or local paths.

    A visit starts only after successful checkout. Failed admission is separate;
    contextmanager entry/exit therefore cannot double-count a native lease.
    Attach explicitly to a selected owner when observing its worker threads.
    """

    def __init__(self):
        self._lock = Lock()
        self._counts = Counter()
        self._elapsed = Counter()

    @staticmethod
    def _location():
        frame = sys._getframe(2)
        entry, stage = "unclassified", "unclassified"
        try:
            while frame is not None:
                module = frame.f_globals.get("__name__", "")
                if module.startswith("branespace.") and not module.startswith(
                    "branespace.data_layer."
                ):
                    name = module + ":" + frame.f_code.co_name
                    if entry == "unclassified":
                        entry = name
                    if stage == "unclassified":
                        for marker, label in (
                            (".routing.", "routing"),
                            (".models.context.", "context_build"),
                            (".memory.", "memory_preparation"),
                            (".tools.preparation.", "tool_preparation"),
                            (".runs.function_tools.preparation.", "run_creation"),
                            (".sessions.lifecycle.submission", "acceptance"),
                            (".sessions.inputs.", "pending_input"),
                            (".server.features.", "server"),
                        ):
                            if marker in module:
                                stage = label
                                break
                frame = frame.f_back
            return entry, stage
        finally:
            del frame

    def _record(self, location, role, outcome, seconds):
        with self._lock:
            key = (*location, role, outcome)
            self._counts[key] += 1
            self._elapsed[key] += seconds

    def snapshot(self):
        with self._lock:
            rows = [
                dict(
                    entry_point=key[0],
                    stage=key[1],
                    role=key[2],
                    outcome=key[3],
                    count=count,
                    acquisition_ms=round(self._elapsed[key] * 1000, 3),
                )
                for key, count in sorted(self._counts.items())
            ]
        return dict(
            visits=sum(row["count"] for row in rows if row["outcome"] == "acquired"),
            failed_acquisitions=sum(row["count"] for row in rows if row["outcome"] == "failed"),
            rows=rows,
        )

    @contextmanager
    def capture(self):
        """Capture this execution context, including ordinary async handoffs."""
        token = _visit_capture.set(self)
        try:
            yield self
        finally:
            _visit_capture.reset(token)


class ConnectionOpenCleanupError(CoreStorageUnavailable):
    """Adapter reports unconfirmed native cleanup before the opener yielded.

    The resource stays accounted for even though no usable handle reached the
    owner. A driver connect failure with no returned handle remains the driver's
    cleanup contract; it is not evidence that a physical resource was opened.
    """


class _WriterConnectionWaitExpired(TimeoutError):
    """A blocking root ticket expired before checkout of a writer-capable connection."""

    def __init__(self, pool):
        super().__init__()
        self.pool = ref(pool)


def writer_connection_wait_expired(error, pool):
    evidence = error.__cause__
    return (
        type(error) is TransactionAdmissionBusy
        and type(evidence) is _WriterConnectionWaitExpired
        and pool is not None
        and evidence.pool() is pool
    )


@dataclass(frozen=True, slots=True)
class ConnectionOwnerState:
    owned: int
    active: int
    idle: int
    roots: int
    root_waiters: int
    confirmation_waiters: int
    failed_closures: int
    cleanup_failures: int
    closing: bool
    closed: bool


@dataclass(eq=False, repr=False, slots=True)
class _Reservation:
    role: str
    thread: int
    root: object = None
    nested: object = None
    active: bool = True
    operation: str = "unavailable"
    admitted_at: float = 0.0
    ticket: RootTicket | None = None
    reader_relief: bool = False


@dataclass(eq=False, repr=False, slots=True)
class _Transport:
    profile: object
    binding: object
    manager: object = None
    connection: object = None
    state: str = "opening"
    observation_exposed: bool = False
    structure_generation: int = 0


class ConnectionLease:
    """Adapter-private native borrow; cleanup attestation grants no authority."""

    __slots__ = (
        "_owner",
        "_reservation",
        "_transport",
        "_active",
        "_reusable",
        "_discard",
        "_cleanup_reported",
    )

    def __init__(self, owner, reservation, transport):
        self._owner, self._reservation, self._transport = owner, reservation, transport
        self._active, self._reusable, self._discard = True, False, False
        self._cleanup_reported = False

    def _require_active(self):
        if not self._active or self._reservation.thread != get_ident():
            raise TransactionScopeError(
                "Physical resource lease is inactive or belongs to another thread."
            )

    @property
    def connection(self):
        self._require_active()
        return self._transport.connection

    @property
    def discarded(self):
        """Content-free sticky disposition, inspectable during return cleanup."""
        return self._discard

    def mark_reusable(self):
        """Attest known-clean native state after all adapter-owned cleanup."""
        self._require_active()
        if self._discard:
            raise TransactionScopeError("A discarded physical resource cannot become reusable.")
        self._reusable = True

    def discard(self):
        """Irrevocably prevent reuse, including a caught uncertain outcome."""
        self._require_active()
        self._discard = True

    def cleanup_failed(self):
        """Latch a reset failure without replacing an acknowledged body result."""
        self.discard()
        if not self._cleanup_reported:
            self._cleanup_reported = True
            self._owner._latch_cleanup_failure()


class ConnectionOwner:
    """One lazy, bounded owner for all ordinary facets of selected storage."""

    def __init__(
        self,
        *,
        binding,
        opener,
        wait_timeout=2.0,
        root_capacity=2,
        writer_root_limit=None,
        root_service_timeout=None,
        storage_identity=None,
        on_admission_timeout=None,
    ):
        if not callable(binding) or not callable(opener):
            raise TypeError("Physical resource binding and opener must be callable.")
        if type(root_capacity) is not int or not 1 <= root_capacity <= 4:
            raise ValueError("Physical root capacity must be between one and four.")
        if writer_root_limit is not None and (
            type(writer_root_limit) is not int
            or not 1 <= writer_root_limit <= min(root_capacity, 3)
        ):
            raise ValueError("Writer capacity must leave room for an independent reader.")
        if type(wait_timeout) not in (int, float) or not 0 < wait_timeout <= 2.0:
            raise ValueError(
                "Physical resource wait timeout must be positive and at most two seconds."
            )
        if root_service_timeout is not None and (
            type(root_service_timeout) not in (int, float)
            or not 0 < root_service_timeout <= TIMEOUT_MAX / 18
        ):
            raise ValueError("A native root service timeout must be finite and positive.")
        self._binding, self._opener = binding, opener
        self._wait_timeout = float(wait_timeout)
        self._root_service_timeout = root_service_timeout
        self._root_capacity = root_capacity
        self._writer_root_limit = writer_root_limit
        max_roots = root_capacity + (writer_root_limit == root_capacity)
        self._physical_capacity = 2 * max_roots + 1
        self._on_admission_timeout = on_admission_timeout
        self._condition = Condition()
        self._context = ContextVar("selected_storage_physical_lease", default=None)
        self._roots = set()
        self._confirmation = None
        self._root_waiters, self._confirmation_waiters = deque(), deque()
        self._transports = []
        self._closing, self._closed = False, False
        self._cleanup_failures = 0
        self.fact_retention = SelectedFactRetention()
        self.visit_counter = None
        self.changes = local_storage_changes(storage_identity)

    def state(self):
        """Content-free lifecycle evidence; never expose profiles or bindings."""
        with self._condition:
            return ConnectionOwnerState(
                owned=len(self._transports),
                active=len(self._roots)
                + sum(root.nested is not None for root in self._roots)
                + (self._confirmation is not None),
                idle=sum(item.state == "idle" for item in self._transports),
                roots=len(self._roots),
                root_waiters=len(self._root_waiters),
                confirmation_waiters=len(self._confirmation_waiters),
                failed_closures=sum(item.state == "failed" for item in self._transports),
                cleanup_failures=self._cleanup_failures,
                closing=self._closing,
                closed=self._closed,
            )

    def _require_open(self):
        if self._closing or self._closed or self._cleanup_failures:
            raise CoreStorageUnavailable("Selected storage physical resources are unavailable.")

    def _latch_cleanup_failure(self):
        self.fact_retention.close()
        with self._condition:
            self._cleanup_failures += 1
            self._closing = True
            self._condition.notify_all()

    def _reserve(self, *, readonly, confirmation, nonblocking):
        parent = self._context.get()
        if parent is not None:
            if not parent.active or parent.thread != get_ident():
                raise TransactionScopeError(
                    "Physical resource chain is inactive or belongs to another thread."
                )
            if parent.role in {"confirmation", "standalone_confirmation"}:
                raise TransactionScopeError(
                    "Confirmation cannot acquire another physical resource."
                )
            if not confirmation and (not readonly or parent.role != "root"):
                raise TransactionScopeError(
                    "Only one additional readonly resource is admitted per root."
                )
        if confirmation and not readonly:
            raise TransactionScopeError("Confirmation requires an independent readonly resource.")
        # Standalone preparation/currentness reads must queue with other roots.
        # Reserving the dependent lane for them can strand both live roots when
        # they reach the fresh confirmation needed to release their own leases.
        dependent_confirmation = confirmation and parent is not None
        role = (
            "confirmation"
            if dependent_confirmation
            else "standalone_confirmation"
            if confirmation
            else "root"
        )
        report = self._on_admission_timeout
        operation = acquisition_site() if report is not None else "unavailable"
        with self._condition:
            self._require_open()
            if parent is not None and not confirmation:
                if parent.nested is not None:
                    raise TransactionScopeError(
                        "The root already owns its additional readonly resource."
                    )
                result = self._new_reservation("nested", operation, root=parent)
                parent.nested = result
                return result
            queue = self._confirmation_waiters if dependent_confirmation else self._root_waiters
            maximum_outstanding = 2 if dependent_confirmation else 18
            ticket = RootTicket(readonly, not readonly and closed_writer_checkout.get())
            policy = self._root_policy(dependent_confirmation)
            wait = self._wait_timeout
            if self._root_service_timeout is not None and not dependent_confirmation:
                # Give this ticket time for the roots already ahead of it. Its
                # deadline never slides when later requests arrive.
                batches = 1 + len(queue) // self._root_capacity
                wait = self._root_service_timeout * batches
            if policy is not None:
                maximum_outstanding = policy.outstanding_limit(ticket, queue, len(self._roots))
            active = (
                int(self._confirmation is not None) if dependent_confirmation else len(self._roots)
            )
            if active + len(queue) >= maximum_outstanding:
                raise TransactionAdmissionBusy("Physical resource admission queue is full.")
            if policy is not None:
                wait = max(wait, policy.writer_wait(ticket, queue, self._root_service_timeout))
            started = monotonic()
            deadline = started + wait
            queued = False
            try:
                while True:
                    self._require_open()
                    if queued and monotonic() >= deadline:
                        break
                    if policy is None:
                        available = (
                            self._confirmation is None
                            if dependent_confirmation
                            else len(self._roots) < self._root_capacity
                        )
                        admitted = available and (not queue or queue[0] is ticket)
                    else:
                        admitted = policy.first_eligible(ticket, queue)
                    if admitted:
                        if queued:
                            queue.remove(ticket)
                            queued = False
                        result = self._new_reservation(role, operation)
                        if dependent_confirmation:
                            self._confirmation = result
                        else:
                            result.ticket = ticket
                            result.reader_relief = (
                                policy is not None and policy.regular >= self._root_capacity
                            )
                            self._roots.add(result)
                        self._condition.notify_all()
                        return result
                    if nonblocking:
                        raise TransactionAdmissionBusy("Physical resource admission is busy.")
                    if not queued:
                        queue.append(ticket)
                        queued = True
                        self._condition.notify_all()
                    remaining = deadline - monotonic()
                    if remaining <= 0:
                        break
                    self._condition.wait(remaining)
                    policy = self._root_policy(dependent_confirmation)
            finally:
                if queued:
                    queue.remove(ticket)
                    self._condition.notify_all()
            evidence = None
            if report is not None:
                with suppress(BaseException):
                    now = monotonic()
                    evidence = (int((now - started) * 1000), self._holder_snapshot(now))
        if evidence is not None:
            # A slow or broken log handler must not block other borrowers or
            # replace the admission failure used by prompt recovery.
            with suppress(BaseException):
                report(operation, role, *evidence)
        error = TransactionAdmissionBusy("Physical resource admission wait expired.")
        if role == "root" and not readonly:
            raise error from _WriterConnectionWaitExpired(self)
        raise error

    def _root_policy(self, dependent_confirmation):
        if dependent_confirmation or self._writer_root_limit is None:
            return None
        return RootAdmission(self._roots, self._root_capacity, self._writer_root_limit)

    def _new_reservation(self, role, operation, *, root=None):
        return _Reservation(
            role,
            get_ident(),
            root=root,
            operation=operation,
            admitted_at=monotonic() if self._on_admission_timeout is not None else 0.0,
        )

    def _holder_snapshot(self, now):
        # Slot residency includes native checkout and return cleanup. Pooled
        # idle transports occupy no reservation and are never reported.
        active = list(self._roots)
        active.extend(root.nested for root in self._roots if root.nested is not None)
        if self._confirmation is not None:
            active.append(self._confirmation)
        return tuple(
            (item.role, item.operation, int((now - item.admitted_at) * 1000))
            for item in sorted(
                active, key=lambda item: (item.admitted_at, item.role, item.operation)
            )
        )

    def _release(self, reservation):
        with self._condition:
            reservation.active = False
            if reservation.role == "confirmation":
                self._confirmation = None
            elif reservation.role == "nested":
                reservation.root.nested = None
            else:
                if reservation.nested is not None:
                    self._latch_cleanup_failure()
                self._roots.remove(reservation)
            self._condition.notify_all()

    def _close_transport(self, transport, *, replacement=None):
        """Call a transport exit once; failed exits remain counted and fenced."""
        try:
            transport.manager.__exit__(None, None, None)
        except BaseException:
            with self._condition:
                transport.state = "failed"
                self._latch_cleanup_failure()
            return False
        with self._condition:
            if replacement is None:
                self._transports.remove(transport)
            else:
                # Keep the physical slot reserved while replacing an idle handle.
                self._transports[self._transports.index(transport)] = replacement
            self._condition.notify_all()
        return True

    def _checkout(self, profile, binding):
        with self._condition:
            self._require_open()
            structure_generation = self.changes.structure_generation
            for transport in self._transports:
                if (
                    transport.state == "idle"
                    and transport.profile == profile
                    and transport.binding == binding
                    and transport.structure_generation == structure_generation
                ):
                    transport.state = "leased"
                    return transport
            idle = [item for item in self._transports if item.state == "idle"]
            stale = next(
                (
                    item
                    for item in idle
                    if item.binding != binding or item.structure_generation != structure_generation
                ),
                None,
            )
            retiring = stale or (
                idle[0] if len(self._transports) == self._physical_capacity and idle else None
            )
            transport = _Transport(profile, binding, structure_generation=structure_generation)
            if retiring is not None:
                retiring.state = "closing"
            elif len(self._transports) >= self._physical_capacity:
                raise CoreStorageUnavailable("Physical resource reservations are inconsistent.")
            else:
                self._transports.append(transport)
        if retiring is not None and not self._close_transport(retiring, replacement=transport):
            raise CoreStorageUnavailable(
                "Selected storage physical resource retirement failed."
            ) from None
        try:
            with self._condition:
                self._require_open()
            transport.manager = self._opener(profile, binding)
            transport.connection = transport.manager.__enter__()
        except ConnectionOpenCleanupError:
            with self._condition:
                transport.state = "failed"
                self._latch_cleanup_failure()
            raise
        except BaseException:
            with self._condition:
                self._transports.remove(transport)
                self._condition.notify_all()
            raise
        with self._condition:
            transport.state = "leased"
            closing = self._closing or structure_generation != self.changes.structure_generation
            if closing:
                transport.state = "closing"
        if closing:
            self._close_transport(transport)
            raise CoreStorageUnavailable(
                "Selected storage closed or changed structure while a physical resource opened."
            )
        return transport

    def _return(self, lease, *, body_failed):
        with self._condition:
            lease._active = False
            if lease._reservation.thread != get_ident():
                # Never run a thread-affine native closer from a foreign thread.
                lease._transport.state = "failed"
                self._latch_cleanup_failure()
                return
            reusable = (
                lease._reusable
                and not lease._discard
                and not body_failed
                and not self._closing
                and lease._transport.structure_generation == self.changes.structure_generation
            )
            transport = lease._transport
            if reusable:
                transport.state = "idle"
            else:
                transport.state = "closing"
        if not reusable:
            self._close_transport(transport)

    @contextmanager
    def lease(self, profile, *, readonly, confirmation=False, nonblocking=False):
        """Exclusively borrow a native object under one bounded reservation."""
        if any(type(value) is not bool for value in (readonly, confirmation, nonblocking)):
            raise TypeError("Physical resource admission modes must be booleans.")
        counter = self.visit_counter or _visit_capture.get()
        location = counter._location() if counter is not None else None
        started = monotonic() if counter is not None else None
        try:
            reservation = self._reserve(
                readonly=readonly, confirmation=confirmation, nonblocking=nonblocking
            )
        except BaseException:
            if counter is not None:
                counter._record(
                    location,
                    "confirmation" if confirmation else "root",
                    "failed",
                    monotonic() - started,
                )
            raise
        token = self._context.set(reservation)
        lease = None
        failed = False
        try:
            # Binding freshness is checked after bounded admission, never before waiting.
            transport = self._checkout(profile, self._binding())
            lease = ConnectionLease(self, reservation, transport)
            if counter is not None:
                counter._record(location, reservation.role, "acquired", monotonic() - started)
            yield lease
        except BaseException:
            if counter is not None and lease is None:
                counter._record(location, reservation.role, "failed", monotonic() - started)
            failed = True
            raise
        finally:
            if lease is not None:
                self._return(lease, body_failed=failed)
            self._release(reservation)
            try:
                self._context.reset(token)
            except ValueError:
                # Wrong-context exit is an owner cleanup failure, not proof that
                # the transaction body rolled back or may safely be replayed.
                self._latch_cleanup_failure()

    def close(self):
        """Fence admission, close idle transports, and acknowledge complete closure only."""
        self.fact_retention.close()
        with self._condition:
            if self._closed:
                return
            self._closing = True
            self._condition.notify_all()
            retiring = [item for item in self._transports if item.state == "idle"]
            for transport in retiring:
                transport.state = "closing"
        for transport in retiring:
            self._close_transport(transport)
        with self._condition:
            if self._roots or self._confirmation is not None:
                raise CoreStorageUnavailable(
                    "Selected storage still owns active physical resource leases."
                )
            if self._transports or self._cleanup_failures:
                raise CoreStorageUnavailable(
                    "Selected storage physical resource closure is incomplete."
                )
            self._closed = True
