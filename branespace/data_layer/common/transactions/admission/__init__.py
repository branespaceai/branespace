"""Bounded current-storage evidence and explicit native admission ownership.

Startup and recovery audit complete provider chains. An ordinary phase observes
the admitted current heads and their exact canonical witnesses; it never adopts
a history or revision and never treats this observation as effect authority.
"""

from contextlib import contextmanager
from dataclasses import dataclass
from threading import get_ident

from branespace.data_layer.common.transactions.connections.leased_handles import LeaseConnection
from branespace.kernel.domain.extensions.preparation_changes import ProfilePreparationChangeCursor
from branespace.kernel.domain.substrate.storage import (
    CoreHistoryAdmission,
    CoreStorageUnavailable,
    CoreStoreIdentity,
)
from branespace.kernel.ports.substrate.transactions import TransactionScopeError

from .evidence import (
    CurrentAdmissionEvidence as CurrentAdmissionEvidence,
)
from .evidence import (
    CurrentStorageObservation as CurrentStorageObservation,
)
from .evidence import (
    StorageReceiptEvidence as StorageReceiptEvidence,
)
from .evidence import (
    validate_current_admission as validate_current_admission,
)


def read_history_pin(configured, requested):
    """Add an owner's prior observation without relaxing configured admission.

    An unpinned provider still requires its original, unenrolled history. The
    supplied value is only an expectation; the new phase must prove it afresh.
    """
    if requested is None:
        return configured
    if type(requested) is not CoreHistoryAdmission or (
        configured is not None
        and requested != configured
        or configured is None
        and requested != CoreHistoryAdmission(requested.identity, requested.identity.history_id)
    ):
        raise CoreStorageUnavailable("The read owner cannot replace configured history.")
    return requested


def _participant_pin(session):
    return (
        session.transactions,
        session._connection,
        *(
            getattr(session, name, None)
            for name in (
                "_expected_revision",
                "_expected_history",
                "_expected_identity",
                "_expected_store_id",
            )
        ),
    )


@dataclass(frozen=True, slots=True)
class _ParticipantAdmission:
    session: object
    scope: object
    pin: tuple
    thread: int

    def require_binding(self, session, scope):
        if (
            session is not self.session
            or scope is not self.scope
            or self.thread != get_ident()
            or getattr(session, "_participant_admission", None) is not self
        ):
            raise TransactionScopeError("Participant admission belongs to another writer.")
        if _participant_pin(session) != self.pin:
            raise CoreStorageUnavailable("Writer participants changed their admitted storage.")
        session.require_participant_lifetime(scope)


@contextmanager
def participant_admission(session, scope):
    """One session owns full admission around its native transaction body.

    Only local helper custody is shared. Explicit participant validation and
    callback mutation checkpoints retain their native checks. Bare transaction
    manager callers receive no exemption from ordinary session admission.
    """
    from branespace.data_layer.common.transactions.fact_retention import initial_event_admission

    if getattr(session, "_participant_admission", None) is not None:
        raise TransactionScopeError("Participant admission already has a writer.")
    owner = _ParticipantAdmission(session, scope, _participant_pin(session), get_ident())
    # This private entry runs immediately after BEGIN, before any participant
    # body. Its existing admission may retain the committed event prefix.
    with initial_event_admission(session.transactions):
        session.require_participants(scope)
    session._participant_admission = owner
    try:
        owner.require_binding(session, scope)
        yield
        owner.require_binding(session, scope)
    finally:
        session._participant_admission = None
    session.require_participants(scope)


def require_admitted_participants(session, scope):
    """Check a helper's existing owner without rereading storage admission.

    Native transaction identity remains mandatory, including SQL Server's
    native query. This does not authorize bypassing a callback checkpoint.
    """
    owner = getattr(session, "_participant_admission", None)
    if owner is None:
        return False
    if type(owner) is not _ParticipantAdmission:
        raise TransactionScopeError("Participant admission owner is invalid.")
    owner.require_binding(session, scope)
    session.transactions.require_active_for_connection(scope, connection=session._connection)
    return True


