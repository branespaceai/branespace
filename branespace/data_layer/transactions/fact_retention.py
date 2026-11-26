"""Selected-owner retention of validated immutable fact types.

Fresh protected dependency heads remain mandatory on every new observation.
Mutable facts publish only from successfully closed physically read-only scopes.
Append-only events may also come from a writer's already committed prefix.
Neither authority decisions nor database/transaction objects enter this owner.
"""

from collections import OrderedDict
from contextlib import contextmanager
from dataclasses import dataclass, fields, is_dataclass
from enum import Enum
from functools import wraps
from hashlib import sha256
from sys import getsizeof
from threading import Lock, get_ident
from types import MappingProxyType

from branespace.data_layer.transactions.schema_current import SchemaManifest
from branespace.kernel.domain.extensions.plugin_settings import (
    PluginSettingsSnapshot,
    validate_plugin_settings_plugin_id,
)
from branespace.kernel.domain.governance.identity import LocalIdentity
from branespace.kernel.domain.governance.scoped_permissions import (
    ScopedPermissionGrant,
    ScopedPermissionGrantRecord,
)
from branespace.kernel.domain.substrate.events import Event, EventValidationError, require_non_empty
from branespace.kernel.domain.substrate.json_values import (
    FrozenJsonArray,
)
from branespace.kernel.domain.substrate.json_values import (
    ValueDetachmentError as UnretainedObservation,
)
from branespace.kernel.domain.substrate.json_values import (
    detached_value as detached,
)
from branespace.kernel.domain.substrate.storage import (
    CoreHistoryAdmission,
    CoreStorageRevision,
    CoreStorageUnavailable,
)
from branespace.kernel.ports.models.currentness import (
    ContextCurrentnessFacts,
    ContextCurrentnessRequest,
)
from branespace.kernel.ports.relevance.planning_current import (
    ProjectionPlanningCurrentRequest,
    ProjectionPlanningFixedFacts,
)
from branespace.kernel.ports.substrate.transactions import (
    CorePromptReadObservation,
    TransactionScopeError,
)
from branespace.kernel.ports.tools.currentness import (
    FunctionToolCurrentnessFacts,
    FunctionToolCurrentnessRequest,
    FunctionToolMoveCurrentnessRequest,
)


def _observed_prompt_versions(history, revision, changes, local, versions):
    observed = {
        key: CorePromptReadObservation(
            history, revision, sha256(key.encode()).hexdigest(), changes, value
        )
        for key, value in versions.items()
    }
    return observed if changes.prompt_generation == local else {}


def _prompt_clock(clock, dialect):
    # Oracle's commit SCN changes at COMMIT. The protected, strictly increasing
    # logical revision accounts for every write while the clock row is locked.
    return clock[:2] if dialect == "oracle" else clock


_MAX_ENTRIES = 64
_MAX_BYTES = 16 * 1024 * 1024
_MAX_REVISION = 2**63 - 1
GRANT_KEYS = (
    "caller_plugin_id",
    "capability_name",
    "risk_class",
    "authority_scope_schema_id",
    "authority_scope_digest",
)


@dataclass(frozen=True, slots=True)
class EventFactKey:
    """Both public event selectors address the same immutable canonical record."""

    selector: str | int

    def __post_init__(self):
        if type(self.selector) is int:
            if not 0 < self.selector <= _MAX_REVISION:
                raise EventValidationError("event sequence is invalid.")
        elif type(self.selector) is str:
            require_non_empty("event_id", self.selector)
        else:
            raise EventValidationError("event selector is invalid.")


@dataclass(frozen=True, slots=True)
class FunctionToolFactKey:
    """Full semantic selectors; the fresh acquisition UUID is not a dependency."""

    request: FunctionToolCurrentnessRequest | FunctionToolMoveCurrentnessRequest

    def __post_init__(self):
        if type(self.request) not in (
            FunctionToolCurrentnessRequest,
            FunctionToolMoveCurrentnessRequest,
        ):
            raise ValueError("Selected Run fact key requires exact typed selectors.")
        self.request.__post_init__()

    def __hash__(self):
        # Equality still compares every field, including the detached expected
        # payloads. This stable coarse hash does not omit selector validation.
        return hash((self.request.history, self.request.run_id))


