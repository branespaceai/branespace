"""Bounded physical transport ownership shared by selected storage adapters.

This owner has no transaction, authority, repository, or application cache. Each
lease receives a fresh adapter UOW. The opener is a transport-only context
manager: it yields the unchanged native object and closes it on normal exit;
failed entry must clean up its own partially opened resource or raise
ConnectionOpenCleanupError when a known open cannot be closed. Its context is
never asked to interpret a caller transaction exception.

The default profile reserves two root chains; an adapter may admit up to four.
Each root reserves one additional readonly
lease per root, and one independent confirmation for a live chain. A standalone
confirmation reader uses root capacity and cannot borrow recursively. Only a
dependent confirmation uses reserved capacity. Idle transports count against
the profile's limit of twice its root capacity plus one (at most nine resources).
At most eighteen ordinary roots and two confirmations may be outstanding, counting
both active and queued requests. Vacant slots do not let newer callers pass an
older FIFO ticket, and queued requests cannot enter after their wait deadline.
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
from functools import wraps
from threading import TIMEOUT_MAX, Condition, Lock, get_ident
from time import monotonic
from weakref import WeakValueDictionary

from branespace.data_layer.transactions.fact_retention import SelectedFactRetention
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable
from branespace.kernel.ports.substrate.transactions import (
    TransactionAdmissionBusy,
    TransactionScopeError,
)

_visit_capture = ContextVar("selected_storage_visit_capture", default=None)
_change_owners = WeakValueDictionary()
_change_owners_lock = Lock()
PROMPT_DEPENDENCIES = frozenset({"history", "catalog", "authorization"})


class LocalStorageChanges:
    """Selected-owner invalidation versions and advisory worker wake hints.

    Pending writers fence publication until settlement. Their serial also rejects
    a reader that started after invalidation but before the database commit.
    Unknown/undeclared mutations invalidate all; precise declarations only narrow
    invalidation. Callback failure cannot change an acknowledged commit.
    """

    def __init__(self):
        self._lock = Lock()
        self._all = self._serial = self._sequence = 0
        self._versions, self._writers, self._listeners = {}, set(), set()
        self._agent_work_listeners = set()
        self._agent_work_offer = self._agent_work_writer = None
        self._reconciliation_listeners = set()
        self._reconciled_clock = None
        self._structure_generation = 0
        self._prompt_clock = None
        self._prompt_epochs = dict.fromkeys(PROMPT_DEPENDENCIES, 0)
        self._prompt_seen = dict.fromkeys(PROMPT_DEPENDENCIES)
        self._prompt_listeners = set()
        self._prompt_history_readers = set()

    def capture(self, dependencies=()):
        keys = None if dependencies is None else frozenset(dependencies)
        with self._lock:
            if self._writers:
                return None
            return (
                self,
                self._all,
                self._serial,
                tuple(self._versions.items())
                if keys is None
                else tuple((key, self._versions.get(key, 0)) for key in keys),
            )

    def narrow(self, stamp, dependencies):
        """Select dependencies from versions captured before the read opened."""
        if stamp is None or stamp[0] is not self:
            return None
        versions = dict(stamp[3])
        return (*stamp[:3], tuple((key, versions.get(key, 0)) for key in frozenset(dependencies)))

    def current(self, stamp, *, publishing=False):
        with self._lock:
            return (
                stamp is not None
                and stamp[0] is self
                and not self._writers
                and stamp[1] == self._all
                and (not publishing or stamp[2] == self._serial)
                and all(self._versions.get(key, 0) == version for key, version in stamp[3])
            )

    def begin(self):
        with self._lock:
            token = object()
            self._agent_work_writer = token if not self._writers else None
            self._writers.add(token)
            self._serial += 1
            return token

    def settle(
        self,
        token,
        *,
        outcome,
        dependencies=None,
        changed=True,
        prompt_interval=None,
        agent_work=True,
        work_offer=None,
    ):
        with self._lock:
            if token not in self._writers:
                raise RuntimeError("Storage mutation signal lost its owner.")
            self._writers.remove(token)
            self._serial += 1
            if changed or outcome != "committed":
                # A concurrent, rolled-back or unknown writer never supplies a
                # negative scheduling hint. The next wake acquires it afresh.
                self._agent_work_offer = (
                    work_offer
                    if outcome == "committed"
                    and self._agent_work_writer is token
                    and not self._writers
                    else None
                )
            if outcome == "unstarted":
                # A native admission refusal released its reservation before
                # the body could run. Readers spanning the reservation still
                # cannot publish, but no observed fact or waiter has changed.
                return
            before, after, preserved = prompt_interval or (None, None, frozenset())
            preserved = _prompt_dependencies(preserved)
            prompt_changed = (
                frozenset()
                if outcome == "committed" and not changed
                else PROMPT_DEPENDENCIES - preserved
                if outcome == "committed" and before is not None and before == self._prompt_clock
                else PROMPT_DEPENDENCIES
            )
            for dependency in prompt_changed:
                self._prompt_epochs[dependency] += 1
            if changed or outcome != "committed":
                self._prompt_clock = after if outcome == "committed" else None
                self._prompt_seen = dict.fromkeys(PROMPT_DEPENDENCIES, self._prompt_clock)
            changed = changed and outcome != "rolled_back"
            if changed:
                if dependencies is None or outcome != "committed":
                    self._all += 1
                    self._versions.clear()
                else:
                    for key in dependencies:
                        self._versions[key] = self._versions.get(key, 0) + 1
                    if len(self._versions) > 4096:
                        self._all += 1
                        self._versions.clear()
                self._sequence += 1
            callbacks = tuple(self._listeners) if changed else ()
            if changed and (agent_work or outcome != "committed"):
                callbacks += tuple(self._agent_work_listeners)
            prompt_callbacks = tuple(self._prompt_listeners) if prompt_changed else ()
        self._notify(callbacks)
        self._notify(
            lambda callback=callback: callback(prompt_changed) for callback in prompt_callbacks
        )

    def prompt_history_version(self, clock, *, writer=None, interval=None):
        return self.prompt_dependency_version(clock, "history", writer=writer, interval=interval)

    def preserved_prompt_versions(self, writer, before, dependencies):
        """Read named epochs while the original sole writer still owns its entry clock."""
        with self._lock:
            if (
                writer is None
                or self._writers != {writer}
                or before is None
                or before != self._prompt_clock
            ):
                return None
            return {key: self._prompt_epochs[key] for key in dependencies}

    def prompt_dependency_version(self, clock, dependency, *, writer=None, interval=None):
        """Finite invalidation versions; no history, content or authority is retained."""
        if dependency not in PROMPT_DEPENDENCIES:
            raise ValueError("Prompt read dependency is unavailable.")
        with self._lock:
            if self._writers - ({writer} if writer is not None else set()):
                return None
            if writer is not None:
                before, preserved = interval or (None, frozenset())
                preserved = _prompt_dependencies(preserved)
                if before is not None and before == self._prompt_clock:
                    if dependency not in preserved and clock != self._prompt_seen[dependency]:
                        self._prompt_epochs[dependency] += 1
                        self._prompt_seen[dependency] = clock
                elif clock != self._prompt_clock:
                    self._invalidate_prompt_clock(clock)
            elif clock != self._prompt_clock:
                self._invalidate_prompt_clock(clock)
            return self._prompt_epochs[dependency]

    def _invalidate_prompt_clock(self, clock):
        self._prompt_clock = clock
        for dependency in PROMPT_DEPENDENCIES:
            self._prompt_epochs[dependency] += 1
            self._prompt_seen[dependency] = clock

    def subscribe_prompt_invalidation(self, callback):
        with self._lock:
            self._prompt_listeners.add(callback)

        def remove():
            with self._lock:
                self._prompt_listeners.discard(callback)

        return remove

    @property
    def prompt_reads_active(self):
        with self._lock:
            return bool(self._prompt_history_readers)

    def track_prompt_history(self):
        return self.track_prompt_dependency("history")

    def track_prompt_dependency(self, dependency):
        """Account for local writers only while an explicit owner retains facts."""
        if dependency not in PROMPT_DEPENDENCIES:
            raise ValueError("Prompt read dependency is unavailable.")
        token = object()
        with self._lock:
            self._prompt_history_readers.add(token)

        def remove():
            with self._lock:
                self._prompt_history_readers.discard(token)

        return remove

    @staticmethod
    def _notify(callbacks):
        for callback in callbacks:
            # Shared reconciliation repairs a missed wake; callback errors must
            # not relabel an acknowledged storage commit.
            with suppress(Exception):
                callback()

    def subscribe(self, callback):
        with self._lock:
            self._listeners.add(callback)

        def remove():
            with self._lock:
                self._listeners.discard(callback)

        return remove

    def subscribe_agent_work(self, callback):
        """A scheduling hint for affected or unclassified commits, with periodic reconciliation."""
        with self._lock:
            self._agent_work_listeners.add(callback)

        def remove():
            with self._lock:
                self._agent_work_listeners.discard(callback)

        return remove

    @property
    def observing_agent_work(self):
        with self._lock:
            return bool(self._agent_work_listeners)

    def take_committed_agent_work(self, provider):
        selection = getattr(provider, "_no_work_proof", None)
        with self._lock:
            offer, self._agent_work_offer = self._agent_work_offer, None
            if self._writers or offer is None:
                return None
            source, value, cleanup = offer
            # Two live copies may have the same store identity and revision.
            # A scheduling hint is private to the actual selected provider.
            if (
                source is selection
                and source is not None
                and cleanup is not None
                and cleanup.confirmed is True
            ):
                return value
            return None

    def subscribe_reconciliation(self, callback):
        with self._lock:
            self._reconciliation_listeners.add(callback)

        def remove():
            with self._lock:
                self._reconciliation_listeners.discard(callback)

        return remove

    @property
    def sequence(self):
        with self._lock:
            return self._sequence

    @property
    def structure_generation(self):
        """Process-local physical-profile retirement, never database change proof."""
        with self._lock:
            return self._structure_generation

    def invalidate_structure(self):
        """Own maintenance retires audited transports before and after its work."""
        with self._lock:
            self._structure_generation += 1
            self._agent_work_offer = self._agent_work_writer = None

    @property
    def prompt_generation(self):
        """Local invalidation only, including begin/rollback; not database proof."""
        with self._lock:
            return self._serial

    def reconcile(self, clock):
        with self._lock:
            changed = clock is None or clock != self._reconciled_clock
            if changed:
                self._agent_work_offer = self._agent_work_writer = None
                self._reconciled_clock = clock
                self._all += 1
                self._serial += 1
                self._sequence += 1
            callbacks = tuple(self._reconciliation_listeners)
        self._notify(lambda callback=callback: callback(changed) for callback in callbacks)
        return changed


def local_storage_changes(identity):
    """Share only invalidations among live selections of one canonical store.

    No facts, permissions, connections or credentials enter this registry. A
    clone of the same store may cause an extra invalidation, never a stale hit.
    Weak ownership ends with the last selected service; unidentified fixtures
    receive their own channel. Other processes retain bounded reconciliation.
    """
    from branespace.kernel.domain.substrate.storage import CoreStoreIdentity

    if type(identity) is not CoreStoreIdentity:
        return LocalStorageChanges()
    identity.__post_init__()
    with _change_owners_lock:
        changes = _change_owners.get(identity)
        if changes is None:
            changes = LocalStorageChanges()
            _change_owners[identity] = changes
        return changes


def _prompt_dependencies(value):
    # Preserve the original internal history-only command marker during migration.
    domains = (
        frozenset({"history"})
        if value is True
        else frozenset()
        if value is False
        else frozenset(value)
    )
    if not domains <= PROMPT_DEPENDENCIES:
        raise ValueError("Prompt command dependency is unavailable.")
    return domains


@contextmanager
def fence_local_storage_mutation(identity, *, scoped_vector_layout=False):
    """Fence raw writers through their complete native custody.

    Online vector provisioning controls its own objects and grants under layout
    locks. It can invalidate retained data without changing the audited Core
    schema. General maintenance also retires physical connections at both ends.
    """
    changes = local_storage_changes(identity)
    if not scoped_vector_layout:
        changes.invalidate_structure()
    token = changes.begin()
    try:
        yield
    finally:
        if not scoped_vector_layout:
            changes.invalidate_structure()
        changes.settle(token, outcome="unknown")


def publishes_storage_changes(transaction):
    """Fence the selected physical owner's reuse through native settlement."""

    @wraps(transaction)
    @contextmanager
    def observed(manager, *args, **kwargs):
        lease = getattr(manager._connection, "_lease", None)
        changes = (
            getattr(manager, "_local_changes", None) if lease is None else lease._owner.changes
        )
        if changes is None:
            with transaction(manager, *args, **kwargs) as scope:
                yield scope
            return
        token, scope = changes.begin(), None
        manager._observe_work_signal = changes.observing_agent_work
        manager._observed_work_exit = None
        manager._context_work_receipt = None
        manager._agent_work_exit = None
        manager._unstarted_refusal = None
        manager._prompt_writer_token = token
        manager._prompt_write_interval = None
        interval = None
        entry_outcome = "unknown"
        try:
            with transaction(manager, *args, **kwargs) as scope:
                session = getattr(manager, "_prompt_session", None)
                dialect = getattr(manager, "_prompt_dialect", None)
                if (
                    changes.prompt_reads_active
                    and session is not None
                    and dialect in {"sqlite", "oracle"}
                ):
                    from .observations import _PromptWriteInterval

                    entry_clock = (
                        getattr(manager, "_pending_entry_clock", None)
                        if dialect == "sqlite"
                        else None
                    )
                    manager._prompt_write_interval = (
                        _PromptWriteInterval(session, dialect)
                        if entry_clock is None
                        else _PromptWriteInterval(session, dialect, entry_clock=entry_clock)
                    )
                yield scope
                tracked = manager._prompt_write_interval
                if tracked is not None:
                    from .canonical_commands import settle_prompt_write_interval

                    interval = settle_prompt_write_interval(tracked)
        except BaseException as error:
            if (
                scope is None
                and kwargs.get("defer_unstarted") is True
                and error is manager._unstarted_refusal
            ):
                entry_outcome = "unstarted"
                session = getattr(manager, "_prompt_session", None)
                proof = getattr(session, "_idle_proof", None)
                if proof is not None:
                    proof.unstarted(error)
            raise
        finally:
            outcome = (
                entry_outcome
                if scope is None
                else getattr(scope, "outcome", getattr(scope, "_outcome", "unknown"))
            )
            changed = True
            if outcome == "committed" and scope is not None:
                # Cleanup can already have retired a native handle. Failure to
                # prove a no-op invalidates all, without relabelling its commit.
                with suppress(Exception):
                    initial = getattr(scope, "_initial_changes", None)
                    if type(initial) is int:
                        changed = manager._connection.total_changes != initial
                    elif getattr(scope, "_storage_changed", None) is False:
                        changed = False
            work = True
            receipt = manager._context_work_receipt
            if receipt is not None and receipt[0] is scope and outcome == "committed":
                dialect, witness = receipt[1:]
                if dialect == "sqlite":
                    with suppress(Exception):
                        work = manager._connection.total_changes != witness[0]
                elif dialect == "oracle":
                    work = manager._agent_work_exit != witness
            offer = None
            observed = manager._observed_work_exit
            if observed is not None and observed[0] is scope and outcome == "committed":
                _, dialect, witness, unchanged, candidate = observed
                with suppress(Exception):
                    exact = (
                        manager._connection.total_changes == witness[0]
                        if dialect == "sqlite"
                        else manager._agent_work_exit == witness
                    )
                    if exact:
                        work, offer = not unchanged, candidate
            changes.settle(
                token,
                outcome=outcome,
                changed=changed,
                prompt_interval=interval,
                agent_work=work,
                work_offer=offer,
            )
            manager._context_work_receipt = manager._agent_work_exit = None
            manager._observe_work_signal = False
            manager._observed_work_exit = None
            manager._prompt_write_interval = manager._prompt_writer_token = None

    return observed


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
        root_service_timeout=None,
        storage_identity=None,
    ):
        if not callable(binding) or not callable(opener):
            raise TypeError("Physical resource binding and opener must be callable.")
        if type(root_capacity) is not int or not 1 <= root_capacity <= 4:
            raise ValueError("Physical root capacity must be between one and four.")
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
        self._physical_capacity = 2 * root_capacity + 1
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
        with self._condition:
            self._require_open()
            if parent is not None and not confirmation:
                if parent.nested is not None:
                    raise TransactionScopeError(
                        "The root already owns its additional readonly resource."
                    )
                result = _Reservation("nested", get_ident(), root=parent)
                parent.nested = result
                return result
            queue = self._confirmation_waiters if dependent_confirmation else self._root_waiters
            maximum_outstanding = 2 if dependent_confirmation else 18
            ticket = object()
            wait = self._wait_timeout
            if self._root_service_timeout is not None and not dependent_confirmation:
                # Give this ticket time for the roots already ahead of it. Its
                # deadline never slides when later requests arrive.
                batches = 1 + len(queue) // self._root_capacity
                wait = self._root_service_timeout * batches
            deadline = monotonic() + wait
            queued = False
            try:
                while True:
                    self._require_open()
                    if queued and monotonic() >= deadline:
                        raise TransactionAdmissionBusy("Physical resource admission wait expired.")
                    available = (
                        self._confirmation is None
                        if dependent_confirmation
                        else len(self._roots) < self._root_capacity
                    )
                    if available and (not queue or queue[0] is ticket):
                        if queued:
                            queue.popleft()
                            queued = False
                        role = (
                            "confirmation"
                            if dependent_confirmation
                            else "standalone_confirmation"
                            if confirmation
                            else "root"
                        )
                        result = _Reservation(role, get_ident())
                        if dependent_confirmation:
                            self._confirmation = result
                        else:
                            self._roots.add(result)
                        self._condition.notify_all()
                        return result
                    if nonblocking:
                        raise TransactionAdmissionBusy("Physical resource admission is busy.")
                    if not queued:
                        active = (
                            int(self._confirmation is not None)
                            if dependent_confirmation
                            else len(self._roots)
                        )
                        if active + len(queue) >= maximum_outstanding:
                            raise TransactionAdmissionBusy(
                                "Physical resource admission queue is full."
                            )
                        queue.append(ticket)
                        queued = True
                        self._condition.notify_all()
                    remaining = deadline - monotonic()
                    if remaining <= 0:
                        raise TransactionAdmissionBusy("Physical resource admission wait expired.")
                    self._condition.wait(remaining)
            finally:
                if queued:
                    queue.remove(ticket)
                    self._condition.notify_all()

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