def observed_participant_history(session, expected):
    """Use the generic writer's proved history while its exclusion is held."""
    owner = getattr(session, "_participant_admission", None)
    history = session.admitted_history
    if owner is None or history is None or expected is None:
        return None
    if type(owner) is not _ParticipantAdmission:
        raise TransactionScopeError("Participant admission owner is invalid.")
    require_admitted_participants(session, owner.scope)
    if type(expected) is not CoreHistoryAdmission or history != expected:
        raise CoreStorageUnavailable("Core history differs from its admitted history.")
    return history


def require_physical_schema(connection, observation):
    """Compare an already validated schema revision with this exact pooled transport."""
    if isinstance(connection, LeaseConnection):
        connection._require_live()
        owner = getattr(connection._lease._owner, "_physical_profile_owner", None)
        if owner is not None:
            owner.require_structure_revision(connection, observation.schema_revision)


def current_confirmation_inputs(owner, *, cursor):
    """Exact immutable coordinates for a fixed current-admission acquisition."""
    revision, history = owner._expected_revision, owner._expected_history
    identity = (
        revision.identity
        if revision is not None
        else history.identity
        if history is not None
        else None
    )
    if (
        cursor is not None
        and type(cursor) is not ProfilePreparationChangeCursor
        or identity is not None
        and identity.store_id != owner._expected_store_id
        or history is not None
        and history.identity != identity
    ):
        raise ValueError
    return dict(
        expected_store_id=owner._expected_store_id,
        expected_identity=identity,
        expected_revision=revision,
        expected_history=history,
        cursor=cursor,
    )


def require_current_confirmation(
    observation,
    *,
    expected_store_id,
    expected_identity,
    expected_revision,
    expected_history,
    cursor,
):
    """A fixed reader preserves the same release checks as a generic observation."""
    from branespace.data_layer.common.transactions.phase import require_observation

    if type(observation) is not CurrentStorageObservation:
        raise ValueError
    if expected_identity is not None:
        require_observation(
            observation,
            identity=expected_identity,
            revision=expected_revision,
            history=expected_history,
        )
    if (
        observation.history.identity.store_id != expected_store_id
        or cursor is not None
        and (
            observation.cursor.sequence < cursor.sequence
            or (observation.cursor.store_id, observation.cursor.history_id)
            != (cursor.store_id, cursor.history_id)
        )
    ):
        raise ValueError