@dataclass(frozen=True, slots=True)
class FunctionToolFactValue:
    clock: object
    facts: FunctionToolCurrentnessFacts

    @property
    def head(self):
        if type(self.clock) is int:
            return (self.clock,)
        if (
            type(self.clock) is tuple
            and len(self.clock) in (2, 3)
            and type(self.clock[0]) is str
            and self.clock[0]
        ):
            return self.clock[1:]
        raise ValueError("Selected Run facts require an exact native committed clock.")


@dataclass(frozen=True, slots=True)
class PluginSettingsFactKey:
    plugin_id: str

    def __post_init__(self):
        validate_plugin_settings_plugin_id(self.plugin_id)


def _complete_clock_head(clock):
    if type(clock) is int:
        return (clock,)
    if type(clock) is tuple and len(clock) in (2, 3) and type(clock[0]) is str and clock[0]:
        return clock[1:]
    raise ValueError("Retained operation facts require an exact native committed clock.")


@dataclass(frozen=True, slots=True)
class ContextFactKey:
    request: ContextCurrentnessRequest

    def __post_init__(self):
        if type(self.request) is not ContextCurrentnessRequest:
            raise ValueError("Context fact key requires exact typed selectors.")
        self.request.__post_init__()

    def __hash__(self):
        return hash((self.request.history, self.request.conversation_id))


@dataclass(frozen=True, slots=True)
class ContextFactValue:
    clock: object
    facts: ContextCurrentnessFacts

    @property
    def head(self):
        return _complete_clock_head(self.clock)


@dataclass(frozen=True, slots=True)
class ProjectionPlanningFactKey:
    request: ProjectionPlanningCurrentRequest

    def __post_init__(self):
        if type(self.request) is not ProjectionPlanningCurrentRequest:
            raise ValueError("Projection planning fact key requires exact typed selectors.")
        self.request.__post_init__()

    def __hash__(self):
        return hash((self.request.history, self.request.record.job_id))


@dataclass(frozen=True, slots=True)
class ProjectionPlanningFactValue:
    clock: object
    facts: ProjectionPlanningFixedFacts

    @property
    def head(self):
        return _complete_clock_head(self.clock)


@dataclass(frozen=True, slots=True)
class FactNamespace:
    history: CoreHistoryAdmission
    revision: CoreStorageRevision
    schema: SchemaManifest

    def __post_init__(self):
        if (
            type(self.history) is not CoreHistoryAdmission
            or type(self.revision) is not CoreStorageRevision
            or type(self.schema) is not SchemaManifest
            or self.history.identity != self.revision.identity
        ):
            raise ValueError("Retained facts require exact selected storage coordinates.")


@dataclass(frozen=True, slots=True)
class RetainedFact:
    head: tuple[int, ...]
    value: object


def _validate(key, head, value):
    if type(key) is EventFactKey:
        valid = (
            type(value) is Event
            and head == (value.sequence,)
            and key.selector == (value.id if type(key.selector) is str else value.sequence)
        )
    elif key == "identity":
        valid = (value is None or type(value) is LocalIdentity) and len(head) == 1
    elif type(key) is PluginSettingsFactKey:
        valid = len(head) == 1 and (
            value is None
            or (type(value) is PluginSettingsSnapshot and value.plugin_id == key.plugin_id)
        )
    elif type(key) is FunctionToolFactKey:
        valid = (
            type(value) is FunctionToolFactValue
            and head == value.head
            and type(value.facts) is FunctionToolCurrentnessFacts
            and value.facts.request == key.request
            and value.facts.history == key.request.history
            and (
                value.facts.context is None
                if key.request.context is None
                else type(value.facts.context) is ContextCurrentnessFacts
                and value.facts.context.request == key.request.context
                and value.facts.context.authority.request == key.request.context.authority
            )
        )
    elif type(key) is ContextFactKey:
        valid = (
            type(value) is ContextFactValue
            and head == value.head
            and type(value.facts) is ContextCurrentnessFacts
            and value.facts.request == key.request
            and value.facts.history == key.request.history
            and value.facts.authority.request == key.request.authority
        )
    elif type(key) is ProjectionPlanningFactKey:
        valid = (
            type(value) is ProjectionPlanningFactValue
            and head == value.head
            and type(value.facts) is ProjectionPlanningFixedFacts
            and value.facts.request == key.request
            and value.facts.authority.request == key.request.authority
        )
    else:
        valid = (
            type(key) is ScopedPermissionGrant
            and len(head) == 2
            and type(value) is tuple
            and len(value) == 2
            and type(value[0]) is ScopedPermissionGrantRecord
            and type(value[1]) is int
            and 1 <= value[1] <= _MAX_REVISION
            and all(getattr(value[0], name) == getattr(key, name) for name in GRANT_KEYS)
        )
    if not valid or any(type(item) is not int or not 0 <= item <= _MAX_REVISION for item in head):
        raise ValueError("Retained facts have an invalid typed dependency or value.")


