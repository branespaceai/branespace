"""Bounded reuse of pure records inside one unchanged, owned transaction.

The adapter supplies a live witness on *every* access. None means no reuse.
Witnesses must change at each transaction boundary and become unavailable after
any write (including a write rolled back to a savepoint). No result survives a
transaction or substitutes for currentness, permission or effect admission.

Serialized writer clock observations below acquire equality evidence without
retaining records; their callers keep the original native mutation checkpoint.
"""

import json
from collections import OrderedDict
from contextlib import ExitStack, contextmanager
from dataclasses import asdict, fields, is_dataclass
from enum import Enum
from hashlib import sha256
from importlib import import_module
from sys import getsizeof
from threading import Lock, get_ident
from types import FunctionType, MappingProxyType

from branespace.kernel.domain.substrate.json_values import (
    FrozenJsonArray,
    to_json_compatible,
)
from branespace.kernel.domain.substrate.json_values import (
    ValueDetachmentError as UnretainedObservation,
)
from branespace.kernel.domain.substrate.json_values import (
    detached_value as detached,
)
from branespace.kernel.domain.substrate.storage import CoreHistoryAdmission, CoreStorageRevision
from branespace.kernel.ports.substrate.transactions import (
    CorePromptReadObservation,
    CoreWriterReadObservation,
    TransactionScopeError,
)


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
        return kind, tuple((_content_key(key, remaining), _content_key(item, remaining))
                           for key, item in value.items())
    if is_dataclass(value) and not isinstance(value, type):
        return kind, tuple((field.name, _content_key(getattr(value, field.name), remaining))
                           for field in fields(value))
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


@contextmanager
def fixed_storage_acquisition(provider, *, dialect, expected_history=None, single_statement=False):
    """Private adapter program lifetime; never a callback or a public session port.

    Statement-only programs use the native statement cut on SQLite/PostgreSQL.
    Programs with multiple reads own one fixed snapshot through all reads. Both
    release the borrower and confirm cleanup before their caller returns facts.
    """
    from branespace.data_layer.transactions.fact_readers import closed_read_phase
    from branespace.data_layer.transactions.phase import fixed_read_boundary
    from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable

    phase = (closed_read_phase(provider, expected_history=expected_history) if single_statement
             else provider.phase_session(readonly=True, expected_history=expected_history))
    with phase as owner:
        session, proof = owner._session, owner._session._idle_proof
        owner._entered = owner._used = True
        try:
            if proof is not None:
                proof.begin_snapshot()
            session._require_read_participants()
            if dialect in ("mysql", "oracle", "sqlserver"):
                native = import_module(f"branespace.data_layer.{dialect}.transactions.fixed_reads")
                boundary = native.read_boundary(session, **(
                    {"namespace": provider.destination.namespace} if dialect == "oracle" else {}
                ))
            elif single_statement:
                native = import_module(f"branespace.data_layer.{dialect}.transactions.fixed_reads")
                boundary = native.read_boundary(session)
            else:
                boundary = fixed_read_boundary(session, dialect)
            with boundary:
                yield session
            session._require_read_participants()
            if owner._closed:
                raise CoreStorageUnavailable("Fixed acquisition owner closed during its read.")
            if proof is not None:
                proof.settle_snapshot()
        except BaseException:
            if proof is not None:
                proof.fail()
            raise
        finally:
            owner._entered = False
    cleanup = getattr(session, "_fact_cleanup_receipt", None)
    if cleanup is not None and cleanup.confirmed is not True:
        raise CoreStorageUnavailable("Fixed acquisition cleanup is unconfirmed.")


def acquire_currentness_probe(session, components):
    """A fixed program; no repository, handle or callback escapes its snapshot."""
    from branespace.data_layer.transactions.fact_readers import (
        FactComponents,
        _clock_witness,
        _current_clock,
        _require_clock_witness,
        closed_read_boundary,
    )

    if type(components) is not FactComponents:
        raise TransactionScopeError("Current facts require their compiled adapter programs.")
    if (components.dialect in ("mysql", "oracle", "sqlserver")
            and session.transactions._structural_profile_owner is not None):
        native = import_module(f"branespace.data_layer.{components.dialect}.transactions.fixed_reads")
        return native.acquire_currentness_probe(session, components)
    with closed_read_boundary(session, components.dialect):
        eligible, witness = _clock_witness(session, components)
        result = _current_clock(session, components, eligible=eligible)
        _require_clock_witness(session, components, witness)
    return result