class _CurrentPhaseReads:
    """The deferred owner's admission reader, distinct from caller callbacks."""

    __slots__ = (
        "owner",
        "writer",
        "acquired",
        "confirmed",
        "interval",
        "cursor",
        "runtime_hint",
        "profile_hint",
        "receipt",
        "reservation_time",
    )

    def __init__(
        self,
        owner,
        writer,
        *,
        cursor=None,
        runtime_hint=None,
        profile_hint=None,
        reservation_time=None,
    ):
        self.owner, self.writer = owner, writer
        self.acquired = self.confirmed = self.interval = None
        self.cursor = cursor
        self.runtime_hint = runtime_hint
        self.profile_hint = profile_hint
        self.reservation_time = reservation_time
        self.receipt = None

    def acquire(self, scope):
        self.interval = getattr(self.owner._session.transactions, "_prompt_write_interval", None)
        options = {} if self.cursor is None else {"cursor": self.cursor}
        if runtime_cursor_reader(self.owner):
            from branespace.data_layer.common.transactions.admission_rows import (
                VisitInputs,
                visit_clock_program,
            )

            session = self.owner._session
            clock = visit_clock_program(session)
            work = (
                self.writer
                and getattr(session.transactions, "_observe_work_signal", False)
                and getattr(getattr(session, "_fact_components", None), "dialect", None)
                in ("sqlite", "oracle")
            )
            runtime, profile = self.runtime_hint, self.profile_hint
            private = None
            selection = self.owner._selection_namespace
            request, worker_requested = self.owner._private_read, self.owner._worker_read
            if self.writer and (request is not None or worker_requested or selection is not None):
                from branespace.data_layer.common.transactions.observations import (
                    fixed_writer_reads_excluded,
                )

                # Without writer exclusion these readers must query current rows
                # again. Joining their pages to storage admission only adds work.
                if not fixed_writer_reads_excluded(session):
                    request = selection = None
                    worker_requested = False
            if request is not None:
                from branespace.data_layer.common.agent_custody.turns.private_visit import (
                    private_visit,
                )

                private = private_visit(session, request)
                if request.selection_history:
                    selection = request.conversation_id
            worker = None
            tool_readback = None
            if self.owner._tool_readback_id is not None:
                from branespace.data_layer.common.agent_custody.tool_invocations.readback import (
                    selected_readback,
                )

                tool_readback = selected_readback(session, *self.owner._tool_readback_id)
            if worker_requested or (
                private is not None
                and private.request.queue in ("submission", "inventory", "claim")
            ):
                from branespace.data_layer.common.agent_custody.turns.private_visit import (
                    worker_visit,
                )

                worker = worker_visit(session)
            retention = getattr(session, "_fact_retention_scope", None)
            if retention is not None and (runtime is None or profile is None):
                previous_runtime, previous_profile = retention.owner.frontier_selectors(
                    retention.namespace
                )
                runtime = runtime or previous_runtime
                profile = profile or previous_profile
            # Repeated tool stages request the same model, context and leaf grants.
            # Borrow only their small protected revision rows, in the entry statement.
            grant_heads = ()
            if (
                retention is not None
                and tool_readback is None
                and (self.runtime_hint is not None or self.profile_hint is not None)
            ):
                from branespace.data_layer.common.transactions.fact_readers import (
                    fixed_fact_program,
                )
                from branespace.data_layer.common.transactions.observations import (
                    fixed_writer_reads_excluded,
                )

                if (not self.writer or fixed_writer_reads_excluded(session)) and fixed_fact_program(
                    getattr(session, "_fact_components", None)
                ):
                    grant_heads = retention.owner.recent_grant_selectors(retention.namespace)
            options["include_visit_heads"] = (
                VisitInputs(
                    clock,
                    runtime,
                    profile_cursor=profile,
                    optional_runtime=self.runtime_hint is None,
                    optional_profile=self.profile_hint is None,
                    work_signal=work,
                    reservation_time=self.reservation_time,
                    private=private,
                    worker=worker,
                    selection_namespace=selection,
                    tool_readback=tool_readback,
                    grant_heads=grant_heads,
                )
                if (
                    work
                    or runtime is not None
                    or profile is not None
                    or self.reservation_time is not None
                    or private
                    or worker
                    or selection is not None
                    or tool_readback is not None
                )
                else clock or True
            )
        self.acquired = self.owner._acquire_current(**options)
        return self.acquired, self.acquired.history

    def _exit_program(self, *, finishing_command=False):
        from branespace.data_layer.common.transactions.admission_rows import (
            VisitInputs,
            visit_clock_program,
        )

        session = self.owner._session
        interval = getattr(session.transactions, "_prompt_write_interval", None)
        work = self.acquired is not None and self.acquired.work_signal is not None
        clock = None
        if (
            interval is not None
            and interval is self.interval
            and interval.safe
            and (not interval.depth or finishing_command)
            and (interval._counter_value is None or finishing_command)
            and runtime_cursor_reader(self.owner)
        ):
            available = visit_clock_program(session)
            if available is not None and available == interval.components.clock:
                clock = available
        return (
            VisitInputs(clock, None, heads=False, work_signal=work)
            if work or clock is not None
            else None
        )

    def confirm(self, cursor):
        if not self.writer:
            self.confirmed = self.owner._current_confirmation.observe_current(cursor=cursor)
            return self.confirmed
        session = self.owner._session
        phase = session.transactions._storage_phase
        interval = getattr(session.transactions, "_prompt_write_interval", None)
        program = self._exit_program()
        receipt, self.receipt = self.receipt, None
        if (
            receipt is not None
            and receipt[0] is phase
            and receipt[1] == program
            and runtime_cursor_reader(self.owner)
            and phase.read_checkpoint(phase.scope) == receipt[2]
        ):
            self.confirmed = receipt[3]
        else:
            self.confirmed = self.owner._acquire_current(
                **({"include_visit_heads": program} if program else {})
            )
        if interval is not None and self.confirmed.visit_clock is not None:
            interval.accept_admission_clock(self.confirmed.visit_clock)
        if (
            self.confirmed.work_signal is not None
            and phase is not None
            and phase.session is session
            and phase.scope is session.transactions._scope
        ):
            # The native exit compares this exact checkpoint. A further write,
            # rollback or lost commit acknowledgement must wake the worker.
            _, witness = phase.read_checkpoint(phase.scope)
            session.transactions._observed_work_exit = (
                phase.scope,
                session._fact_components.dialect,
                witness,
                self.confirmed.work_signal == self.acquired.work_signal,
                (
                    getattr(session, "_agent_work_selection", None),
                    self.confirmed.work_signal,
                    getattr(session, "_fact_cleanup_receipt", None),
                ),
            )
        return self.confirmed

    def __call__(self, session, scope):
        if session is not self.owner._session:
            raise TransactionScopeError("Current admission belongs to another session.")
        return self.acquire(scope)