class SelectedFactRetention:
    def __init__(self):
        self._lock = Lock()
        self._entries = OrderedDict()
        self._bytes = 0
        self._pending_bytes = self._pending_count = 0
        self._closed = False
        self._components = None
        self._frontier_namespace = None
        self._frontiers = {}

    def frontier_selectors(self, namespace):
        """Only query coordinates. Every consuming visit reads its own canonical evidence."""
        with self._lock:
            if self._closed or self._frontier_namespace != namespace:
                return None, None
            return self._frontiers.get(True), self._frontiers.get(False)

    def recent_grant_selectors(self, namespace):
        """Select only bounded, previously validated coordinates for a preparation visit."""
        from itertools import islice

        with self._lock:
            return tuple(
                islice(
                    (
                        key
                        for owner, key in reversed(self._entries)
                        if owner == namespace and type(key) is ScopedPermissionGrant
                    ),
                    4,
                )
            )

    def components(self, dialect, factory):
        """Compile immutable installed adapter coordinates once per selected owner."""
        with self._lock:
            if self._closed:
                raise TransactionScopeError("Selected fact owner is closed.")
            if self._components is None:
                self._components = dialect, factory()
            if self._components[0] != dialect:
                raise TransactionScopeError("Selected fact owner has another native adapter.")
            return self._components[1]

    def scope(self, namespace, *, readonly):
        if type(namespace) is not FactNamespace or type(readonly) is not bool:
            raise ValueError("Retained fact scope is invalid.")
        with self._lock:
            if self._closed:
                raise TransactionScopeError("Selected fact owner is closed.")
        return FactRetentionScope(self, namespace, readonly)

    def _lookup(self, namespace, key):
        with self._lock:
            if self._closed:
                raise TransactionScopeError("Selected fact owner is closed.")
            stored = self._entries.get((namespace, key))
            if stored is None:
                return None
            self._entries.move_to_end((namespace, key))
            return detached(stored[0])

    def _discard(self, namespace, key):
        with self._lock:
            removed = self._entries.pop((namespace, key), None)
            if removed is not None:
                self._bytes -= removed[1]

    def _reserve_pending(self, size, previous_size):
        with self._lock:
            if self._closed:
                return False
            count = 1 if previous_size is None else 0
            delta = size - (previous_size or 0)
            while self._entries and (
                len(self._entries) + self._pending_count + count > _MAX_ENTRIES
                or self._bytes + self._pending_bytes + delta > _MAX_BYTES
            ):
                _, (_, removed) = self._entries.popitem(last=False)
                self._bytes -= removed
            if (
                self._pending_count + count > _MAX_ENTRIES
                or self._pending_bytes + delta > _MAX_BYTES
            ):
                return False
            self._pending_count += count
            self._pending_bytes += delta
            return True

    def _release_pending(self, count, size):
        with self._lock:
            self._pending_count -= count
            self._pending_bytes -= size

    def _publish(self, scope):
        with self._lock:
            # Candidates remain charged until this atomic transfer. A concurrent
            # reader cannot claim their budget while they still await publication.
            # Until the lock is acquired, scope.close still owns their release if
            # publication is interrupted while waiting.
            namespace, candidates, pending_bytes = scope.namespace, scope._candidates, scope._bytes
            scope._candidates, scope._bytes = OrderedDict(), 0
            self._pending_count -= len(candidates)
            self._pending_bytes -= pending_bytes
            if self._closed:
                return
            if scope._frontiers:
                if self._frontier_namespace != namespace:
                    self._frontier_namespace = namespace
                    self._frontiers.clear()
                self._frontiers.update(scope._frontiers)
            for key, fact in candidates.items():
                coordinate = namespace, key
                previous = self._entries.get(coordinate)
                if previous is not None:
                    if type(key) is EventFactKey and previous[0].value != fact.value:
                        raise TransactionScopeError("An immutable event has conflicting values.")
                    if previous[0].head > fact.head:
                        continue
                    if previous[0].head == fact.head:
                        if previous[0].value != fact.value:
                            raise TransactionScopeError("One fact revision has conflicting values.")
                        continue
                size = retained_size((coordinate, fact))
                if size > _MAX_BYTES:
                    continue
                if previous is not None:
                    self._bytes -= self._entries.pop(coordinate)[1]
                while self._entries and (
                    len(self._entries) + self._pending_count >= _MAX_ENTRIES
                    or self._bytes + self._pending_bytes + size > _MAX_BYTES
                ):
                    _, (_, removed) = self._entries.popitem(last=False)
                    self._bytes -= removed
                if self._pending_count >= _MAX_ENTRIES or self._pending_bytes + size > _MAX_BYTES:
                    continue
                # The candidate already owns its detached value; transfer it
                # without temporarily duplicating the retained payload.
                self._entries[coordinate] = fact, size
                self._bytes += size

    def close(self):
        with self._lock:
            self._closed = True
            self._entries.clear()
            self._components = None
            self._frontiers.clear()
            self._frontier_namespace = None
            self._bytes = 0


