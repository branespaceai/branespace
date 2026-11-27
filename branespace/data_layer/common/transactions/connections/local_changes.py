"""Track dependency changes for one physical storage owner and its prompt observations."""

from contextlib import contextmanager, suppress
from contextvars import ContextVar
from functools import wraps
from threading import Lock
from weakref import WeakValueDictionary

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
                    from branespace.data_layer.common.transactions.observations import (
                        _PromptWriteInterval,
                    )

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
                    from branespace.data_layer.common.transactions.canonical_commands import (
                        settle_prompt_write_interval,
                    )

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