def retained_writer_confirmation(phase, confirm):
    """The same protected writer holds the clock from entry through its native exit."""
    from branespace.data_layer.common.transactions.observations import fixed_writer_reads_excluded

    current = getattr(confirm, "__self__", None)
    if (
        type(current) is not _CurrentPhaseReads
        or getattr(confirm, "__func__", None) is not _CURRENT_CONFIRM
        or current.owner._session is not phase.session
        or not current.writer
        or phase._entry_visit is not phase.observation
        or not runtime_cursor_reader(current.owner)
    ):
        return False
    interval = getattr(phase.session.transactions, "_prompt_write_interval", None)
    if (
        current.interval is not interval
        or current.acquired is not phase.observation
        or phase._write_epoch
        or phase._accepted is not phase._initial
        or not fixed_writer_reads_excluded(phase.session)
    ):
        return False
    from branespace.data_layer.common.transactions.fact_readers import fixed_fact_program

    if not fixed_fact_program(getattr(phase.session, "_fact_components", None)):
        return False
    if (
        type(phase.session.transactions).__module__
        == "branespace.data_layer.oracle.transactions.unit_of_work"
    ):
        from branespace.data_layer.oracle.transactions.fixed_reads import fixed_current_reader

        if not fixed_current_reader(phase.session, current.owner._acquire_current):
            return False
    # No intervening command changed this segment. The caller still compares
    # the actual native transaction and step before publishing the result.
    current.confirmed = current.acquired
    return True


_CURRENT_ACQUIRE = _CurrentPhaseReads.acquire
_CURRENT_CONFIRM = _CurrentPhaseReads.confirm


def native_visit_reader(acquire, session):
    current = getattr(acquire, "__self__", None)
    return (
        type(current) is _CurrentPhaseReads
        and getattr(acquire, "__func__", None) is _CURRENT_ACQUIRE
        and current.owner._session is session
        and runtime_cursor_reader(current.owner)
    )


def native_visit_observation(acquire, session, observation):
    current = getattr(acquire, "__self__", None)
    if native_visit_reader(acquire, session) and current.acquired is observation:
        return observation
    return None


def writer_entry_records(owner, components, parts, bound):
    """Read the native admission and a fixed command's first inputs inside its original writer."""
    from branespace.data_layer.common.transactions.fact_readers import fixed_fact_program
    from branespace.data_layer.common.transactions.query_parts import admitted_records

    session = owner._session
    history = session._expected_history
    if (
        history is None
        or not runtime_cursor_reader(owner)
        or not fixed_fact_program(components)
        or session.transactions._scope is None
        or session.transactions._storage_phase is not None
    ):
        return NotImplemented
    session.transactions.require_active(session.transactions._scope)
    records = admitted_records(
        components,
        history=history,
        parts=parts,
        maximum_rows=bound + 256,
        independent_owners=True,
        read=lambda sql, args: components.read(session._connection, sql, args),
    )
    header, payload = [], []
    for row in records:
        (header if row["record_role"].startswith("storage_") else payload).append(row)
    pins = owner._acquire_current.keywords
    observed = components.storage_decode(tuple(header), **pins, cursor=None)
    require_physical_schema(session._connection, observed)
    require_observation(
        observed, identity=history.identity, revision=session._expected_revision, history=history
    )
    if len(payload) > bound:
        # Discard the whole read. The writer must reacquire admission before falling back.
        return NotImplemented
    return observed, tuple(payload)