class FactRetentionScope:
    """Private candidates of one physical lease; no implicit transaction owner."""

    def __init__(self, owner, namespace, readonly):
        self.owner, self.namespace, self.readonly = owner, namespace, readonly
        self._thread, self._active = get_ident(), True
        self._candidates = OrderedDict()
        self._frontiers = {}
        self._bytes = 0

    def _require(self):
        if not self._active or self._thread != get_ident():
            raise TransactionScopeError("Retained fact scope is inactive or foreign.")

    def select_frontier(self, cursor, runtime_only):
        self._require()
        if all(
            value is None or type(value) is str and len(value) <= 256
            for value in (
                cursor.store_id,
                cursor.history_id,
                cursor.event_id,
                cursor.event_type,
                cursor.event_source,
            )
        ):
            self._frontiers[runtime_only] = cursor

    def known(self, key):
        self._require()
        local = self._candidates.get(key)
        retained = self.owner._lookup(self.namespace, key)
        if local is None:
            return retained
        if retained is None or local.head >= retained.head:
            return detached(local)
        return retained

    def remember(self, key, head, value):
        self._require()
        _validate(key, head, value)
        if not self.readonly and type(key) is not EventFactKey:
            return
        fact = RetainedFact(head, detached(value))
        previous = self._candidates.get(key)
        if previous is not None and type(key) is EventFactKey and previous.value != value:
            raise TransactionScopeError("An immutable event has conflicting values.")
        if previous is not None and previous.head > head:
            return
        if previous is not None and previous.head == head and previous.value != value:
            raise TransactionScopeError("One fact revision has conflicting values.")
        size = retained_size(((self.namespace, key), fact))
        if size > _MAX_BYTES:
            return
        previous_size = (
            None if previous is None else retained_size(((self.namespace, key), previous))
        )
        if not self.owner._reserve_pending(size, previous_size):
            return
        if previous is not None:
            self._bytes -= previous_size
            self._candidates.pop(key)
        self._candidates[key] = fact
        self._bytes += size

    def publish(self):
        """Called only after successful native scope and physical-lease closure."""
        self._require()
        try:
            self.owner._publish(self)
        finally:
            self.close()

    def close(self):
        self._active = False
        self.owner._release_pending(len(self._candidates), self._bytes)
        self._candidates.clear()
        self._bytes = 0


def _event_owner(transactions):
    scope = getattr(transactions, "_scope", None)
    if scope is not None:
        return scope
    token = getattr(transactions, "_read_token", None)
    return None if token is None else token[0]


