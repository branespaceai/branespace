"""Acquire provider currentness inside the lifetime of one native read."""

from contextlib import ExitStack, contextmanager
from importlib import import_module
from threading import get_ident

from branespace.kernel.ports.substrate.transactions import TransactionScopeError


@contextmanager
def fixed_storage_acquisition(provider, *, dialect, expected_history=None, single_statement=False):
    """Private adapter program lifetime; never a callback or a public session port.

    Statement-only programs use the native statement cut on SQLite/PostgreSQL.
    Programs with multiple reads own one fixed snapshot through all reads. Both
    release the borrower and confirm cleanup before their caller returns facts.
    """
    from branespace.data_layer.common.transactions.fact_readers import closed_read_phase
    from branespace.data_layer.common.transactions.phase import fixed_read_boundary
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
    from branespace.data_layer.common.transactions.fact_readers import (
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
    from branespace.data_layer.common.transactions.phase import StorageObservationPhase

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
    from branespace.data_layer.common.transactions.fact_readers import (
        _clock_witness,
        _current_clock,
        _FixedReadEntry,
    )
    from branespace.data_layer.common.transactions.fact_retention import FactNamespace
    from branespace.data_layer.common.transactions.phase import fixed_read_boundary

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
    from branespace.data_layer.common.transactions.admission import read_history_pin
    from branespace.data_layer.common.transactions.fact_readers import (
        closed_read_phase,
        installed_fact_components,
    )
    from branespace.data_layer.common.transactions.phase import DeferredStorageSession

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