def writer_receipt_records(phase, components, parts, maximum_rows):
    """Read the final command receipt and its native admission at one visibility cut."""
    from branespace.data_layer.common.transactions.admission_rows import (
        visit_parts,
        with_visit_heads,
    )
    from branespace.data_layer.common.transactions.fact_readers import fixed_fact_program
    from branespace.data_layer.common.transactions.observations import fixed_writer_reads_excluded
    from branespace.data_layer.common.transactions.phase import _ClosedCommandPhase
    from branespace.data_layer.common.transactions.query_parts import admitted_records

    fixed = phase if type(phase) is _ClosedCommandPhase else None
    if fixed is not None:
        fixed.require_scope(fixed.scope)
        phase = fixed.parent
    reader = getattr(phase, "_receipt_reader", None)
    if (
        type(reader) is not _CurrentPhaseReads
        or phase.scope is None
        or not reader.writer
        or phase._entry_visit is not reader.acquired
        or not runtime_cursor_reader(reader.owner)
        or not fixed_fact_program(components)
        or not fixed_writer_reads_excluded(phase.session)
    ):
        return NotImplemented
    session = phase.session
    if fixed is not None and (
        phase.session is not fixed.session
        or phase.scope is not fixed.scope
        or reader.acquired is not fixed.observation
        or session.transactions._storage_phase is not fixed
    ):
        raise TransactionScopeError("The nested command lost its enclosing writer.")
    program = reader._exit_program(finishing_command=fixed is not None)
    # For Oracle the final native step is checked at writer exit. At a nested
    # repository command its protected counter can still be pending until leave.
    # The ordinary confirmation will acquire any clock missing from this cut.
    if program:
        parts = (*parts, *visit_parts(components.dialect, program))
    revision = session._expected_revision
    # An unpinned session successfully admitted only an unanchored history at
    # entry. Bind its actual identity through this receipt and the writer exit.
    history = session._expected_history or reader.acquired.history
    pins = dict(
        expected_identity=history.identity,
        expected_revision=revision,
        expected_history=history,
        cursor=None,
    )
    if components.dialect != "sqlite":
        pins["expected_store_id"] = session._expected_store_id
    cut = phase.read_checkpoint(phase.scope) if fixed is None else (phase, fixed.witness())
    records = admitted_records(
        components,
        history=history,
        parts=parts,
        maximum_rows=maximum_rows + 256,
        read=lambda sql, args: components.read(session._connection, sql, args),
        independent_owners=True,
    )
    observed = components.storage_decode(
        tuple(row for row in records if row["record_role"].startswith("storage_")), **pins
    )
    require_physical_schema(session._connection, observed)
    if program:
        observed = with_visit_heads(observed, records, program)
    payload = tuple(
        row
        for row in records
        if not row["record_role"].startswith(("storage_", "visit_"))
        and row["record_role"] not in ("committed_change", "work_signal")
    )
    if len(payload) > maximum_rows:
        raise CoreStorageUnavailable("Command receipt exceeds its bounded row set.")
    if fixed is None:
        phase.require_read_unchanged(phase.scope, cut)
    elif fixed.witness() != cut[1]:
        raise TransactionScopeError("The fixed command changed while reading its receipt.")
    reader.receipt = phase, program, cut, observed
    return payload


def command_receipt_part(ctes, query, names, key, position, parameters):
    return (
        (*ctes, "command_receipts AS (" + query + ")"),
        (
            f"SELECT 'command_receipt' AS record_role,{key} AS record_key,"
            f"{position} AS record_position FROM command_receipts",
        ),
        tuple(f"cr.{name} AS command_{name}" for name in names),
        (
            f"LEFT JOIN command_receipts cr ON k.record_role='command_receipt' AND "
            f"cr.{key}=k.record_key AND cr.{position}=k.record_position",
        ),
        parameters,
    )