def retained_clock_profile(transactions, components, head, context):
    """Fresh native context and protected generation under the adapter's barrier.

    The fixed program owns that barrier through cleanup. MySQL additionally
    compares a fresh post-rollback generation before releasing its result.
    Candidates belong to the existing selected owner and publish only after
    its borrower has completed native cleanup.
    """
    if head["complete"] != 1:
        return False
    owner = transactions._structural_profile_owner
    if owner is None:
        return components.clock.eligible(transactions._connection)
    key = owner._revision, owner._history, context, tuple(sorted(head.items()))
    eligible = owner._structural_profile == key or components.clock.eligible(transactions._connection)
    if eligible:
        transactions._structural_profile_candidate = key
    return eligible


@contextmanager
def _currentness_fact_phase(owner, observation, *, witness, initial=None):
    """Lend one fixed snapshot to pure readers; compare native entry/exit state."""
    from branespace.data_layer.transactions.phase import StorageObservationPhase

    session, thread = owner._session, get_ident()
    transactions, connection = session.transactions, session._connection
    history, revision = session._expected_history, session._expected_revision
    if witness is None:
        raise TransactionScopeError("Fixed facts have no native read witness.")
    initial = witness() if initial is None else initial
    if initial is None:
        raise TransactionScopeError("Fixed facts have no native read witness.")
    previous = transactions._read_token
    token = (object(), initial) if previous is None else previous
    transactions._read_token = token
    phase = None

    def active():
        if (
            owner._closed or not owner._entered or not owner._used or owner._thread != thread
            or get_ident() != thread or owner._session is not session
            or session.transactions is not transactions or session._connection is not connection
            or transactions._connection is not connection or transactions._scope is not None
            or transactions._storage_phase is not phase or transactions._read_token is not token
            or session._expected_history != history or session._expected_revision != revision
            or transactions._uncertain or getattr(transactions, "_observation_retired", False)
            or getattr(transactions, "_read_retired", False)
        ):
            raise TransactionScopeError("Fixed facts lost their original read owner.")
        return True

    def borrowed_witness():
        active()
        return initial

    try:
        phase = StorageObservationPhase(
            session=session, scope=None, observation=observation,
            observe=borrowed_witness, active=active, _acquired_witness=initial,
        )
        transactions._storage_phase = phase
        session._preparation_snapshot_active = True
        yield
        session._require_read_participants()
        active()
        if witness() != initial:
            raise TransactionScopeError("Fixed facts changed their native snapshot.")
        phase.finish()
    finally:
        session._preparation_snapshot_active = False
        transactions._storage_phase = None
        transactions._read_token = previous
        if phase is not None:
            phase.close()


@contextmanager
def _currentness_cut(owner, components, *, reuse):
    """Compare retained facts and read any replacement in one native snapshot.

    A cache miss never starts another observation. The private reuse function
    compares detached DTOs only; no host callback or effect runs in this reader.
    """
    from branespace.data_layer.transactions.fact_readers import (
        _clock_witness,
        _current_clock,
    )
    from branespace.data_layer.transactions.fact_retention import FactNamespace
    from branespace.data_layer.transactions.phase import fixed_read_boundary

    session, dialect = owner._session, components.dialect
    transactions = session.transactions

    def retained(observation, clock):
        if reuse is None:
            return None
        namespace = FactNamespace(observation.history, observation.revision, components.manifest)
        return reuse(observation, namespace, clock)

    if dialect == "postgresql" or (
        dialect in ("mysql", "oracle", "sqlserver")
        and transactions._structural_profile_owner is not None
    ):
        native = import_module(f"branespace.data_layer.{dialect}.transactions.fixed_reads")
        with native.currentness_snapshot(session, components) as (observation, clock, witness):
            value = retained(observation, clock)
            if value is not None:
                yield observation.history, clock, value
            else:
                with _currentness_fact_phase(owner, observation, witness=witness):
                    yield observation.history, clock, None
        return

    if dialect == "sqlite":
        adapter = import_module("branespace.data_layer.sqlite.transactions.fixed_reads")
        if type(session) is adapter._ResourceSession:
            adapter.prepare_currentness_snapshot(session)
    with ExitStack() as native:
        native.enter_context(fixed_read_boundary(session, dialect))
        if dialect in ("sqlite", "postgresql"):
            native.enter_context(transactions.observed_snapshot())
        initial = transactions._observation_witness()
        if initial is None:
            raise TransactionScopeError("Fixed facts have no native read witness.")
        eligible, clock_witness = _clock_witness(session, components)
        if clock_witness is not None and clock_witness is not initial:
            raise TransactionScopeError("Fixed facts changed their clock witness.")
        observation, clock = _current_clock(session, components, eligible=eligible)
        if transactions._observation_witness() is not initial:
            raise TransactionScopeError("Fixed facts changed during acquisition.")
        with _currentness_fact_phase(owner, observation,
            witness=transactions._observation_witness, initial=initial):
            yield observation.history, clock, retained(observation, clock)