@contextmanager
def initial_event_admission(transactions):
    """Private fixed entry after BEGIN, before any participant or owner writes."""
    if getattr(transactions, "_event_admitting_writer", None) is not None:
        raise TransactionScopeError("Event prefix already has an admission owner.")
    transactions._event_admitting_writer = transactions._scope
    try:
        yield
    finally:
        transactions._event_admitting_writer = None


def remember_event_prefix(transactions, observation):
    """Keep the prefix already acquired by admission, within its exact native owner.

    This adds no query and admits no later transaction. Phase owners carry the
    same evidence in their observation; ordinary snapshots/writers use this
    receipt. A writer's subsequent appends cannot advance this committed prefix.
    """
    if transactions is None or getattr(transactions, "_event_fact_session", None) is None:
        return
    writer = getattr(transactions, "_scope", None)
    if writer is not None and getattr(transactions, "_event_admitting_writer", None) is not writer:
        # A later arbitrary writer read could include its own uncommitted
        # appends. Only the callback-free session entry proves a committed H.
        return
    owner = _event_owner(transactions)
    if owner is not None:
        previous = getattr(transactions, "_event_prefix", None)
        if previous is None or previous[0] is not owner:
            transactions._event_prefix = owner, get_ident(), transactions._connection, observation


def _event_binding(store):
    from branespace.data_layer.transactions.phase import StorageObservationPhase

    transactions = store._transactions
    session = getattr(transactions, "_event_fact_session", None)
    if session is None:
        return None
    scope = session._fact_retention_scope
    scope._require()
    if (
        session.transactions is not transactions
        or session._connection is not store._connection
        or transactions._connection is not store._connection
        or type(getattr(session, "events", None)) is not type(store)
        or getattr(transactions, "_uncertain", False)
        or getattr(transactions, "_read_retired", False)
        or getattr(transactions, "_observation_retired", False)
    ):
        raise TransactionScopeError("Event facts belong to another or unavailable native owner.")
    session._require_read_participants()
    phase = getattr(transactions, "_storage_phase", None)
    if type(phase) is StorageObservationPhase:
        if phase.session is not session:
            raise TransactionScopeError("Event facts belong to another storage phase.")
        phase.require_scope(phase.scope)
        observation = phase.observation
    elif phase is not None:
        return None
    else:
        receipt = getattr(transactions, "_event_prefix", None)
        owner = _event_owner(transactions)
        if owner is None or receipt is None or receipt[0] is not owner:
            return None
        if receipt[1] != get_ident() or receipt[2] is not store._connection:
            raise TransactionScopeError("Event prefix belongs to another native owner.")
        observation = receipt[3]
    if (
        observation.history != scope.namespace.history
        or observation.revision != scope.namespace.revision
        or getattr(session, "_expected_revision", observation.revision) != observation.revision
        or getattr(session, "_expected_history", observation.history)
        not in (None, observation.history)
        or (observation.cursor.store_id, observation.cursor.history_id)
        != (scope.namespace.history.identity.store_id, scope.namespace.history.history_id)
    ):
        raise TransactionScopeError("Event prefix differs from selected storage coordinates.")
    return scope, observation.cursor.sequence


def _read_event_facts(store, selectors, read):
    binding = _event_binding(store)
    if binding is None:
        return read(selectors)
    scope, prefix = binding
    values, missing = {}, []
    for selector in dict.fromkeys(selectors):
        known = scope.known(EventFactKey(selector))
        if known is not None and known.value.sequence <= prefix:
            values[selector] = known.value
        else:
            missing.append(selector)
    if missing:
        acquired = read(tuple(missing))
        if len(acquired) != len(missing):
            raise EventValidationError("Exact event lookup returned an invalid result count.")
        for selector, event in zip(missing, acquired, strict=True):
            values[selector] = event
            # Absence can change on append. Own uncommitted appends can roll
            # back. Neither may enter the selected owner's retained facts.
            if event is not None and event.sequence <= prefix:
                _validate(EventFactKey(selector), (event.sequence,), event)
                for identity in (event.id, event.sequence):
                    scope.remember(EventFactKey(identity), (event.sequence,), event)
    return tuple(detached(values[selector]) for selector in selectors)