def final_command_rows(writer, *, ctes, query, names, key, position, parameters, bound):
    """Read a command's checked rows and its exit admission from the same statement."""
    from branespace.data_layer.common.transactions.fact_readers import installed_fact_components

    phase = writer.transactions._storage_phase
    from branespace.data_layer.common.transactions.phase import _ClosedCommandPhase

    receipt_phase = phase.parent if type(phase) is _ClosedCommandPhase else phase
    if getattr(receipt_phase, "_receipt_reader", None) is None:
        return NotImplemented
    part = command_receipt_part(ctes, query, names, key, position, parameters)
    records = writer_receipt_records(
        phase, installed_fact_components(writer.dialect), (part,), bound
    )
    if records is NotImplemented:
        return NotImplemented
    return [
        {name: row["command_" + name] for name in names}
        for row in sorted(records, key=lambda value: value["record_position"])
    ]


def runtime_cursor_reader(owner):
    """Recognize the native admission whose cursor checks the whole runtime suffix."""
    from functools import partial
    from importlib import import_module

    from branespace.data_layer.common.transactions.phase import DeferredStorageSession

    if type(owner) is not DeferredStorageSession:
        return False
    session = owner._session
    read = owner._acquire_current
    if type(read) is not partial:
        return False
    dialect = type(session).__module__.split(".")
    if (
        len(dialect) < 4
        or dialect[:2] != ["branespace", "data_layer"]
        or dialect[2] not in {"sqlite", "postgresql", "mysql", "oracle", "sqlserver"}
    ):
        return False
    native = import_module(f"branespace.data_layer.{dialect[2]}.runtime.history")
    args = (
        (session._connection,)
        if dialect[2] in {"sqlite", "postgresql"}
        else (session._connection, session.transactions)
    )
    revision, history = session._expected_revision, session._expected_history
    identity = getattr(session, "_expected_identity", None)
    if dialect[2] != "sqlite":
        identity = (
            revision.identity
            if revision is not None
            else history.identity
            if history is not None
            else None
        )
    pins = dict(expected_identity=identity, expected_revision=revision, expected_history=history)
    if dialect[2] != "sqlite":
        pins["expected_store_id"] = session._expected_store_id
    return (
        read.func is native._CURRENT_ADMISSION_READER
        and read.func is native.read_current_admission
        and len(read.args) == len(args)
        and all(a is b for a, b in zip(read.args, args, strict=True))
        and read.keywords.keys() == pins.keys()
        and all(read.keywords[key] is value for key, value in pins.items())
    )


def fixed_current_read(session, callback, *, writer, confirmation=False):
    # Other adapters and arbitrary host callbacks keep both native checks.
    # Only a selected native owner can attest this finite read program.
    from types import MethodType

    from branespace.data_layer.common.transactions.phase import DeferredStorageSession

    implementation = _CURRENT_CONFIRM if confirmation else _CURRENT_ACQUIRE
    if type(callback) is not MethodType or callback.__func__ is not implementation:
        return False
    current = callback.__self__
    if (
        type(current) is not _CurrentPhaseReads
        or type(current.owner) is not DeferredStorageSession
        or current.owner._session is not session
        or current.writer is not writer
    ):
        return False
    if (
        type(session.transactions).__module__
        != "branespace.data_layer.oracle.transactions.unit_of_work"
    ):
        return False
    from branespace.data_layer.oracle.transactions.fixed_reads import fixed_current_reader

    return fixed_current_reader(session, current.owner._acquire_current)


def require_observation(observation, *, identity, revision, history):
    """A supplied phase observation must match the caller's prior admission."""
    if (
        type(identity) is not CoreStoreIdentity
        or type(observation) is not CurrentStorageObservation
        or observation.history.identity != identity
        or observation.revision != revision
        or history is not None
        and observation.history != history
        or history is None
        and observation.history != CoreHistoryAdmission(identity, identity.history_id)
        or (observation.cursor.store_id, observation.cursor.history_id)
        != (identity.store_id, observation.history.history_id)
    ):
        raise CoreStorageUnavailable("The observation does not match this storage admission.")


