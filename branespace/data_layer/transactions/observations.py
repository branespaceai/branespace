"""Bounded reuse of pure records inside one unchanged, owned transaction.

The adapter supplies a live witness on *every* access. None means no reuse.
Witnesses must change at each transaction boundary and become unavailable after
any write (including a write rolled back to a savepoint). No result survives a
transaction or substitutes for currentness, permission or effect admission.

Serialized writer clock observations below acquire equality evidence without
retaining records; their callers keep the original native mutation checkpoint.
"""

import json
from contextlib import ExitStack, contextmanager
from dataclasses import asdict, fields, is_dataclass
from hashlib import sha256
from importlib import import_module
from threading import get_ident
from types import FunctionType

from branespace.data_layer.transactions.fact_retention import (
    ContentDecodeMemo as ContentDecodeMemo,
)
from branespace.data_layer.transactions.fact_retention import (
    TransactionObservations as TransactionObservations,
)
from branespace.data_layer.transactions.fact_retention import (
    UnretainedObservation as UnretainedObservation,
)
from branespace.data_layer.transactions.fact_retention import (
    _observed_prompt_versions,
    _prompt_clock,
)
from branespace.data_layer.transactions.fact_retention import (
    detached as detached,
)
from branespace.data_layer.transactions.fact_retention import (
    retained_size as retained_size,
)
from branespace.kernel.domain.substrate.json_values import (
    to_json_compatible,
)
from branespace.kernel.domain.substrate.storage import CoreHistoryAdmission, CoreStorageRevision
from branespace.kernel.ports.substrate.transactions import (
    CorePromptReadObservation,
    CoreWriterReadObservation,
    TransactionScopeError,
)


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

    phase = (
        closed_read_phase(provider, expected_history=expected_history)
        if single_statement
        else provider.phase_session(readonly=True, expected_history=expected_history)
    )
    with phase as owner:
        session, proof = owner._session, owner._session._idle_proof
        owner._entered = owner._used = True
        try:
            if proof is not None:
                proof.begin_snapshot()
            session._require_read_participants()
            if dialect in ("mysql", "oracle", "sqlserver"):
                native = import_module(f"branespace.data_layer.{dialect}.transactions.fixed_reads")
                boundary = native.read_boundary(
                    session,
                    **(
                        {"namespace": provider.destination.namespace} if dialect == "oracle" else {}
                    ),
                )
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
    if (
        components.dialect in ("mysql", "oracle", "sqlserver")
        and session.transactions._structural_profile_owner is not None
    ):
        native = import_module(
            f"branespace.data_layer.{components.dialect}.transactions.fixed_reads"
        )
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
    eligible = owner._structural_profile == key or components.clock.eligible(
        transactions._connection
    )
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
            owner._closed
            or not owner._entered
            or not owner._used
            or owner._thread != thread
            or get_ident() != thread
            or owner._session is not session
            or session.transactions is not transactions
            or session._connection is not connection
            or transactions._connection is not connection
            or transactions._scope is not None
            or transactions._storage_phase is not phase
            or transactions._read_token is not token
            or session._expected_history != history
            or session._expected_revision != revision
            or transactions._uncertain
            or getattr(transactions, "_observation_retired", False)
            or getattr(transactions, "_read_retired", False)
        ):
            raise TransactionScopeError("Fixed facts lost their original read owner.")
        return True

    def borrowed_witness():
        active()
        return initial

    try:
        phase = StorageObservationPhase(
            session=session,
            scope=None,
            observation=observation,
            observe=borrowed_witness,
            active=active,
            _acquired_witness=initial,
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
        _FixedReadEntry,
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
            initial = None
            if type(witness) is _FixedReadEntry:
                witness, initial = witness.for_phase(transactions, components, callback=reuse)
            value = retained(observation, clock)
            if value is not None:
                yield observation.history, clock, value
            else:
                with _currentness_fact_phase(owner, observation, witness=witness, initial=initial):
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
        with _currentness_fact_phase(
            owner, observation, witness=transactions._observation_witness, initial=initial
        ):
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
    components = (
        installed_fact_components(dialect)
        if selected is None
        else selected.fact_retention.components(dialect, lambda: installed_fact_components(dialect))
    )
    with closed_read_phase(provider, expected_history=history) as owner:
        if (
            type(owner) is not DeferredStorageSession
            or owner._closed
            or owner._entered
            or owner._used
            or owner._refresh_only
            or owner._source_only
            or owner._resource_only
            or owner._thread != get_ident()
        ):
            raise TransactionScopeError("Fixed facts require a fresh native owner.")
        session, proof = owner._session, owner._session._idle_proof
        if (
            session.transactions._storage_phase is not None
            or session.transactions._scope is not None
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


def graph_reader_implementations(*classes):
    """Pin the concrete native replay methods at adapter import, before use."""
    return tuple(
        (
            cls,
            tuple(
                (name, value)
                for name, value in vars(cls).items()
                if type(value) in (FunctionType, staticmethod, classmethod)
            ),
        )
        for cls in classes
    )


def native_readers_match(owners, implementations, connection):
    """Keep substituted native readers on their ordinary dispatch path."""
    for owner, (cls, methods) in zip(owners, implementations, strict=True):
        if type(owner) is not cls:
            return False
        attributes = vars(owner)
        native = attributes.get("_connection", attributes.get("_db"))
        if native is not connection:
            return False
        if (
            type(cls) is type
            and cls.__getattribute__ is object.__getattribute__
            and getattr(cls, "__getattr__", None) is None
        ):
            members = vars(cls)
            for name, original in methods:
                if name in attributes:
                    return False
                value = members.get(name)
                if value is None and name not in members:
                    value = next(
                        (vars(base)[name] for base in cls.__mro__[1:] if name in vars(base)), None
                    )
                if value is not original:
                    return False
            continue
        for name, original in methods:
            actual = getattr(owner, name)
            expected = original if type(original) is FunctionType else original.__func__
            if (
                getattr(actual, "__func__", actual) is not expected
                or type(original) is FunctionType
                and getattr(actual, "__self__", None) is not owner
                or type(original) is classmethod
                and getattr(actual, "__self__", None) is not cls
            ):
                return False
    return True


def fixed_writer_reads_excluded(session):
    """Identify existing all-writer exclusion; the caller still checks native custody."""
    from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork

    transactions, connection = session.transactions, session._connection
    scope = transactions._scope
    if scope is None or transactions._connection is not connection:
        return False
    if type(transactions) is SQLiteUnitOfWork:
        transactions.require_active(scope)
        return True  # This owner always enters with BEGIN IMMEDIATE.
    if type(transactions).__module__ != "branespace.data_layer.oracle.transactions.unit_of_work":
        return False
    from branespace.data_layer.oracle.transactions.unit_of_work import OracleUnitOfWork

    tracked = getattr(transactions, "_prompt_write_interval", None)
    if (
        type(transactions) is not OracleUnitOfWork
        or type(tracked) is not _PromptWriteInterval
        or tracked.session is not session
        or tracked.transactions is not transactions
        or tracked.scope is not scope
        or tracked.dialect != "oracle"
    ):
        return False
    transactions.require_active(scope)
    return True  # The complete interval constructor already locked the protected clock.


def same_graph_participants(store, registered, implementations):
    """Compare original native readers and all of their per-instance inputs."""
    if registered is store:
        return True
    fields = ("_events", "_branes", "_relations")
    if registered is None or len(implementations) != 4:
        return False
    left = (store, *(getattr(store, name) for name in fields))
    right = (registered, *(getattr(registered, name) for name in fields))
    if not native_readers_match(
        left, implementations, store._connection
    ) or not native_readers_match(right, implementations, store._connection):
        return False
    for index, (actual, expected) in enumerate(zip(left, right, strict=True)):
        values, other = vars(actual), vars(expected)
        if values.keys() != other.keys() or any(
            value is not other[key] for key, value in values.items() if index or key not in fields
        ):
            return False
    return True


def read_graph_observation(
    store, key, read, *, participant, implementations, retain_writer=True, additional_readers=()
):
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
    registered = None if participant is None else phase.graph_participant(participant)
    owners = (store, store._events, store._branes, store._relations, *additional_readers)
    if not native_readers_match(owners, implementations, store._connection):
        return read()
    if (
        any(
            getattr(reader, "_transactions", None) is not None
            and reader._transactions is not transactions
            for reader in owners
        )
        or phase.session.transactions is not transactions
        or phase.session._connection is not store._connection
    ):
        raise TransactionScopeError("Graph facts belong to another native owner.")
    phase.require_scope(phase.scope)
    if participant is not None and registered is not store:
        # A reconstructed reader can share the phase's record only if all its
        # native inputs match and this snapshot excludes intervening writers.
        registered_readers = (
            registered,
            registered._events,
            registered._branes,
            registered._relations,
        )
        if (
            not native_readers_match(registered_readers, implementations[:4], store._connection)
            or registered._transactions is not transactions
            or any(
                getattr(reader, "_transactions", None) is not None
                and reader._transactions is not transactions
                for reader in registered_readers
            )
        ):
            raise TransactionScopeError("Nested graph reader lost its registered native owner.")
        if (
            additional_readers
            or phase.scope is not None
            and not fixed_writer_reads_excluded(phase.session)
            or not same_graph_participants(store, registered, implementations)
        ):
            return read()
    if phase.scope is not None and not retain_writer:
        return read()
    from .admission_rows import phase_record_observations

    records = phase_record_observations(phase)

    # Factory-created registration readers have no retained session attribute.
    # Their pinned native implementations and exact connection/transaction owner
    # establish the same phase; callbacks only run on their uncached write paths.
    def acquire():
        from branespace.data_layer.agent_custody.graph_sets.observations import fixed_graph_reads

        with fixed_graph_reads(phase.session):
            return read()

    return (
        acquire() if records is None else records.read((participant or type(store), key), acquire)
    )


def _fact_value(value):
    if is_dataclass(value) and not isinstance(value, type):
        return {
            "record": type(value).__module__ + "." + type(value).__qualname__,
            "fields": {
                field.name: _fact_value(getattr(value, field.name)) for field in fields(value)
            },
        }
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


def read_serialized_clock(session, *, dialect, scope, checkpoint=None):
    """Acquire fixed-Core equality evidence inside the caller's guarded writer.

    Writer eligibility is independent of readonly profile evidence. This does
    not acknowledge writes or refresh an existing native snapshot. The caller
    brackets acquisition with its original native checkpoint; an exact supplied
    cut may share its decoded clock while all other writers remain excluded.
    """
    from branespace.data_layer.transactions.admission_rows import writer_clock_observation
    from branespace.data_layer.transactions.query_parts import statement
    from branespace.kernel.ports.substrate.transactions import TransactionScopeError

    transactions = session.transactions
    components = clock_components(session, dialect=dialect)
    current = writer_clock_observation(session, scope, components, checkpoint)
    retained = None if current is None else getattr(current[0], "_serialized_clock", None)
    if retained is not None and retained[0] == current[1]:
        return components, retained[1]
    if dialect == "mysql":
        eligible = transactions._writer_mutation_profile(scope.native_observation) is not None
    elif dialect in {"sqlserver", "oracle"}:
        eligible = transactions._writer_change_tracking()
    elif dialect in {"sqlite", "postgresql"}:
        # Their exact admitted schema includes the fixed-Core trigger inventory
        # and protected runtime privilege profile.
        eligible = True
    else:
        eligible = False
    if not eligible:
        raise TransactionScopeError("Serialized Core committed-change profile is unavailable.")
    tracked = getattr(transactions, "_prompt_write_interval", None)
    tracked = (
        tracked
        if (
            type(tracked) is _PromptWriteInterval
            and tracked.session is session
            and tracked.scope is scope
            and tracked.dialect == dialect
            and not tracked.depth
        )
        else None
    )
    if tracked is not None:
        tracked.unchanged()
    clock = (
        tracked._counter_value
        if current is not None
        and tracked is not None
        and tracked.safe
        and tracked._counter_segment in (None, current[1])
        else None
    )
    if clock is None and current is not None:
        from .admission_rows import initial_writer_admission

        phase = current[0]
        entry = phase._entry_visit
        if (
            entry is phase.observation
            and entry.visit_clock is not None
            and entry.visit_clock[0] == components.clock
            and not phase._write_epoch
            and initial_writer_admission(phase) is entry
        ):
            clock = entry.visit_clock[1]
    if clock is None:
        sql, parameters = statement((components.clock.parts(),), dialect=dialect, maximum_rows=1)
        clock = components.clock.decode(components.read(session._connection, sql, parameters))
    if current is not None:
        current[0]._serialized_clock = current[1], clock
        if tracked is not None and tracked.safe:
            tracked._counter_value, tracked._counter_segment = clock, current[1]
    return components, clock


def observe_prompt_reads(session, *, dialect, dependency=None):
    """Read complete change evidence under this phase's original native guard.

    No native witness survives this call. Local generations conservatively end
    reuse on every writer transition, including rollback. An adapter without a
    selected physical owner or protected clock keeps its ordinary fresh path.
    """
    return _acquire_prompt_observations(session, dialect=dialect, dependencies=(dependency,)).get(
        dependency
    )


_PROMPT_READ_IMPLEMENTATION = observe_prompt_reads


def observe_prompt_read_set(session, *, dialect, dependencies, original):
    """Acquire adjacent domain proofs together, without retaining a native witness.

    Only the original adapter observer can combine its acquisition. A supplied
    observer keeps its ordinary dispatch for each requested dependency.
    """
    from .connections import _prompt_dependencies

    dependencies = tuple(sorted(_prompt_dependencies(dependencies)))
    observer = session.observe_prompt_reads
    if (
        getattr(observer, "__self__", None) is not session
        or getattr(observer, "__func__", None) is not original
        or observe_prompt_reads is not _PROMPT_READ_IMPLEMENTATION
    ):
        return {dependency: observer(dependency=dependency) for dependency in dependencies}
    return _acquire_prompt_observations(session, dialect=dialect, dependencies=dependencies)


_PROMPT_READ_SET_IMPLEMENTATION = observe_prompt_read_set


def _acquire_prompt_observations(session, *, dialect, dependencies):
    from branespace.data_layer.transactions.canonical_commands import FixedPromptObservation
    from branespace.data_layer.transactions.connections import PROMPT_DEPENDENCIES
    from branespace.data_layer.transactions.fact_readers import read_committed_revision

    transactions = session.transactions
    loan = getattr(transactions._storage_phase, "_prompt_observation_loan", None)
    if type(loan) is FixedPromptObservation:
        return (
            {dependency: loan.proof(dependency) for dependency in dependencies}
            if loan.phase.session is session
            else {}
        )
    connection = session._connection
    lease = getattr(connection, "_lease", None)
    changes = (
        getattr(transactions, "_local_changes", None) if lease is None else lease._owner.changes
    )
    history = session.admitted_history
    if history is None:
        from .phase import observed_current_history

        history = observed_current_history(session.history, scope=transactions._scope)
    revision = session._expected_revision
    if (
        changes is None
        or type(revision) is not CoreStorageRevision
        or type(history) is not CoreHistoryAdmission
    ):
        return {}
    local = changes.prompt_generation
    scope = transactions._scope
    if any(
        dependency is not None and dependency not in PROMPT_DEPENDENCIES
        for dependency in dependencies
    ):
        raise ValueError("Prompt read dependency is unavailable.")
    session.require_coherent_read()
    tracked = getattr(transactions, "_prompt_write_interval", None)
    # Oracle acquires its clock lock only at writer entry: SELECT FOR UPDATE
    # advances STEP_ID and cannot first occur inside a guarded read callback.
    # A late first read keeps conservative clock equality until the next writer.
    if (
        scope is not None
        and any(dependency is not None for dependency in dependencies)
        and dialect == "sqlite"
        and tracked is None
        and getattr(transactions, "_prompt_writer_token", None) is not None
    ):
        tracked = _PromptWriteInterval(session, dialect)
        transactions._prompt_write_interval = tracked
    if scope is None:
        clock = read_committed_revision(session, dialect=dialect)
    else:
        phase = transactions._storage_phase
        from .phase import StorageObservationPhase

        checkpoint = (
            phase.read_checkpoint(scope)
            if type(phase) is StorageObservationPhase
            else transactions.phase_checkpoint(scope)
        )
        if (
            dialect == "oracle"
            and None not in dependencies
            and type(tracked) is _PromptWriteInterval
        ):
            from branespace.data_layer.oracle.transactions.prompt_clock import entry_prompt_versions

            versions = entry_prompt_versions(session, phase, tracked, changes, dependencies)
            if versions is not None:
                return _observed_prompt_versions(history, revision, changes, local, versions)
        if (
            type(tracked) is _PromptWriteInterval
            and type(phase) is StorageObservationPhase
            and tracked.session is session
            and tracked.transactions is transactions
            and tracked.scope is scope
            and tracked.dialect == dialect
            and tracked.components is clock_components(session, dialect=dialect)
            and not tracked.depth
            and tracked.safe
            and tracked._counter_value is None
            and all(key in tracked.preserved for key in dependencies)
            and fixed_writer_reads_excluded(session)
            and tracked.unchanged()
        ):
            # The writer already holds the protected clock. Every intervening
            # command preserved these named domains. Its exact *new* counter
            # is still required at settlement and for arbitrary dependencies.
            versions = changes.preserved_prompt_versions(
                getattr(transactions, "_prompt_writer_token", None), tracked.before, dependencies
            )
            if versions is not None:
                phase.require_read_unchanged(scope, checkpoint)
                return _observed_prompt_versions(history, revision, changes, local, versions)
        _, clock = read_serialized_clock(
            session, dialect=dialect, scope=scope, checkpoint=checkpoint
        )
        if type(phase) is StorageObservationPhase:
            phase.require_read_unchanged(scope, checkpoint)
        else:
            transactions.require_phase_unchanged(scope, checkpoint)
    if clock is None or changes.prompt_generation != local:
        return {}
    if dependencies == (None,):
        return {None: prompt_database_observation(history, revision, clock, changes, local)}
    if tracked is None:
        interval = None
    else:
        # The protected clock and its preserved dependencies share one exact
        # segment. Explicit callbacks and writes retire that segment together.
        phase = transactions._storage_phase
        segment = tracked._counter_segment
        same = (
            segment is not None
            and segment[0] is session
            and segment[2] is transactions
            and segment[3] is scope
            and segment[4] == phase.clock_segment()
        )
        interval = (
            tracked.before,
            (tracked.preserved if same and tracked.safe else tracked.unchanged()),
        )
    if tracked is not None and not tracked.safe:
        return {}
    observations = {}
    for dependency in dependencies:
        version = changes.prompt_dependency_version(
            _prompt_clock(clock, dialect),
            dependency,
            writer=getattr(transactions, "_prompt_writer_token", None),
            interval=interval,
        )
        if version is not None:
            observations[dependency] = CorePromptReadObservation(
                history, revision, sha256(dependency.encode()).hexdigest(), changes, version
            )
    return observations if changes.prompt_generation == local else {}


def prompt_database_observation(history, revision, clock, changes, local):
    """Name the entire committed database cut, including the local rollback generation."""
    encoded = json.dumps(clock, ensure_ascii=True, separators=(",", ":"), allow_nan=False).encode()
    return CorePromptReadObservation(history, revision, sha256(encoded).hexdigest(), changes, local)


def observe_closed_prompt_reads(session, *, dialect, observation, clock, dependency):
    """Name a same-result clock already decoded by a fixed private reader.

    The caller keeps its native boundary and cleanup, and supplies admission and
    clock from the same current query. This adds no read or authority.
    A guarded initial acquisition may prepare a private candidate before its
    phase is installed; publication still waits for that owner's full exit.
    Other sessions use observe_prompt_reads and its original snapshot guard.
    """
    from .connections import PROMPT_DEPENDENCIES
    from .phase import StorageObservationPhase, require_observation

    if (
        dialect not in {"sqlite", "postgresql", "oracle", "mysql", "sqlserver"}
        or dependency not in PROMPT_DEPENDENCIES
    ):
        raise TransactionScopeError("Fixed prompt observation is unavailable.")
    transactions = session.transactions
    acquiring = getattr(transactions, "_read_acquisition", None)
    if acquiring is not None:
        if (
            type(acquiring) is not StorageObservationPhase
            or acquiring.session is not session
            or acquiring.scope is not None
            or transactions._scope is not None
            or transactions._storage_phase is not None
            or transactions._connection is not session._connection
        ):
            raise TransactionScopeError("Prompt observation lost its initial acquisition owner.")
        acquiring.require_scope(None)
        acquiring.require_unchanged(None, acquiring._initial)
    else:
        if dialect not in {"sqlite", "postgresql"}:
            return None
        native = import_module(f"branespace.data_layer.{dialect}.transactions.fixed_reads")
        native.require_statement_context(session)
    history, revision = session._expected_history, session._expected_revision
    if type(revision) is not CoreStorageRevision:
        return None
    require_observation(observation, identity=revision.identity, revision=revision, history=history)
    history = observation.history
    lease = getattr(session._connection, "_lease", None)
    changes = (
        getattr(session.transactions, "_local_changes", None)
        if lease is None
        else lease._owner.changes
    )
    if changes is None or clock is None:
        return None
    version = changes.prompt_dependency_version(_prompt_clock(clock, dialect), dependency)
    if version is None:
        return None
    return CorePromptReadObservation(
        history, revision, sha256(dependency.encode()).hexdigest(), changes, version
    )


class _PromptWriteInterval:
    """Account for an exact local writer's classified dependency-independent commands.

    SQLite already holds BEGIN IMMEDIATE. Oracle additionally locks the
    protected clock: even a raw writer outside Core cannot enter this interval.
    Unknown commands or native mutations lose preservation. No facts are kept.
    Other adapters keep conservative clock equality; no privilege is expanded.
    """

    def __init__(self, session, dialect, *, entry_clock=None):
        from .connections import PROMPT_DEPENDENCIES

        self.session, self.dialect = session, dialect
        self.transactions, self.scope = session.transactions, session.transactions._scope
        self.depth, self.safe = 0, True
        self.preserved = PROMPT_DEPENDENCIES
        self.fragments = []
        if dialect == "oracle":
            from branespace.data_layer.oracle.database.statements import row

            if not self.transactions._writer_change_tracking():
                raise TransactionScopeError("Prompt change clock structure is unavailable.")
            self.components = clock_components(session, dialect=dialect)
            value = row(
                session._connection,
                "SELECT revision AS committed_change_revision,ORA_ROWSCN AS committed_change_commit_scn,"
                "SYS_CONTEXT('USERENV','CURRENT_SCHEMA') AS committed_change_namespace "
                "FROM oracle_storage_changes WHERE singleton=1 FOR UPDATE WAIT 5",
            )
            if value is None:
                raise TransactionScopeError("Prompt change clock is unavailable.")
            clock = self.components.clock.decode(
                (dict(value, record_role="committed_change", record_key="1", record_position=None),)
            )
        elif entry_clock is not None and dialect == "sqlite":
            self.components = clock_components(session, dialect=dialect)
            if entry_clock != self.components.clock:
                raise TransactionScopeError("Prompt entry clock belongs to another adapter.")
            clock = None
        else:
            from .phase import StorageObservationPhase

            phase = self.transactions._storage_phase
            # A late first observer can use the clock the native writer already
            # read at admission. Dirty and substituted phases retain their normal read.
            checkpoint = (
                phase.read_checkpoint(self.scope)
                if dialect == "sqlite"
                and type(phase) is StorageObservationPhase
                and phase._entry_visit is phase.observation
                and self.transactions._phase_guard is not None
                else None
            )
            self.components, clock = read_serialized_clock(
                session,
                dialect=dialect,
                scope=self.scope,
                checkpoint=checkpoint,
            )
            if checkpoint is not None:
                phase.require_read_unchanged(self.scope, checkpoint)
        self._counter_value, self._counter_segment = clock, None
        self.before = None if clock is None else _prompt_clock(clock, dialect)
        self.entry_pending = clock is None
        self.last = self._witness()

    def accept_admission_clock(self, observed):
        """The original admission SELECT also read the clock under writer exclusion."""
        if (
            observed is None
            or observed[0] != self.components.clock
            or self.depth
            or self.transactions._prompt_write_interval is not self
            or not self.safe
            or self.last != self._witness()
        ):
            return
        clock = observed[1]
        if self.entry_pending:
            self.before = _prompt_clock(clock, self.dialect)
            self.entry_pending = False
        self._counter_value, self._counter_segment = clock, None

    def _witness(self):
        self.transactions.require_active(self.scope)
        witness = (
            self.transactions.mutation_witness()
            if self.dialect == "sqlite"
            else self.transactions._callback_witness()
        )
        if witness is None:
            raise TransactionScopeError("Prompt writer lost its native witness.")
        return witness

    def unchanged(self, *, _checked=None):
        if self.depth or (self._witness() if _checked is None else _checked) != self.last:
            self.safe = False
        return self.preserved if self.safe else frozenset()

    def enter(self, preserved, *, fragments=(), _checked=None):
        from .connections import _prompt_dependencies

        fragments = tuple(fragments)
        if self.entry_pending:
            # A substituted entry could not supply the pre-write clock. This
            # writer may finish normally but cannot preserve a dependency.
            self.safe = False
            self.entry_pending = False
        self._counter_value = self._counter_segment = None
        if len(fragments) > 8 or any(
            getattr(item, "_transactions", None) is not self.transactions
            or getattr(item, "_connection", None) is not self.session._connection
            for item in fragments
        ):
            self.safe = False
            raise TransactionScopeError("Prompt command fragment belongs to another writer.")
        if not self.depth:
            self.preserved = self.unchanged(_checked=_checked)
        self.preserved &= _prompt_dependencies(preserved)
        self.fragments.append(fragments)
        self.depth += 1

    def command_domains(self, store, preserved):
        return (
            self.preserved
            if not preserved and any(store is item for group in self.fragments for item in group)
            else preserved
        )

    def leave(self):
        self.fragments.pop()
        self.depth -= 1
        if not self.depth:
            self.last = self._witness()
            return self.last
        return None

    def finish(self, *, _sealed=None):
        from .canonical_commands import finish_prompt_write_interval

        return finish_prompt_write_interval(self, sealed=_sealed)


_PROMPT_INTERVAL_HANDOFF_METHODS = tuple(
    (name, getattr(_PromptWriteInterval, name))
    for name in (
        "enter",
        "leave",
        "unchanged",
        "_witness",
        "accept_admission_clock",
        "command_domains",
        "finish",
    )
)


def prompt_history_command(store, *, preserved, prompt_unchanged=()):
    return prompt_domain_command(
        getattr(store, "_transactions", None),
        preserved=(frozenset(prompt_unchanged) | ({"history"} if preserved else set())),
    )


@contextmanager
def prompt_domain_command(transactions, *, preserved, fragments=()):
    """Track a fixed adapter fragment after all caller values were captured.

    This does not acknowledge a phase write or replace any native guard. The
    original command still owns those checks; this records only invalidation.
    """
    from .admission_rows import invalidate_phase_records

    invalidate_phase_records(transactions)
    tracked = getattr(transactions, "_prompt_write_interval", None)
    if tracked is not None:
        tracked.enter(preserved, fragments=fragments)
    try:
        yield
    except BaseException:
        if tracked is not None:
            tracked.safe = False
        raise
    finally:
        invalidate_phase_records(transactions)
        if tracked is not None:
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
        if (
            type(phase) is not StorageObservationPhase
            or phase.session is not session
            or phase.scope is not scope
            or type(phase.observation) is not CurrentStorageObservation
        ):
            raise TransactionScopeError("Core writer reads require their original admission.")
        history = phase.observation.history
    if (
        type(history) is not CoreHistoryAdmission
        or type(revision) is not CoreStorageRevision
        or revision.identity != history.identity
        or scope is None
        or transactions._scope is not scope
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
    key = (
        *map(
            id,
            (
                session,
                connection,
                transactions,
                scope,
                history_pin,
                revision,
                phase,
                initial,
                admission,
                native_components,
                identity,
                store_id,
            ),
        ),
        thread,
    )
    reusable = phase is not None and fixed_writer_reads_excluded(session)
    retained = getattr(phase, "_writer_read_proof", None) if reusable else None
    proof = retained[1] if retained is not None and retained[0] == key else None
    if proof is None:
        components, clock = read_serialized_clock(
            session, dialect=dialect, scope=scope, checkpoint=original
        )
        if clock is None:
            raise TransactionScopeError(
                "Core writer read committed-change evidence is unavailable."
            )
    elif dialect == "oracle" and not transactions._writer_change_tracking():
        # The clock is locked, but session roles/schema can change without DML.
        raise TransactionScopeError("Serialized Core committed-change profile is unavailable.")
    session.require_participants(scope)
    if (
        session.transactions is not transactions
        or session._connection is not connection
        or transactions._connection is not connection
        or transactions._scope is not scope
        or transactions._storage_phase is not phase
        or get_ident() != thread
        or session._expected_history is not history_pin
        or session._expected_revision is not revision
        or getattr(session, "_expected_identity", None) is not identity
        or getattr(session, "_expected_store_id", None) is not store_id
        or getattr(session, "_fact_components", None) is not native_components
    ):
        raise TransactionScopeError("Core writer read observation changed its selected owner.")
    if phase is not None and (phase._initial is not initial or phase.observation is not admission):
        raise TransactionScopeError("Core writer read observation changed its original admission.")
    _admitted_original_phase(session, scope, phase, history, revision)
    transactions.require_phase_unchanged(scope, original)
    if proof is not None:
        return proof
    # Equality is deliberately local to this exact live writer and pin objects.
    # The opaque digest contains no reusable permission or callback authority.
    encoded = json.dumps(
        {
            "domain": "core_writer_reads.fixed_core.v1",
            "history": asdict(history),
            "revision": asdict(revision),
            "manifest": asdict(components.manifest),
            "clock": clock,
            "owner": (
                id(session),
                id(connection),
                id(transactions),
                id(scope),
                id(history),
                id(revision),
                id(phase),
                id(initial),
                id(admission),
                thread,
            ),
        },
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    ).encode()
    proof = CoreWriterReadObservation(history, revision, sha256(encoded).hexdigest())
    if reusable:
        phase._writer_read_proof = key, proof
    return proof


def _admitted_original_phase(session, scope, phase, history, revision):
    """Validate local admission pins; the owner acquires the native witness."""
    if phase is None:
        return None, None
    from branespace.data_layer.transactions.admission import CurrentStorageObservation
    from branespace.data_layer.transactions.phase import StorageObservationPhase

    if (
        type(phase) is not StorageObservationPhase
        or phase.session is not session
        or phase.scope is not scope
        or type(phase.observation) is not CurrentStorageObservation
        or phase.observation.history != history
        or phase.observation.revision != revision
        or phase._accepted != phase._initial
    ):
        raise TransactionScopeError("Core reads require their unchanged initial admission.")
    phase.require_scope(scope)
    return phase._initial, phase.observation


def _require_repeatable_writer(transactions, scope):
    from branespace.data_layer.mysql.transactions.observations import NativeObservation

    initial, current = scope.native_observation, transactions._require_native_writer()
    if (
        type(initial) is not NativeObservation
        or type(current) is not NativeObservation
        or initial.readonly
        or current.readonly
        or initial.isolation != "REPEATABLE-READ"
        or current.isolation != initial.isolation
        or current.identity != initial.identity
        or current.context != initial.context
    ):
        raise TransactionScopeError("Core writer reads require the original MySQL repeatable read.")
    # The outer rollback-sensitive checkpoint includes SET/role counters. A
    # later isolation change, including restoration, cannot pass that checkpoint.