@contextmanager
def retained_currentness_acquisition(provider, *, history, dialect, reuse=None):
    """One physical owner for admission, reuse and any required fact refresh.

    Results leave only after native snapshot and physical borrower cleanup.
    The two fixed currentness readers supply pure retained-fact comparisons;
    generic callback and authority phases keep their ordinary boundaries.
    """
    from branespace.data_layer.transactions.admission import read_history_pin
    from branespace.data_layer.transactions.fact_readers import (
        closed_read_phase,
        installed_fact_components,
    )
    from branespace.data_layer.transactions.phase import DeferredStorageSession

    history = read_history_pin(provider.expected_history, history)
    attribute = {"mysql": "resources", "sqlserver": "connections"}.get(dialect, "connection_owner")
    selected = getattr(provider, attribute)
    components = (installed_fact_components(dialect) if selected is None else
        selected.fact_retention.components(dialect, lambda: installed_fact_components(dialect)))
    with closed_read_phase(provider, expected_history=history) as owner:
        if (
            type(owner) is not DeferredStorageSession or owner._closed
            or owner._entered or owner._used or owner._refresh_only or owner._source_only
            or owner._resource_only or owner._thread != get_ident()
        ):
            raise TransactionScopeError("Fixed facts require a fresh native owner.")
        session, proof = owner._session, owner._session._idle_proof
        if (
            session.transactions._storage_phase is not None or session.transactions._scope is not None
            or session._expected_history != history
            or session._expected_revision != provider.expected_revision
        ):
            raise TransactionScopeError("Fixed facts changed their selected native owner.")
        owner._entered = owner._used = True
        try:
            session._require_read_participants()
            if proof is not None:
                proof.begin_snapshot()
            with _currentness_cut(owner, components, reuse=reuse) as (admitted, clock, retained):
                yield session, admitted, clock, retained
            session._require_read_participants()
            if owner._closed:
                raise TransactionScopeError("Fixed facts lost their native owner.")
            if proof is not None:
                proof.settle_snapshot()
        except BaseException:
            if proof is not None:
                proof.fail()
            raise
        finally:
            owner._entered = False
    cleanup = getattr(session, "_fact_cleanup_receipt", None)
    if cleanup is not None and cleanup.confirmed is not True:
        raise TransactionScopeError("Fixed facts cleanup is unconfirmed.")


@contextmanager
def fixed_currentness_acquisition(provider, *, history, dialect):
    with retained_currentness_acquisition(provider, history=history, dialect=dialect) as values:
        yield values[:3]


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

    def read(self, key, read):
        try:
            return self._read(key, read)
        except BaseException:
            self.invalidate()
            raise

    def _read(self, key, read):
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
        except BaseException:
            self.invalidate()
            raise
        if token != (get_ident(), self._witness()):
            self.invalidate()
            return value
        try:
            size = retained_size(value)
            if len(self._values) < 64 and self._bytes + size <= 16 * 1024 * 1024:
                self._values[key] = detached(value)
                self._bytes += size
        except UnretainedObservation:
            pass
        return value


def graph_reader_implementations(*classes):
    """Pin the concrete native replay methods at adapter import, before use."""
    return tuple((cls, tuple((name, value) for name, value in vars(cls).items()
                            if type(value) in (FunctionType, staticmethod, classmethod)))
                 for cls in classes)