def _storage_admission_pin(session):
    return (
        session,
        *(
            getattr(session, name, None)
            for name in (
                "_expected_revision",
                "_expected_history",
                "_expected_identity",
                "_expected_store_id",
            )
        ),
    )


def fixed_read_boundary(session, dialect):
    """Snapshot for fixed host acquisitions which never release their transport."""
    if dialect == "sqlite":
        from branespace.data_layer.sqlite.transactions.snapshots import sqlite_read_snapshot

        return sqlite_read_snapshot(session._connection, transactions=session.transactions)
    if dialect == "postgresql":
        from branespace.data_layer.postgresql.transactions.unit_of_work import (
            postgresql_read_snapshot,
        )

        return postgresql_read_snapshot(session._connection, transactions=session.transactions)
    return getattr(
        session.transactions, "fixed_read_snapshot", session.transactions.read_snapshot
    )()


def prompt_read_cut(session, observer, changes):
    """Identify one admitted native snapshot with a complete local writer fence."""
    from sys import modules

    from branespace.data_layer.common.transactions import observations
    from branespace.data_layer.common.transactions.connections import LocalStorageChanges
    from branespace.data_layer.common.transactions.phase import StorageObservationPhase

    if type(changes) is not LocalStorageChanges or observer is None:
        return None
    transactions = getattr(session, "transactions", None)
    phase = getattr(transactions, "_storage_phase", None)
    module = modules.get(type(session).__module__)
    original = getattr(module, "_PROMPT_READ_OBSERVER", None)
    if (
        type(phase) is not StorageObservationPhase
        or phase.session is not session
        or phase.scope is not transactions._scope
        or transactions._connection is not session._connection
        or observations.observe_prompt_reads is not observations._PROMPT_READ_IMPLEMENTATION
        or original is None
        or getattr(observer, "__self__", None) is not session
        or getattr(observer, "__func__", None) is not original
        or getattr(observer, "__module__", None) != type(session).__module__
        or phase.scope is not None
        and not observations.fixed_writer_reads_excluded(session)
    ):
        return None
    return phase, changes.prompt_generation


def confirm_prompt_read_cut(session, observer, changes, before, cut, checkpoint):
    """Confirm the same protected clock without asking for its value twice.

    The initial read supplied the native clock. The callback and its return
    must stay in the original immutable snapshot or the same excluded writer
    with no DML. Local begin, rollback, commit or owner changes discard the cut.
    """
    if (
        cut is None
        or before.local_owner is not changes
        or type(checkpoint) is not tuple
        or len(checkpoint) != 2
        or checkpoint[0] is not cut[0]
        or prompt_read_cut(session, observer, changes) != cut
    ):
        return False
    phase = cut[0]
    if phase.scope is None:
        phase.require_read_unchanged(None, checkpoint)
    else:
        phase.require_unchanged(phase.scope, checkpoint)
    return changes.prompt_generation == cut[1]


@contextmanager
def closed_fact_session(provider, history, components):
    """Lend a fresh, private native handle to one fixed data-layer reader until cleanup."""
    from branespace.data_layer.common.transactions.fact_readers import (
        closed_read_boundary,
        closed_read_phase,
    )
    from branespace.data_layer.common.transactions.phase import DeferredStorageSession

    dialect = components.dialect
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
            raise TransactionScopeError("Fixed read requires a fresh native owner.")
        session, proof = owner._session, owner._session._idle_proof
        if (
            session.transactions._storage_phase is not None
            or session._expected_history != history
            or session._expected_revision != provider.expected_revision
        ):
            raise TransactionScopeError("Fixed read changed its native owner.")
        owner._entered = owner._used = True
        session._fact_components = components
        try:
            session._require_read_participants()
            if proof is not None:
                proof.begin_snapshot()
            with closed_read_boundary(session, dialect):
                yield session
            session._require_read_participants()
            if owner._closed:
                raise TransactionScopeError("Fixed read lost its native owner.")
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
        raise TransactionScopeError("Fixed read cleanup is unconfirmed.")