def retain_event_read(reader):
    """Share point, sequence and batch reads below all five native event ports.

    Admission and callback witnesses remain at their existing boundaries.
    A hit performs only local custody checks, never another freshness query.
    """
    if reader.__name__ == "get_event":

        @wraps(reader)
        def get_event(store, event_id):
            identity = str.__str__(require_non_empty("event_id", event_id))
            return _read_event_facts(store, (identity,), lambda ids: (reader(store, ids[0]),))[0]

        return get_event
    if reader.__name__ == "get_event_at_sequence":

        @wraps(reader)
        def get_event_at_sequence(store, sequence):
            if type(sequence) is not int or not 0 < sequence <= _MAX_REVISION:
                raise EventValidationError("event sequence is invalid.")
            return _read_event_facts(store, (sequence,), lambda ids: (reader(store, ids[0]),))[0]

        return get_event_at_sequence
    if reader.__name__ == "get_events":

        @wraps(reader)
        def get_events(store, event_ids):
            if type(event_ids) is not tuple:
                raise ValueError("Event identities must be an exact tuple.")
            identities = tuple(
                str.__str__(require_non_empty("event_id", value)) for value in event_ids
            )
            scalar = store.get_event
            if getattr(scalar, "__self__", None) is not store or getattr(
                scalar, "__func__", None
            ) is not reader.__globals__.get("_SCALAR_EVENT_READ"):
                return tuple(scalar(key) for key in identities)
            return _read_event_facts(store, identities, lambda ids: reader(store, ids))

        return get_events
    raise ValueError("Retained event reader is not an existing event port.")


def retain_session_facts(
    dialect,
    *,
    owner_attribute="connection_owner",
    participant_names=("local_identity", "scoped_permissions", "settings"),
    readonly=None,
):
    """Publish only after the decorated native session and its transport close."""
    from branespace.data_layer.transactions.fact_readers import (
        installed_fact_components,
    )
    from branespace.data_layer.transactions.phase import DeferredStorageSession

    if owner_attribute not in ("connection_owner", "resources", "connections"):
        raise ValueError("Selected fact owner attribute is invalid.")
    if readonly is not None and type(readonly) is not bool:
        raise ValueError("Retained session read policy is invalid.")

    if (
        type(participant_names) is not tuple
        or not participant_names
        or len(set(participant_names)) != len(participant_names)
        or set(participant_names) - {"local_identity", "scoped_permissions", "settings"}
    ):
        raise ValueError("Retained fact participant declaration is invalid.")

    def decorate(open_session):
        @wraps(open_session)
        @contextmanager
        def retained(provider, *args, **kwargs):
            scope = None
            try:
                with open_session(provider, *args, **kwargs) as yielded:
                    session = getattr(yielded, "_session", yielded)
                    owner = getattr(provider, owner_attribute)
                    history = getattr(session, "_fact_history", session._expected_history)
                    # An unpinned deferred phase admits only initial history.
                    if (
                        history is None
                        and type(yielded) is DeferredStorageSession
                        and session._expected_revision is not None
                    ):
                        identity = session._expected_revision.identity
                        history = CoreHistoryAdmission(identity, identity.history_id)
                    if (
                        owner is not None
                        and session._expected_revision is not None
                        and history is not None
                    ):
                        components = owner.fact_retention.components(
                            dialect,
                            lambda: installed_fact_components(dialect),
                        )
                        try:
                            namespace = FactNamespace(
                                history,
                                session._expected_revision,
                                components.manifest,
                            )
                        except ValueError as error:
                            raise CoreStorageUnavailable(
                                "Retained facts differ from the selected storage coordinates."
                            ) from error
                        scope = owner.fact_retention.scope(
                            namespace,
                            readonly=kwargs.get("readonly", False)
                            if readonly is None
                            else readonly,
                        )
                        session._fact_retention_scope = scope
                        session._agent_work_selection = getattr(provider, "_no_work_proof", None)
                        session.transactions._event_fact_session = session
                        session._fact_components = components
                        for name in participant_names:
                            getattr(session, name)._retained_fact_binding = (
                                scope,
                                session,
                                components,
                            )
                    yield yielded
            except BaseException:
                if scope is not None:
                    scope.close()
                raise
            else:
                if scope is not None:
                    receipt = getattr(session, "_fact_cleanup_receipt", None)
                    if receipt is not None and receipt.confirmed is not True:
                        scope.close()
                    else:
                        scope.publish()

        return retained

    return decorate