def native_readers_match(owners, implementations, connection):
    """Keep substituted native readers on their ordinary dispatch path."""
    for owner, (cls, methods) in zip(owners, implementations, strict=True):
        if type(owner) is not cls:
            return False
        native = vars(owner).get("_connection", vars(owner).get("_db"))
        if native is not connection:
            return False
        for name, original in methods:
            actual = getattr(owner, name)
            expected = original if type(original) is FunctionType else original.__func__
            if (getattr(actual, "__func__", actual) is not expected
                    or type(original) is FunctionType and getattr(actual, "__self__", None) is not owner
                    or type(original) is classmethod and getattr(actual, "__self__", None) is not cls):
                return False
    return True


def read_graph_observation(store, key, read, *, participant, implementations, retain_writer=True,
                           additional_readers=()):
    """Reuse canonical graph facts only in the original unchanged native phase.

    This retains no current authority result. Writes, savepoint rollback,
    replacement readers and native phase changes preserve fresh reconstruction.
    A native adapter may choose fresh writer reads when their bounded acquisition
    costs less than proving reuse. Its original phase still owns native guards.
    """
    from branespace.data_layer.transactions.phase import StorageObservationPhase

    transactions = store._transactions
    phase = transactions._storage_phase
    if type(phase) is not StorageObservationPhase:
        return read()
    owners = (store, store._events, store._branes, store._relations, *additional_readers)
    if not native_readers_match(owners, implementations, store._connection):
        return read()
    if (any(getattr(reader, "_transactions", None) is not None
                   and reader._transactions is not transactions for reader in owners)
            or phase.session.transactions is not transactions
            or phase.session._connection is not store._connection):
        raise TransactionScopeError("Graph facts belong to another native owner.")
    phase.require_scope(phase.scope)
    if participant is not None and getattr(phase.session, participant) is not store:
        # An ordinary nested reader may reconstruct this same native graph.
        # Only the registered participant may reuse its retained records.
        return read()
    if phase.scope is not None and not retain_writer:
        return read()
    records = phase._read_records if phase.scope is None else transactions.observations
    # Factory-created registration readers have no retained session attribute.
    # Their pinned native implementations and exact connection/transaction owner
    # establish the same phase; callbacks only run on their uncached write paths.
    return records.read((participant or type(store), key), read)


def _fact_value(value):
    if is_dataclass(value) and not isinstance(value, type):
        return {"record": type(value).__module__ + "." + type(value).__qualname__,
                "fields": {field.name: _fact_value(getattr(value, field.name))
                           for field in fields(value)}}
    if type(value) is tuple:
        return [_fact_value(item) for item in value]
    return to_json_compatible(value)


def same_canonical_facts(actual, expected):
    """Compare inert native records without Python's bool/numeric aliasing."""
    # Validate/detach both inputs exactly as before, including values beyond an
    # early mismatch. Encoding and sorting two complete JSON strings adds no
    # evidence: the typed comparison preserves the same finite JSON equality,
    # including integer/float distinctions and the sign of floating-point zero.
    return _same_json_facts(_fact_value(actual), _fact_value(expected))


def _same_json_facts(left, right):
    kind = type(left)
    if kind is not type(right):
        return False
    if kind is dict:
        return left.keys() == right.keys() and all(
            _same_json_facts(value, right[key]) for key, value in left.items()
        )
    if kind is list:
        return len(left) == len(right) and all(
            _same_json_facts(a, b) for a, b in zip(left, right, strict=True)
        )
    if kind is float:
        return left.hex() == right.hex()
    return left == right


def clock_components(session, *, dialect):
    from branespace.data_layer.transactions.fact_readers import (
        installed_fact_components,
    )
    from branespace.kernel.ports.substrate.transactions import TransactionScopeError

    components = getattr(session, "_fact_components", None)
    if components is None:
        components = installed_fact_components(dialect)
    if components.dialect != dialect:
        raise TransactionScopeError("Core clock belongs to another adapter.")
    return components


def read_serialized_clock(session, *, dialect, scope):
    """Acquire fixed-Core equality evidence inside the caller's guarded writer.

    Writer eligibility is independent of readonly profile evidence. This does
    not retain facts, acknowledge writes or refresh an existing native snapshot.
    The owning operation brackets the complete acquisition with its original
    native checkpoint; repeating those checks here would add nested round trips.
    """
    from branespace.data_layer.transactions.query_parts import statement
    from branespace.kernel.ports.substrate.transactions import TransactionScopeError

    transactions = session.transactions
    components = clock_components(session, dialect=dialect)
    if dialect == "mysql":
        eligible = transactions._writer_mutation_profile(scope.native_observation) is not None
    elif dialect == "sqlserver":
        eligible = transactions._writer_change_tracking()
    elif dialect == "oracle":
        from branespace.data_layer.oracle.database.change_tracking import change_tracking_eligible
        from branespace.data_layer.oracle.database.statements import row

        namespace = row(session._connection,
            "SELECT phase FROM managed_namespace_history ORDER BY revision DESC FETCH FIRST 1 ROWS ONLY",
        )
        eligible = (namespace is None or namespace["phase"] == "ready") and (
            change_tracking_eligible(session._connection)
        )
    elif dialect in {"sqlite", "postgresql"}:
        # Their exact admitted schema includes the fixed-Core trigger inventory
        # and protected runtime privilege profile.
        eligible = True
    else:
        eligible = False
    if not eligible:
        raise TransactionScopeError("Serialized Core committed-change profile is unavailable.")
    sql, parameters = statement((components.clock.parts(),), dialect=dialect, maximum_rows=1)
    clock = components.clock.decode(components.read(session._connection, sql, parameters))
    return components, clock


def observe_prompt_reads(session, *, dialect, dependency=None):
    """Read complete change evidence under this phase's original native guard.

    No native witness survives this call. Local generations conservatively end
    reuse on every writer transition, including rollback. An adapter without a
    selected physical owner or protected clock keeps its ordinary fresh path.
    """
    from branespace.data_layer.transactions.fact_readers import read_committed_revision

    transactions = session.transactions
    connection = session._connection
    lease = getattr(connection, "_lease", None)
    changes = getattr(transactions, "_local_changes", None) if lease is None else lease._owner.changes
    history = session.admitted_history
    revision = session._expected_revision
    if changes is None or type(revision) is not CoreStorageRevision or type(history) is not CoreHistoryAdmission:
        return None
    local = changes.prompt_generation
    scope = transactions._scope
    if dependency not in (None, "history"):
        raise ValueError("Prompt read dependency is unavailable.")
    session.require_coherent_read()
    tracked = getattr(transactions, "_prompt_write_interval", None)
    if (scope is not None and dependency == "history" and dialect in {"sqlite", "oracle"}
            and tracked is None and getattr(transactions, "_prompt_writer_token", None) is not None):
        tracked = _PromptWriteInterval(session, dialect)
        transactions._prompt_write_interval = tracked
    if scope is None:
        clock = read_committed_revision(session, dialect=dialect)
    else:
        checkpoint = transactions.phase_checkpoint(scope)
        _, clock = read_serialized_clock(session, dialect=dialect, scope=scope)
        transactions.require_phase_unchanged(scope, checkpoint)
    if clock is None or changes.prompt_generation != local:
        return None
    if dependency == "history":
        interval = None if tracked is None else (tracked.before, tracked.unchanged())
        version = changes.prompt_history_version(_prompt_clock(clock, dialect),
            writer=getattr(transactions, "_prompt_writer_token", None), interval=interval)
        if version is None:
            return None
        return CorePromptReadObservation(history, revision, sha256(b"history").hexdigest(), changes, version)
    encoded = json.dumps(clock, ensure_ascii=True, separators=(",", ":"), allow_nan=False).encode()
    return CorePromptReadObservation(history, revision, sha256(encoded).hexdigest(), changes, local)


def _prompt_clock(clock, dialect):
    # Oracle's commit SCN changes at COMMIT. The protected, strictly increasing
    # logical revision accounts for every write while the clock row is locked.
    return clock[:2] if dialect == "oracle" else clock