def retained_size(value, seen=None):
    if seen is None:
        seen = set()
    if id(value) in seen or isinstance(value, type):
        return 0
    seen.add(id(value))
    size = getsizeof(value)
    if type(value) in (dict, MappingProxyType):
        if type(value) is MappingProxyType:
            size += getsizeof(dict(value))
        children = tuple(value.keys()) + tuple(value.values())
    elif type(value) is FrozenJsonArray:
        size += getsizeof(value.__dict__) + getsizeof(value._values)
        children = tuple(value)
    elif type(value) in (tuple, list, frozenset):
        children = value
    elif is_dataclass(value) and not isinstance(value, type):
        size += getsizeof(value.__dict__) if hasattr(value, "__dict__") else 0
        children = tuple(getattr(value, field.name) for field in fields(value))
    else:
        children = ()
    return size + sum(retained_size(item, seen) for item in children)


class TransactionObservations:
    def __init__(self, witness):
        self._witness = witness
        self.clear()

    def clear(self):
        self._token = None
        self._values = {}
        self._bytes = 0
        self._disabled = False

    def invalidate(self):
        self.clear()
        self._disabled = True

    def retained(self, key):
        """Return an existing observation only while this exact native read segment is current."""
        if self._disabled or key not in self._values:
            return NotImplemented
        token = self._witness()
        if token is None or self._token != (get_ident(), token):
            return NotImplemented
        return detached(self._values[key])

    def before_command_receipt(self, *, private_records=False):
        """Detach the existing read segment from a mutation of command_idempotency alone."""
        if self._disabled or not self._values or self._token != (get_ident(), self._witness()):
            return None
        kept = {}
        for key, value in self._values.items():
            if type(key) is not tuple or len(key) != 2:
                continue
            owner, selector = key
            family = selector[0] if type(selector) is tuple and selector else selector
            if (
                owner == "history"
                and family == "permanent_exclusions"
                or owner == "conversations"
                and family in ("private_session", "queue_heads")
                or owner == "ownership"
                and family == "owned_resource_with_brane"
                or owner == "branes"
                and family == "existing_type"
                or private_records
                and (
                    owner == "personal_turns"
                    and type(selector) is tuple
                    and (len(selector) == 6 or family in ("worker_frontier", "history_before"))
                    or owner == "turns"
                    and family == "active_candidates"
                    or owner == "personal_inputs"
                    and type(selector) is tuple
                    and len(selector) == 2
                    and type(selector[1]) is tuple
                    and (family == "entry_rows" or selector[1][:1] == ("canonical_input_set",))
                )
                or owner == "routing_attempts"
                and family == "active_for_conversation"
            ):
                kept[key] = value
        return (kept, self._bytes) if kept else None

    def after_command_receipt(self, kept):
        if kept is None or self._disabled or self._values:
            return
        token = self._witness()
        if token is not None:
            self._token = get_ident(), token
            # Values already belong to this owner and ordinary reads still detach
            # them. The original byte count conservatively includes discarded rows.
            self._values, self._bytes = kept

    def read(self, key, read, *, related=None):
        try:
            return self._read(key, read, related=related)
        except BaseException:
            self.invalidate()
            raise

    def read_many(self, keys, read):
        """Acquire only missing raw records under this same complete witness."""
        try:
            if self._disabled:
                return read(keys)
            token = self._witness()
            if token is None:
                self.invalidate()
                return read(keys)
            token = get_ident(), token
            if token != self._token:
                self.clear()
                self._token = token
            missing = tuple(key for key in keys if key not in self._values)
            if not missing:
                return tuple(detached(self._values[key]) for key in keys)
            acquired = read(missing)
            if type(acquired) is not tuple or len(acquired) != len(missing):
                raise ValueError("Observed record set must match its complete selectors.")
            if token != (get_ident(), self._witness()):
                # Never combine retained records from one cut with newly read
                # records from another. The ordinary complete acquisition owns
                # all selectors after loss of the optional reuse proof.
                self.invalidate()
                return read(keys)
            values = dict(zip(missing, acquired, strict=True))
            result = tuple(
                values[key] if key in values else detached(self._values[key]) for key in keys
            )
            for key, value in values.items():
                self._retain(key, value)
            return result
        except BaseException:
            self.invalidate()
            raise

    def _retain(self, key, value):
        if len(self._values) >= 64 or key in self._values:
            return
        try:
            size = retained_size(value)
            if self._bytes + size <= 16 * 1024 * 1024:
                self._values[key] = detached(value)
                self._bytes += size
        except UnretainedObservation:
            pass

    def _read(self, key, read, *, related=None):
        if self._disabled:
            return read()
        token = self._witness()
        if token is None:
            self.invalidate()
            return read()
        token = (get_ident(), token)
        if token != self._token:
            self.clear()
            self._token = token
        if key in self._values:
            return detached(self._values[key])
        try:
            value = read()
            # The same witness covers set acquisition and its fixed derivation
            # into individual records; publishing each item must not perform
            # another native proof round trip.
            additional = {} if related is None else related(value)
            if type(additional) is not dict or key in additional:
                raise ValueError("Related observations must have distinct keys.")
        except BaseException:
            self.invalidate()
            raise
        if token != (get_ident(), self._witness()):
            self.invalidate()
            return value
        for selected, record in ((key, value), *additional.items()):
            self._retain(selected, record)
        return value