class _PromptWriteInterval:
    """Account for an exact local writer's history-independent commands.

    SQLite already holds BEGIN IMMEDIATE. Oracle additionally locks the
    protected clock: even a raw writer outside Core cannot enter this interval.
    Unknown commands or native mutations lose preservation. No facts are kept.
    Other adapters keep conservative clock equality; no privilege is expanded.
    """

    def __init__(self, session, dialect):
        self.session, self.dialect = session, dialect
        self.transactions, self.scope = session.transactions, session.transactions._scope
        self.depth, self.safe = 0, True
        if dialect == "oracle":
            from branespace.data_layer.oracle.database.statements import row
            value = row(session._connection,
                "SELECT revision FROM oracle_storage_changes WHERE singleton=1 FOR UPDATE WAIT 5")
            if value is None:
                raise TransactionScopeError("Prompt change clock is unavailable.")
        self.components, clock = read_serialized_clock(session, dialect=dialect, scope=self.scope)
        self.before = _prompt_clock(clock, dialect)
        self.last = self._witness()

    def _witness(self):
        self.transactions.require_active(self.scope)
        witness = (self.transactions.mutation_witness() if self.dialect == "sqlite"
                   else self.transactions._callback_witness())
        if witness is None:
            raise TransactionScopeError("Prompt writer lost its native witness.")
        return witness

    def unchanged(self):
        if self.depth or self._witness() != self.last:
            self.safe = False
        return self.safe

    def enter(self, preserved):
        if not self.depth:
            self.safe = self.unchanged() and preserved
        self.depth += 1

    def leave(self):
        self.depth -= 1
        if not self.depth:
            self.last = self._witness()

    def finish(self):
        from branespace.data_layer.transactions.query_parts import statement
        preserved = self.unchanged()
        initial = self._witness()
        sql, parameters = statement((self.components.clock.parts(),), dialect=self.dialect, maximum_rows=1)
        clock = self.components.clock.decode(self.components.read(self.session._connection, sql, parameters))
        if self._witness() != initial:
            preserved = False
        return self.before, _prompt_clock(clock, self.dialect), preserved

    def event_preserves_history(self, event_type, source, payload):
        from branespace.kernel.domain.agents.sessions.session_turns import (
            AGENT_SESSION_TURN_CONTEXT_SELECTED_EVENT_TYPE,
            AGENT_SESSION_TURN_EVENT_SOURCE,
            AgentSessionTurnState,
        )
        from branespace.kernel.domain.governance.scoped_permissions import (
            SCOPED_PERMISSION_GRANTED_EVENT_TYPE,
            SCOPED_PERMISSION_REVOKED_EVENT_TYPE,
        )
        from branespace.kernel.domain.tools.agent.authority.initial_consent import (
            FUNCTION_TOOL_TURN_RUN_BOUND_EVENT_TYPE,
        )
        if event_type in {SCOPED_PERMISSION_GRANTED_EVENT_TYPE, SCOPED_PERMISSION_REVOKED_EVENT_TYPE}:
            return True  # Direct grants are still read fresh at every exit.
        if source != AGENT_SESSION_TURN_EVENT_SOURCE:
            return False
        if event_type == AGENT_SESSION_TURN_CONTEXT_SELECTED_EVENT_TYPE:
            return True
        if event_type == FUNCTION_TOOL_TURN_RUN_BOUND_EVENT_TYPE:
            from branespace.data_layer.agent_custody.turns.function_reads import read_function_turn
            payload = json.loads(payload) if type(payload) is str else payload
            facts = read_function_turn(self.session._connection, dialect=self.dialect,
                                       turn_id=payload["turn_id"])
            # A nonterminal turn is absent from every eligible history. Verify
            # canonical lifecycle, rather than trusting its mutable projection.
            return facts is not None and facts.turn.state is AgentSessionTurnState.RUNNING
        return False


@contextmanager
def prompt_history_command(store, *, preserved):
    """Track a fixed adapter fragment after all caller values were captured.

    This does not acknowledge a phase write or replace any native guard. The
    original command still owns those checks; this records only invalidation.
    """
    transactions = getattr(store, "_transactions", None)
    tracked = getattr(transactions, "_prompt_write_interval", None)
    if tracked is None or tracked.depth:
        yield
        return
    tracked.enter(preserved)
    try:
        yield
    except BaseException:
        tracked.safe = False
        raise
    finally:
        tracked.leave()


def observe_core_writer_reads(session, *, scope, dialect):
    """Equality evidence for one pure read interval in an existing writer.

    The caller separately brackets the entire loop with its original native
    checkpoint. This method neither acknowledges a write nor changes isolation.
    """
    transactions, connection = session.transactions, session._connection
    history, revision = session._expected_history, session._expected_revision
    history_pin = history
    phase = transactions._storage_phase
    if history is None and phase is not None:
        from branespace.data_layer.transactions.admission import CurrentStorageObservation
        from branespace.data_layer.transactions.phase import StorageObservationPhase

        # A captured revision already admitted this exact writer and history.
        # An optional caller history pin need not duplicate that admission.
        if (type(phase) is not StorageObservationPhase
                or phase.session is not session or phase.scope is not scope
                or type(phase.observation) is not CurrentStorageObservation):
            raise TransactionScopeError("Core writer reads require their original admission.")
        history = phase.observation.history
    if (
        type(history) is not CoreHistoryAdmission
        or type(revision) is not CoreStorageRevision
        or revision.identity != history.identity
        or scope is None or transactions._scope is not scope
        or transactions._connection is not connection
    ):
        raise TransactionScopeError("Core writer reads require their original selected writer.")
    initial, admission = _admitted_original_phase(session, scope, phase, history, revision)
    original = transactions.phase_checkpoint(scope)
    if phase is not None and original != initial:
        raise TransactionScopeError("Core writer reads require their unchanged initial admission.")
    thread = get_ident()
    native_components = getattr(session, "_fact_components", None)
    identity = getattr(session, "_expected_identity", None)
    store_id = getattr(session, "_expected_store_id", None)
    session.require_participants(scope)
    if dialect == "mysql":
        _require_repeatable_writer(transactions, scope)
    components, clock = read_serialized_clock(session, dialect=dialect, scope=scope)
    if clock is None:
        raise TransactionScopeError("Core writer read committed-change evidence is unavailable.")
    session.require_participants(scope)
    if (
        session.transactions is not transactions or session._connection is not connection
        or transactions._connection is not connection or transactions._scope is not scope
        or transactions._storage_phase is not phase or get_ident() != thread
        or session._expected_history is not history_pin or session._expected_revision is not revision
        or getattr(session, "_expected_identity", None) is not identity
        or getattr(session, "_expected_store_id", None) is not store_id
        or getattr(session, "_fact_components", None) is not native_components
    ):
        raise TransactionScopeError("Core writer read observation changed its selected owner.")
    if phase is not None and (
        phase._initial is not initial or phase.observation is not admission
    ):
        raise TransactionScopeError("Core writer read observation changed its original admission.")
    _admitted_original_phase(session, scope, phase, history, revision)
    transactions.require_phase_unchanged(scope, original)
    # Equality is deliberately local to this exact live writer and pin objects.
    # The opaque digest contains no reusable permission or callback authority.
    encoded = json.dumps({
        "domain": "core_writer_reads.fixed_core.v1",
        "history": asdict(history), "revision": asdict(revision),
        "manifest": asdict(components.manifest), "clock": clock,
        "owner": (id(session), id(connection), id(transactions), id(scope),
                  id(history), id(revision), id(phase), id(initial), id(admission), thread),
    }, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()
    return CoreWriterReadObservation(history, revision, sha256(encoded).hexdigest())


def _admitted_original_phase(session, scope, phase, history, revision):
    """Validate local admission pins; the owner acquires the native witness."""
    if phase is None:
        return None, None
    from branespace.data_layer.transactions.admission import CurrentStorageObservation
    from branespace.data_layer.transactions.phase import StorageObservationPhase

    if (
        type(phase) is not StorageObservationPhase
        or phase.session is not session or phase.scope is not scope
        or type(phase.observation) is not CurrentStorageObservation
        or phase.observation.history != history or phase.observation.revision != revision
        or phase._accepted != phase._initial
    ):
        raise TransactionScopeError("Core reads require their unchanged initial admission.")
    phase.require_scope(scope)
    return phase._initial, phase.observation


def _require_repeatable_writer(transactions, scope):
    from branespace.data_layer.mysql.transactions.observations import NativeObservation

    initial, current = scope.native_observation, transactions._require_native_writer()
    if (
        type(initial) is not NativeObservation or type(current) is not NativeObservation
        or initial.readonly or current.readonly
        or initial.isolation != "REPEATABLE-READ" or current.isolation != initial.isolation
        or current.identity != initial.identity or current.context != initial.context
    ):
        raise TransactionScopeError("Core writer reads require the original MySQL repeatable read.")
    # The outer rollback-sensitive checkpoint includes SET/role counters. A
    # later isolation change, including restoration, cannot pass that checkpoint.