def _content_key(value, remaining):
    """Exact typed immutable bytes/values, never a row ID or freshness hint."""
    remaining[0] -= 1
    if remaining[0] < 0:
        raise UnretainedObservation
    kind = type(value)
    if value is None or kind in (str, bytes, int, bool):
        return kind, value
    if kind is float:
        return kind, value.hex()
    if isinstance(value, Enum):
        return kind, _content_key(value.value, remaining)
    if kind in (tuple, list, FrozenJsonArray):
        return kind, tuple(_content_key(item, remaining) for item in value)
    if kind in (dict, MappingProxyType):
        return kind, tuple(
            (_content_key(key, remaining), _content_key(item, remaining))
            for key, item in value.items()
        )
    if is_dataclass(value) and not isinstance(value, type):
        return kind, tuple(
            (field.name, _content_key(getattr(value, field.name), remaining))
            for field in fields(value)
        )
    raise UnretainedObservation


class ContentDecodeMemo:
    """Bounded pure decode results over complete content; no current decisions.

    Fresh storage acquisition and graph/authority validation remain outside.
    Callers receive detached values, so mutating a returned DTO cannot poison
    another read. Invalid/oversized content uses the ordinary decoder.
    """

    def __init__(self, *, maximum_entries=64, maximum_bytes=16 * 1024 * 1024):
        self._lock, self._entries = Lock(), OrderedDict()
        self._capacity, self._maximum, self._bytes = maximum_entries, maximum_bytes, 0

    def clear(self):
        with self._lock:
            self._entries.clear()
            self._bytes = 0

    def read(self, content, decode):
        try:
            key = _content_key(content, [100_000])
        except UnretainedObservation, RecursionError:
            return decode()
        with self._lock:
            entry = self._entries.get(key)
            if entry is not None:
                self._entries.move_to_end(key)
        if entry is not None:
            # Published values are private and never mutated. Copy outside the
            # shared lock; an eviction cannot change this retained reference.
            return detached(entry[0])
        try:
            # Size is an admission cost, not a hit cost. An exact existing key
            # has already passed this budget and is still counted in _bytes.
            key_size = retained_size(key)
            if key_size > self._maximum // 2:
                return decode()
        except UnretainedObservation, RecursionError:
            return decode()
        value = decode()
        try:
            private = detached(value)
            size = key_size + retained_size(private)
            if size > self._maximum:
                return value
        except UnretainedObservation, RecursionError:
            return value
        with self._lock:
            previous = self._entries.pop(key, None)
            self._bytes -= 0 if previous is None else previous[1]
            self._entries[key] = private, size
            self._bytes += size
            while len(self._entries) > self._capacity or self._bytes > self._maximum:
                _, (_, removed) = self._entries.popitem(last=False)
                self._bytes -= removed
        return value
